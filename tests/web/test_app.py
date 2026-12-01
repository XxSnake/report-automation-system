"""录入界面端到端测试：用 FastAPI TestClient 走完 新建 → 录入 → 预览 → 导出 的全过程。

录入的数值取自 tests/indoor_air/sample_data.py（经 factory.make_project），录入后保存的项目应与之完全一致。
"""

from __future__ import annotations

import io
import json
import zipfile
from decimal import Decimal as D

import docx
import openpyxl
import pytest
from fastapi.testclient import TestClient

from reportgen.common.settings import load_settings
from reportgen.report_types.indoor_air import models
from reportgen.report_types.indoor_air.standards import POLLUTANTS
from reportgen.web.app import create_app
from reportgen.web.indoor_air import params_values

from ..indoor_air.factory import make_project

# 1×1 像素的 PNG
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)

COMPANY_FORM = {
    "company": "示例检测有限公司",
    "company_address": "示例省示例市示例路1号",
    "company_address_short": "示例市示例路1号",
    "company_postcode": "000000",
    "company_phone": "0000-0000000",
    "company_fax": "0000-0000001",
    "instrument_sampler": "CY-01",
    "instrument_balance": "TP-01",
    "instrument_barometer": "QY-01",
    "report_no_prefix": "XX-KQHJ-",
}


@pytest.fixture
def dirs(tmp_path):
    return tmp_path / "data", tmp_path / "output"


@pytest.fixture
def client(dirs):
    data, output = dirs
    return TestClient(create_app(data, output, allowed_hosts=["testserver"]), follow_redirects=False)


def store(dirs):
    return models.project_store(dirs[0])


def new_project(client) -> str:
    r = client.post("/indoor-air/new")
    assert r.status_code == 303
    return r.headers["location"].split("/")[2]


def info_form(project: models.IndoorAirProject) -> dict:
    info = project.info
    return {
        "report_no": info.report_no,
        "project_name": info.project_name,
        "project_address": info.project_address,
        "client": info.client,
        "participant_owner": info.participants.owner,
        "participant_designer": info.participants.designer,
        "participant_supervisor": info.participants.supervisor,
        "participant_contractor": info.participants.contractor,
        "inspectors": "、".join(info.inspectors),
        "test_date": info.test_date.isoformat(),
        "analysis_date": info.analysis_date.isoformat(),
        "report_date": info.report_date.isoformat(),
        "building_class": info.building_class.name,
        "temp_c": str(project.environment.temp_c),
        "pressure_kpa": str(project.environment.pressure_kpa),
    }


def rooms_form(project: models.IndoorAirProject, origs=None) -> dict:
    n = len(project.rooms)
    return {
        "room_orig": origs if origs is not None else [""] * n,
        "room_name": [r.name for r in project.rooms],
        "room_area": [r.area_band or "" for r in project.rooms],
        "room_points": ["" if r.points_override is None else str(r.points_override) for r in project.rooms],
        "band": list(project.sampling_bands),
    }


def data_form(client, project_id: str, project: models.IndoorAirProject) -> dict:
    form = {"layout": layout_of(client, project_id)}
    for i, room in enumerate(project.rooms):
        for key, values in room.readings.items():
            for j, v in enumerate(values):
                form[f"r-{i}-{key}-{j}"] = "" if v is None else str(v)
    for key, bo in project.blank_outdoor.items():
        form[f"bo-{key}-blank"], form[f"bo-{key}-outdoor"] = (str(v) for v in bo.values)
    for group, c in project.chromatograms.items():
        form[f"chrom-{group}-blank"], form[f"chrom-{group}-outdoor"] = c.blank, c.outdoor
    return form


def layout_of(client, project_id: str) -> str:
    """检测数据页里的房间布点指纹（隐藏字段 layout）。"""
    html = client.get(f"/indoor-air/{project_id}/data").text
    start = html.index('name="layout" value="') + len('name="layout" value="')
    return html[start : html.index('"', start)]


def enter_sample(client, project_id: str) -> models.IndoorAirProject:
    """按页面顺序录入样例项目，返回期望的项目（id 与录入的项目相同）。"""
    expected = make_project()
    expected.id = project_id
    for key, params in expected.params.items():  # 报告需要的仪器编号（示意值）
        params.instrument.serial = f"SN-{key}"
        if hasattr(params, "desorber"):
            params.desorber.serial = "RJX-01"
    assert client.post(f"/indoor-air/{project_id}/info", data=info_form(expected)).status_code == 303
    assert client.post(f"/indoor-air/{project_id}/rooms", data=rooms_form(expected)).status_code == 303
    r = client.post(f"/indoor-air/{project_id}/data", data=data_form(client, project_id, expected))
    assert r.status_code == 303, r.text
    r = client.post(f"/indoor-air/{project_id}/params", data=params_values(expected.params))
    assert r.status_code == 303, r.text
    return expected


def save_company_settings(client, **extra):
    data = COMPANY_FORM | params_values(models.default_params()) | extra
    r = client.post("/settings", data=data)
    assert r.status_code == 303, r.text


# ---------------------------------------------------------------- 全流程


def test_full_flow_enter_sample_and_export(client, dirs):
    save_company_settings(client)
    project_id = new_project(client)
    expected = enter_sample(client, project_id)
    expected.info.report_no = "XX-KQHJ-" + expected.info.report_no  # 设置了报告编号前缀，保存为完整编号

    saved = store(dirs).load(project_id)
    assert models.to_dict(saved) == models.to_dict(expected)  # 录入的内容与样例完全一致（含末尾 0）
    assert saved.rooms[0].readings["radon"][2].as_tuple() == D("60.0").as_tuple()

    r = client.get(f"/indoor-air/{project_id}/preview")
    assert r.status_code == 200
    assert "录入完整" in r.text or "超标提示" in r.text
    assert "录入未完成" not in r.text
    assert "房间A" in r.text and "室外" in r.text
    assert f'href="/indoor-air/{project_id}/export/report"' in r.text

    output = dirs[1]
    r = client.get(f"/indoor-air/{project_id}/export/raw")
    assert r.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    assert len(wb.worksheets) == len(POLLUTANTS)
    assert (output / "XX-KQHJ-SN2026-001_原始记录表.xlsx").is_file()

    r = client.get(f"/indoor-air/{project_id}/export/report")
    assert r.status_code == 200
    doc = docx.Document(io.BytesIO(r.content))
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "示例检测有限公司" in text or "示例检测有限公司" in "".join(
        c.text for t in doc.tables for row in t.rows for c in row.cells
    )
    assert (output / "XX-KQHJ-SN2026-001_检验检测报告.docx").is_file()

    r = client.get(f"/indoor-air/{project_id}/export/zip")
    assert r.status_code == 200
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert names == ["XX-KQHJ-SN2026-001_原始记录表.xlsx", "XX-KQHJ-SN2026-001_检验检测报告.docx"]
    assert (output / "XX-KQHJ-SN2026-001_原始记录表与报告.zip").is_file()


def test_preview_shows_rounded_room_values(client, dirs):
    save_company_settings(client)
    project_id = new_project(client)
    enter_sample(client, project_id)
    from reportgen.report_types.indoor_air.calc import calculate
    from reportgen.common.rounding import round_to

    result = calculate(store(dirs).load(project_id))
    html = client.get(f"/indoor-air/{project_id}/preview").text
    for p in POLLUTANTS:
        for value in result.pollutants[p.key].room_values:
            assert f">{round_to(value, p.decimals)}<" in html


def test_simulated_project_banner_on_every_page(client, dirs):
    project_id = new_project(client)
    project = store(dirs).load(project_id)
    project.simulated = True
    store(dirs).save(project)
    for page in ("info", "rooms", "data", "params", "preview"):
        html = client.get(f"/indoor-air/{project_id}/{page}").text
        assert "sim-banner" in html, page
    assert "模拟项目" in client.get("/").text


# ---------------------------------------------------------------- 校验与提示


def test_validation_errors_link_to_pages(client, dirs):
    project_id = new_project(client)
    r = client.get(f"/indoor-air/{project_id}/preview")
    assert "未选择工程类别（Ⅰ类/Ⅱ类）" in r.text
    assert f'href="/indoor-air/{project_id}/info"' in r.text
    assert "未录入房间" in r.text and f'href="/indoor-air/{project_id}/rooms"' in r.text
    assert "本机设置未填写公司名称" in r.text and 'href="/settings"' in r.text
    assert "disabled" in r.text  # 导出按钮不可用
    r = client.get(f"/indoor-air/{project_id}/export/report")
    assert r.status_code == 400
    assert "导出失败" in r.text


def test_exceedance_and_logo_notice(client, dirs):
    save_company_settings(client)
    project_id = new_project(client)
    expected = enter_sample(client, project_id)
    form = data_form(client, project_id, expected)
    form["r-1-formaldehyde-0"] = "0.5"  # 房间B 甲醛超标
    assert client.post(f"/indoor-air/{project_id}/data", data=form).status_code == 303
    html = client.get(f"/indoor-air/{project_id}/preview").text
    assert "超标提示" in html and "房间“房间B”" in html
    assert 'class="over"' in html
    assert "未配置封面 Logo" in html


def test_bad_number_is_rejected_and_not_saved(client, dirs):
    project_id = new_project(client)
    form = info_form(make_project()) | {"temp_c": "2３.6", "pressure_kpa": "八十"}
    r = client.post(f"/indoor-air/{project_id}/info", data=form)
    assert r.status_code == 400
    assert "“八十”不是数字" in r.text
    assert 'value="八十"' in r.text  # 用户填的内容放回页面
    assert store(dirs).load(project_id).environment.pressure_kpa is None

    form["pressure_kpa"] = "８０.０"  # 全角数字可以
    assert client.post(f"/indoor-air/{project_id}/info", data=form).status_code == 303
    env = store(dirs).load(project_id).environment
    assert env.temp_c == D("23.6") and str(env.pressure_kpa) == "80.0"


def test_incomplete_project_can_be_saved(client, dirs):
    project_id = new_project(client)
    expected = make_project()
    client.post(f"/indoor-air/{project_id}/rooms", data=rooms_form(expected))
    form = {"layout": layout_of(client, project_id), "r-1-radon-0": "39.8", "bo-ammonia-blank": "0.012"}
    assert client.post(f"/indoor-air/{project_id}/data", data=form).status_code == 303
    project = store(dirs).load(project_id)
    assert project.rooms[1].readings == {"radon": [D("39.8")]}
    assert project.blank_outdoor["ammonia"].outdoor_abs is None
    errors = models.validate(project)
    assert "氨：未录入室外样品读数" in errors
    assert "氡：房间“房间A”未录入测点读数" in errors
    html = client.get(f"/indoor-air/{project_id}/data").text
    assert 'value="39.8"' in html and 'value="0.012"' in html


def test_partially_filled_room_reported(client, dirs):
    project_id = new_project(client)
    client.post(f"/indoor-air/{project_id}/rooms", data=rooms_form(make_project()))
    form = {"layout": layout_of(client, project_id), "r-0-radon-0": "50", "r-0-radon-3": "51"}
    client.post(f"/indoor-air/{project_id}/data", data=form)
    project = store(dirs).load(project_id)
    assert project.rooms[0].readings["radon"] == [D(50), None, None, D(51), None]
    assert "氡：房间“房间A”有 3 个测点读数未录入" in models.validate(project)


def test_data_rejected_when_rooms_changed_meanwhile(client, dirs):
    project_id = new_project(client)
    expected = make_project()
    client.post(f"/indoor-air/{project_id}/rooms", data=rooms_form(expected))
    form = data_form(client, project_id, expected)
    # 另一个窗口里删掉了房间A
    client.post(f"/indoor-air/{project_id}/rooms", data=rooms_form(expected, origs=["0", "1", "2"]) | {
        "room_orig": ["1", "2"], "room_name": ["房间B", "房间C"], "room_area": ["lt50", "500-1000"], "room_points": ["", ""],
    })
    r = client.post(f"/indoor-air/{project_id}/data", data=form)
    assert r.status_code == 409
    assert "房间布点在打开本页之后被修改过" in r.text
    assert all(not room.readings for room in store(dirs).load(project_id).rooms)


# ---------------------------------------------------------------- 房间布点


def test_readings_follow_rooms_when_reordered_and_deleted(client, dirs):
    save_company_settings(client)
    project_id = new_project(client)
    enter_sample(client, project_id)
    before = store(dirs).load(project_id)
    form = {
        "room_orig": ["2", "", "1"],  # 房间C 移到最前，删除房间A，新增一个房间
        "room_name": ["房间C", "新房间", "房间B改名"],
        "room_area": ["500-1000", "lt50", "38"],  # 也认面积数字（粘贴时）
        "room_points": ["", "", ""],
        "band": ["lt50"],
    }
    assert client.post(f"/indoor-air/{project_id}/rooms", data=form).status_code == 303
    after = store(dirs).load(project_id)
    assert [r.name for r in after.rooms] == ["房间C", "新房间", "房间B改名"]
    assert after.rooms[0].readings == before.rooms[2].readings
    assert after.rooms[1].readings == {}
    assert after.rooms[2].readings == before.rooms[1].readings
    # 有房间的面积档自动勾选（500～1000㎡ 没提交也加上），没房间的 50～100㎡ 档按提交的去掉
    assert after.sampling_bands == ["lt50", "500-1000"]


def test_large_room_requires_manual_points(client, dirs):
    project_id = new_project(client)
    form = {"room_orig": [""], "room_name": ["大厅"], "room_area": ["ge1000"], "room_points": [""], "band": []}
    assert client.post(f"/indoor-air/{project_id}/rooms", data=form).status_code == 303
    project = store(dirs).load(project_id)
    assert project.sampling_bands == ["ge1000"]
    assert any("请手动设置点数（1000㎡ 为 5 点" in e for e in models.validate(project))
    html = client.get(f"/indoor-air/{project_id}/data").text
    assert "点数未确定" in html

    form["room_points"] = ["7"]
    client.post(f"/indoor-air/{project_id}/rooms", data=form)
    assert store(dirs).load(project_id).rooms[0].point_count == 7
    html = client.get(f"/indoor-air/{project_id}/data").text
    assert "大厅7号点" in html


def test_points_api(client):
    assert client.get("/api/indoor-air/points?band=50-100").json() == {
        "points": 2, "band": "50-100", "message": "", "error": False
    }
    assert client.get("/api/indoor-air/points?band=500-1000").json()["points"] == 5
    big = client.get("/api/indoor-air/points?band=ge1000").json()
    assert big["points"] is None and big["error"] and "请手动设置点数" in big["message"]
    big = client.get("/api/indoor-air/points?band=ge1000&override=8").json()
    assert big["points"] == 8 and "1000㎡ 为 5 点" in big["message"]
    assert client.get("/api/indoor-air/points?band=abc").json()["error"]
    assert client.get("/api/indoor-air/points").json()["points"] is None


def test_empty_rows_ignored_and_bad_area_rejected(client, dirs):
    project_id = new_project(client)
    form = {"room_orig": ["", ""], "room_name": ["房间1", ""], "room_area": ["-5", ""], "room_points": ["", ""]}
    r = client.post(f"/indoor-air/{project_id}/rooms", data=form)
    assert r.status_code == 400 and "认不出面积档" in r.text
    assert store(dirs).load(project_id).rooms == []


# ---------------------------------------------------------------- 参数与设置


def test_settings_saved_and_take_effect(client, dirs):
    params = params_values(models.default_params())
    params["p-formaldehyde-factor"] = "2.80"
    params["p-radon-serial"] = "RN-9"
    save_company_settings(client, **params)
    settings = load_settings(dirs[0])
    assert settings.company == "示例检测有限公司"
    assert settings.report_types["indoor_air"]["report_instruments"] == {
        "sampler": "CY-01", "balance": "TP-01", "barometer": "QY-01"
    }
    html = client.get("/settings").text
    assert 'value="示例检测有限公司"' in html and "不会上传" in html

    project_id = new_project(client)  # 新项目套用默认参数
    project = store(dirs).load(project_id)
    assert str(project.params["formaldehyde"].factor) == "2.80"
    assert project.params["radon"].instrument.serial == "RN-9"


def test_logo_upload_and_remove(client, dirs):
    data = COMPANY_FORM | params_values(models.default_params())
    r = client.post("/settings", data=data, files={"cover_logo_file": ("logo.png", PNG, "image/png")})
    assert r.status_code == 303
    assert load_settings(dirs[0]).cover_logo == "logo_cover.png"
    assert (dirs[0] / "logo_cover.png").read_bytes() == PNG
    assert client.get("/settings/logo/cover_logo").content == PNG

    r = client.post("/settings", data=data, files={"header_logo_file": ("x.png", b"not an image", "image/png")})
    assert r.status_code == 400 and "只能是 PNG、JPG、GIF 或 BMP 图片" in r.text

    client.post("/settings", data=data | {"cover_logo_remove": "1"})
    assert load_settings(dirs[0]).cover_logo == ""
    assert not (dirs[0] / "logo_cover.png").exists()


def test_project_params_edit_and_reset(client, dirs):
    save_company_settings(client)
    project_id = new_project(client)
    form = params_values(store(dirs).load(project_id).params)
    form["p-ammonia-volume"] = "6"
    assert client.post(f"/indoor-air/{project_id}/params", data=form).status_code == 303
    assert store(dirs).load(project_id).params["ammonia"].volume_l == D(6)
    assert "differs" in client.get(f"/indoor-air/{project_id}/params").text  # 与默认值不同的标出

    form["p-ammonia-factor"] = ""
    r = client.post(f"/indoor-air/{project_id}/params", data=form)
    assert r.status_code == 400 and "必须填写" in r.text

    client.post(f"/indoor-air/{project_id}/params/reset")
    assert store(dirs).load(project_id).params["ammonia"].volume_l == D(5)


# ---------------------------------------------------------------- 项目列表


def test_copy_and_delete(client, dirs):
    save_company_settings(client)
    project_id = new_project(client)
    enter_sample(client, project_id)
    r = client.post(f"/indoor-air/{project_id}/copy")
    copy_id = r.headers["location"].split("/")[2]
    copy = store(dirs).load(copy_id)
    assert copy_id != project_id
    assert copy.info.project_name == "示例工程（副本）" and copy.info.report_no == ""
    assert copy.info.client == "示例委托单位" and copy.info.test_date is None
    assert [r.name for r in copy.rooms] == ["房间A", "房间B", "房间C"]
    assert all(not r.readings for r in copy.rooms) and copy.blank_outdoor == {}
    assert copy.environment.temp_c is None and not copy.simulated

    html = client.get("/").text
    assert "示例工程（副本）" in html and "SN2026-001" in html
    r = client.post(f"/indoor-air/{copy_id}/delete")
    assert r.status_code == 303
    assert store(dirs).list_ids() == [project_id]
    assert client.get(f"/indoor-air/{copy_id}/info").status_code == 404


def test_unreadable_project_listed_not_crash(client, dirs):
    dirs[0].mkdir(parents=True)
    (dirs[0] / "old.json").write_text(
        json.dumps({"report_type": "indoor_air", "schema_version": 1, "data": {"id": "old"}}), encoding="utf-8"
    )
    html = client.get("/").text
    assert "无法读取" in html


# ---------------------------------------------------------------- 只允许本机访问


def test_rejects_foreign_host_and_cross_site_post(client):
    assert client.get("/", headers={"host": "evil.example"}).status_code == 403
    r = client.post("/indoor-air/new", headers={"origin": "http://evil.example"})
    assert r.status_code == 403
    assert client.post("/indoor-air/new", headers={"origin": "http://testserver"}).status_code == 303


# ---------------------------------------------------------------- 设置一次、自动套用


def full_settings_params() -> dict[str, str]:
    """各检测项目的仪器型号、编号都填好的默认参数表单。"""
    params = params_values(models.default_params())
    for p in POLLUTANTS:
        params[f"p-{p.key}-model"], params[f"p-{p.key}-serial"] = f"M-{p.key}", f"S-{p.key}"
        if f"p-{p.key}-desorber_serial" in params:
            params[f"p-{p.key}-desorber_model"], params[f"p-{p.key}-desorber_serial"] = "TD", "S-TD"
    return params


def test_project_created_before_settings_gets_instruments(client, dirs):
    """先建项目、后填设置：打开项目时自动补上仪器型号编号，不用逐个项目重填；已填写的不覆盖。"""
    project_id = new_project(client)
    project = store(dirs).load(project_id)
    assert project.params["benzene"].instrument.serial == ""
    project.params["radon"].instrument.serial = "本项目的测氡仪"
    store(dirs).save(project)

    save_company_settings(client, **full_settings_params())
    html = client.get(f"/indoor-air/{project_id}/params").text
    assert 'value="S-benzene"' in html and 'value="S-TD"' in html
    assert 'value="本项目的测氡仪"' in html

    assert "仪器参数未填写" not in client.get(f"/indoor-air/{project_id}/preview").text

    form = params_values(store(dirs).load(project_id).params)  # 文件里仍是空的
    assert form["p-benzene-serial"] == ""
    client.post(f"/indoor-air/{project_id}/info", data=info_form(make_project()))  # 保存任一页面
    saved = store(dirs).load(project_id)
    assert saved.params["benzene"].instrument.serial == "S-benzene"  # 补上的值一并写入
    assert saved.params["radon"].instrument.serial == "本项目的测氡仪"


def test_fill_from_settings_keeps_project_values():
    from reportgen.common.settings import Settings

    settings = Settings()
    params = models.default_params()
    params["tvoc"].instrument.serial = "GC-1"
    params["tvoc"].desorber.serial = "TD-1"
    models.set_default_params(settings, params)
    project = models.IndoorAirProject()
    project.params["benzene"].instrument.serial = "GC-0"
    assert models.fill_from_settings(project, settings)
    assert project.params["benzene"].instrument.serial == "GC-0"  # 已填写的不覆盖
    assert project.params["tvoc"].instrument.serial == "GC-1"
    assert project.params["tvoc"].desorber.serial == "TD-1"
    assert not models.fill_from_settings(project, settings)  # 再补一次没有变化


def test_home_page_reminds_until_setup_complete(client, dirs):
    html = client.get("/").text
    assert "本机设置还没有填完" in html and "公司名称" in html and "封面 Logo" in html

    data = COMPANY_FORM | full_settings_params()
    files = {"cover_logo_file": ("a.png", PNG, "image/png"), "header_logo_file": ("b.png", PNG, "image/png")}
    assert client.post("/settings", data=data, files=files).status_code == 303
    assert "本机设置还没有填完" not in client.get("/").text


def settings_zip(settings_doc: dict, files: dict[str, bytes], folder: str = "data/") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr(folder + "settings.json", json.dumps(settings_doc, ensure_ascii=False))
        for name, content in files.items():
            zf.writestr(folder + name, content)
        zf.writestr(folder + "说明.txt", "说明")
    return buffer.getvalue()


def sample_settings_doc() -> dict:
    from reportgen.common.settings import Settings

    settings = Settings(**{k: v for k, v in COMPANY_FORM.items() if not k.startswith(("instrument_", "report_no"))})
    settings.cover_logo, settings.header_logo = "logo_cover.png", "logo_header.png"
    params = models.default_params()
    for p in POLLUTANTS:
        params[p.key].instrument.serial = f"S-{p.key}"
        if hasattr(params[p.key], "desorber"):
            params[p.key].desorber.serial = "S-TD"
    params["tvoc"].instrument.serial = "GC-1"
    models.set_default_params(settings, params)
    doc = {name: getattr(settings, name) for name in (
        "company", "company_address", "company_address_short", "company_postcode", "company_phone",
        "company_fax", "cover_logo", "header_logo")}
    doc["report_types"] = settings.report_types
    doc["report_types"]["indoor_air"]["report_instruments"] = {"sampler": "CY-01", "balance": "TP-01", "barometer": "QY-01"}
    doc["report_types"]["indoor_air"]["report_no_prefix"] = "XX-KQHJ-"
    # 旧版设置文件里的色谱名义体积，导入时忽略
    doc["report_types"]["indoor_air"]["params"]["tvoc"]["nominal_volume_l"] = "10"
    return doc


def test_import_settings_zip(client, dirs):
    save_company_settings(client, company="旧公司")
    content = settings_zip(sample_settings_doc(), {"logo_cover.png": PNG, "logo_header.png": PNG})
    r = client.post("/settings/import", files={"settings_zip": ("本机设置.zip", content, "application/zip")})
    assert r.status_code == 303 and r.headers["location"] == "/settings?imported=1"

    settings = load_settings(dirs[0])
    assert settings.company == "示例检测有限公司"
    assert (settings.cover_logo, settings.header_logo) == ("logo_cover.png", "logo_header.png")
    assert (dirs[0] / "logo_cover.png").read_bytes() == PNG
    assert models.default_params(settings)["tvoc"].instrument.serial == "GC-1"
    assert not (dirs[0] / "说明.txt").exists()  # 只取设置和 Logo，不解压其他文件
    backups = list(dirs[0].glob("settings.backup-*.json"))
    assert len(backups) == 1 and "旧公司" in backups[0].read_text(encoding="utf-8")
    assert "已导入本机设置" in client.get("/settings?imported=1").text
    assert "本机设置还没有填完" not in client.get("/").text


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"not a zip", "不是有效的 zip 文件"),
        (settings_zip({"company": "x"}, {}, folder="").replace(b"settings.json", b"settingsXjson"), "没有 settings.json"),
        (settings_zip({"company": "x", "cover_logo": "logo_cover.png"}, {}), "找不到封面 Logo"),
        (settings_zip({"company": "x", "cover_logo": "../../evil.png"}, {}), "找不到封面 Logo"),
        (settings_zip({"company": "x", "cover_logo": "a.png"}, {"a.png": b"not an image"}), "不是 PNG"),
    ],
)
def test_import_settings_zip_rejects_bad_files(client, dirs, content, message):
    save_company_settings(client, company="原公司")
    r = client.post("/settings/import", files={"settings_zip": ("x.zip", content, "application/zip")})
    assert r.status_code == 400 and message in r.text
    assert load_settings(dirs[0]).company == "原公司"  # 导入失败不改动现有设置


def test_web_uses_program_folder_by_default():
    """默认的 data/、output/ 在程序文件夹下，与从哪个文件夹启动无关。"""
    from reportgen.common.storage import PROJECT_ROOT
    from reportgen.web.app import DEFAULT_DATA_DIR, DEFAULT_OUTPUT_DIR

    assert (PROJECT_ROOT / "pyproject.toml").is_file()
    assert DEFAULT_DATA_DIR == PROJECT_ROOT / "data" and DEFAULT_DATA_DIR.is_absolute()
    assert DEFAULT_OUTPUT_DIR == PROJECT_ROOT / "output"


def test_data_page_is_one_grid(client, dirs):
    """检测数据页：一张总表。列为 7 个检测项目；行为空白、室外、各测点；输入框名称与保存格式不变。"""
    project_id = new_project(client)
    project = make_project()
    client.post(f"/indoor-air/{project_id}/rooms", data=rooms_form(project))
    html = client.get(f"/indoor-air/{project_id}/data").text
    assert 'id="data-grid"' in html and "data-tab" not in html
    for p in POLLUTANTS:
        assert f'name="r-0-{p.key}-0"' in html
    assert 'name="bo-formaldehyde-blank"' in html and 'name="bo-tvoc-outdoor"' in html
    assert 'name="bo-radon-blank"' not in html  # 氡没有空白、室外
    assert '<td class="g-no">12</td>' in html  # 室外样品编号 = 测点数 + 1
    assert html.count('data-point') == 11 * len(POLLUTANTS)


def test_rooms_page_has_band_dropdown(client, dirs):
    """房间布点页：面积用下拉框选择面积档，不录具体面积。"""
    project_id = new_project(client)
    client.post(f"/indoor-air/{project_id}/rooms", data=rooms_form(make_project()))
    html = client.get(f"/indoor-air/{project_id}/rooms").text
    assert '<select name="room_area" class="room-area">' in html
    assert '<option value="500-1000" selected>500～1000㎡（5 点）</option>' in html
    assert '<option value="ge1000" >≥1000㎡（手动填点数）</option>' in html or "≥1000㎡（手动填点数）" in html
    assert [r.area_band for r in store(dirs).load(project_id).rooms] == ["500-1000", "lt50", "500-1000"]


def test_static_files_have_version(client):
    """脚本、样式地址带内容摘要，程序更新后浏览器不会用缓存里的旧文件。"""
    import re

    html = client.get("/").text
    for name in ("app.js", "app.css"):
        m = re.search(rf'/static/{name}\?v=([0-9a-f]{{10}})', html)
        assert m, name
        assert client.get(f"/static/{name}?v={m.group(1)}").status_code == 200


# ---------------------------------------------------------------- 报告编号前缀


def test_report_no_prefix_helpers():
    assert models.join_report_no("XX-KQHJ-", "2026-022") == "XX-KQHJ-2026-022"
    assert models.join_report_no("XX-KQHJ-", " XX-KQHJ-2026-022 ") == "XX-KQHJ-2026-022"  # 录入完整编号不重复加
    assert models.join_report_no("XX-KQHJ-", "") == ""
    assert models.join_report_no("", "2026-022") == "2026-022"  # 没设置前缀时照录入的保存
    assert models.split_report_no("XX-KQHJ-", "XX-KQHJ-2026-012") == "2026-012"
    assert models.split_report_no("XX-KQHJ-", "OTHER-1") == "OTHER-1"


def test_report_no_entered_without_prefix(client, dirs):
    """设置了前缀后，录入时只填年份和序号，保存为完整编号；再打开只显示后半部分。"""
    save_company_settings(client)
    assert models.report_no_prefix(load_settings(dirs[0])) == "XX-KQHJ-"
    project_id = new_project(client)
    form = info_form(make_project()) | {"report_no": "2026-022"}
    assert client.post(f"/indoor-air/{project_id}/info", data=form).status_code == 303
    project = store(dirs).load(project_id)
    assert project.info.report_no == "XX-KQHJ-2026-022"
    html = client.get(f"/indoor-air/{project_id}/info").text
    assert '<span class="unit prefix">XX-KQHJ-</span>' in html and 'value="2026-022"' in html
    assert "XX-KQHJ-2026-022" in client.get("/").text  # 项目列表显示完整编号

    project.simulated = True
    store(dirs).save(project)
    assert "MN-XX-KQHJ-2026-022" in client.get("/").text


def test_home_page_reminds_report_no_prefix(client, dirs):
    data = COMPANY_FORM | full_settings_params() | {"report_no_prefix": ""}
    files = {"cover_logo_file": ("a.png", PNG, "image/png"), "header_logo_file": ("b.png", PNG, "image/png")}
    client.post("/settings", data=data, files=files)
    html = client.get("/").text
    assert "本机设置还没有填完" in html and "报告编号前缀" in html
