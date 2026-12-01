"""基桩低应变的页面与多报告类型平台：首页、新建时选类型、设置分区、上传 → 录入 → 预览 → 导出。"""

from __future__ import annotations

import io
import json
from datetime import date
from decimal import Decimal as D

import docx
import pytest
from docx.oxml.ns import qn
from fastapi.testclient import TestClient

from reportgen.common.settings import load_settings
from reportgen.report_types.indoor_air import models as indoor_models
from reportgen.report_types.pile_low_strain import models
from reportgen.web.app import create_app
from reportgen.web.pile_low_strain import parse_test_dates
from reportgen.web.forms import FieldError

from ..indoor_air.test_report import fake_png
from ..pile_low_strain.factory import SUMMARY, WAVEFORMS, Row, sample_rows, summary_bytes, waveforms_bytes
from .test_app import COMPANY_FORM, PNG, full_settings_params

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PILE_SETTINGS = {"pile_report_no_prefix": "XX-DJJC-", "pile_instrument_model": "RSM-PRT(T)", "pile_instrument_serial": "SB-001"}
INFO_FORM = {
    "report_no": "2026-001",
    "project_name": "示例工程",
    "project_address": "示例市示例路1号",
    "client": "示例委托单位",
    "client_phone": "0000-0000000",
    "participant_owner": "示例建设单位",
    "participant_designer": "示例设计单位一、示例设计单位二",
    "participant_supervisor": "",
    "participant_contractor": "示例施工单位",
    "inspectors": "检测员甲 检测员乙",
    "test_dates": "",
    "report_date": "2026-10-22",
    "pile_type_1": "旋挖钻孔灌注桩",
    "pile_type_2": "",
    "total_piles": "30",
    "strength_percent": "100",
}


@pytest.fixture
def dirs(tmp_path):
    return tmp_path / "data", tmp_path / "output"


@pytest.fixture
def client(dirs):
    return TestClient(create_app(*dirs, allowed_hosts=["testserver"]), follow_redirects=False)


def save_all_settings(client, tmp_path):
    data = COMPANY_FORM | full_settings_params() | PILE_SETTINGS
    logo = fake_png(tmp_path / "logo.png", 200, 40).read_bytes()  # 程序生成的纯色图片，不用真实 Logo
    files = {"cover_logo_file": ("a.png", logo, "image/png"), "header_logo_file": ("b.png", logo, "image/png")}
    assert client.post("/settings", data=data, files=files).status_code == 303


def new_pile_project(client) -> str:
    r = client.post("/new", data={"report_type": "pile_low_strain"})
    assert r.status_code == 303 and r.headers["location"].startswith("/pile-low-strain/")
    return r.headers["location"].split("/")[2]


def upload(client, project_id, summary: bytes | None = None, waveforms: bytes | None = None, names=("汇总表.docx", "波形图.docx")):
    files = {}
    if summary is not None:
        files["summary_file"] = (names[0], summary, DOCX)
    if waveforms is not None:
        files["waveforms_file"] = (names[1], waveforms, DOCX)
    return client.post(f"/pile-low-strain/{project_id}/data", files=files)


def store(dirs):
    return models.project_store(dirs[0])


# ---------------------------------------------------------------- 端到端


def test_upload_enter_export(client, dirs, tmp_path):
    save_all_settings(client, tmp_path)
    project_id = new_pile_project(client)

    r = upload(client, project_id, SUMMARY.read_bytes(), WAVEFORMS.read_bytes())
    assert r.status_code == 303 and r.headers["location"].endswith("/data?saved=1")
    project = store(dirs).load(project_id)
    assert project.files["summary"].filename == "汇总表.docx"
    assert project.info.project_name == "示例工程"  # 用汇总表中的工程名称预填
    folder = models.files_dir(dirs[0], project_id)
    assert (folder / "summary.docx").read_bytes() == SUMMARY.read_bytes()  # 原文件保存在 data/<项目编号>/
    assert (folder / "waveforms.docx").read_bytes() == WAVEFORMS.read_bytes()

    html = client.get(f"/pile-low-strain/{project_id}/data").text
    assert "JZ6" in html and "桩身有轻微缺陷" in html and "37.0" in html
    assert "第 6 张图" in html and "数量一致" in html

    r = client.post(f"/pile-low-strain/{project_id}/info", data=INFO_FORM)
    assert r.status_code == 303
    project = store(dirs).load(project_id)
    assert project.info.report_no == "XX-DJJC-2026-001"
    assert project.info.inspectors == ["检测员甲", "检测员乙"]
    assert project.total_piles == 30 and project.strength_percent == D("100")
    assert project.pile_types == ["旋挖钻孔灌注桩"]
    assert "2026.10.13" in client.get(f"/pile-low-strain/{project_id}/info").text  # 检测日期留空时显示汇总表的日期

    html = client.get(f"/pile-low-strain/{project_id}/preview").text
    assert "录入完整，可以导出" in html
    assert "83.33%" in html and "抽检比例 20.00%" in html
    assert "示例设计单位一、示例设计单位二设计；/监理" in html

    r = client.get(f"/pile-low-strain/{project_id}/export/report")
    assert r.status_code == 200
    assert "XX-DJJC-2026-001_" in r.headers["content-disposition"] or "XX-DJJC-2026-001" in r.headers["content-disposition"]
    doc = docx.Document(io.BytesIO(r.content))
    text = "".join(t.text or "" for t in doc.element.body.iter(qn("w:t")))
    assert "{{" not in text and "示例检测有限公司检测鉴定中心于2026年10月13日" in text
    assert (dirs[1] / "XX-DJJC-2026-001_检验检测报告.docx").exists()

    # 首页：两种报告类型的项目一起列出，有“报告类型”一列
    indoor = client.post("/new", data={"report_type": "indoor_air"}).headers["location"]
    assert indoor.startswith("/indoor-air/")
    html = client.get("/").text
    assert "报告类型" in html and "基桩低应变检测" in html and "室内空气检测" in html
    assert f"/pile-low-strain/{project_id}/info" in html and "2026-10-13" in html
    assert "本机设置还没有填完" not in html


def test_upload_errors_are_reported_and_not_saved(client, dirs):
    project_id = new_pile_project(client)
    r = upload(client, project_id, summary=b"not a docx", names=("汇总表.docx", ""))
    assert r.status_code == 400 and "不是 .docx 文件" in r.text and "没有保存" in r.text
    assert "summary" not in store(dirs).load(project_id).files
    r = upload(client, project_id, summary=SUMMARY.read_bytes(), names=("汇总表.doc", ""))
    assert r.status_code == 400 and "应为 .docx 文件" in r.text
    r = upload(client, project_id, summary=summary_bytes([Row("A1", category="Ⅴ")]))
    assert r.status_code == 400 and "类别“Ⅴ”无法识别" in r.text
    r = client.post(f"/pile-low-strain/{project_id}/data")
    assert r.status_code == 400 and "请先选择要上传的文件" in r.text
    # 一个成功一个失败：成功的保存，失败的提示
    r = upload(client, project_id, SUMMARY.read_bytes(), b"bad")
    assert r.status_code == 400
    project = store(dirs).load(project_id)
    assert "summary" in project.files and "waveforms" not in project.files


def test_count_mismatch_and_reupload(client, dirs, tmp_path):
    save_all_settings(client, tmp_path)
    project_id = new_pile_project(client)
    upload(client, project_id, SUMMARY.read_bytes(), waveforms_bytes(["JZ1", "JZ2", "JZ3", "JZ4", "JZ5"]))
    client.post(f"/pile-low-strain/{project_id}/info", data=INFO_FORM)
    html = client.get(f"/pile-low-strain/{project_id}/data").text
    assert "结果汇总表有 6 根桩，波形图有 5 张图，数量不一致" in html and "没有这张图" in html
    html = client.get(f"/pile-low-strain/{project_id}/preview").text
    assert "数量不一致" in html and "/export/report\" data-download" not in html
    assert client.get(f"/pile-low-strain/{project_id}/export/report").status_code == 400
    # 重新上传覆盖
    upload(client, project_id, waveforms=WAVEFORMS.read_bytes())
    assert "录入完整，可以导出" in client.get(f"/pile-low-strain/{project_id}/preview").text


def test_label_mismatch_warning(client, dirs):
    project_id = new_pile_project(client)
    upload(client, project_id, SUMMARY.read_bytes(), waveforms_bytes(["JZ1", "JZ2", "JZ3", "JZ4", "JZ6", "JZ5"]))
    html = client.get(f"/pile-low-strain/{project_id}/data").text
    assert "第 5 张波形图标注的桩号是“JZ6”" in html and 'class="mismatch"' in html


def test_supplement_only_for_class_iii_iv(client, dirs, tmp_path):
    save_all_settings(client, tmp_path)
    project_id = new_pile_project(client)
    upload(client, project_id, SUMMARY.read_bytes(), WAVEFORMS.read_bytes())
    assert 'name="supplement"' not in client.get(f"/pile-low-strain/{project_id}/info").text
    rows = sample_rows()[:5] + [Row("JZ6", category="Ⅳ", integrity="桩身存在严重缺陷")]
    upload(client, project_id, summary_bytes(rows))
    html = client.get(f"/pile-low-strain/{project_id}/info").text
    assert 'name="supplement"' in html and "JZ6（Ⅳ类）" in html
    client.post(f"/pile-low-strain/{project_id}/info", data=INFO_FORM | {"supplement": "建议进一步验证。"})
    assert store(dirs).load(project_id).supplement == "建议进一步验证。"
    html = client.get(f"/pile-low-strain/{project_id}/preview").text
    assert "占所测桩数的16.67%。建议进一步验证。" in html
    # 没有补充结论输入框的页面保存时，原来填的保留
    upload(client, project_id, SUMMARY.read_bytes())
    client.post(f"/pile-low-strain/{project_id}/info", data=INFO_FORM)
    assert store(dirs).load(project_id).supplement == "建议进一步验证。"


def test_info_validation_and_dates(client, dirs):
    project_id = new_pile_project(client)
    r = client.post(f"/pile-low-strain/{project_id}/info", data=INFO_FORM | {"total_piles": "三十", "test_dates": "2026-10-15～2026-10-13"})
    assert r.status_code == 400 and "不是整数" in r.text and "结束日期早于开始日期" in r.text
    client.post(f"/pile-low-strain/{project_id}/info", data=INFO_FORM | {"test_dates": "2026-10-13～2026-10-15、2026.10.18", "pile_type_2": "人工挖孔灌注桩"})
    project = store(dirs).load(project_id)
    assert project.info.test_dates == [date(2026, 10, 13), date(2026, 10, 14), date(2026, 10, 15), date(2026, 10, 18)]
    assert project.pile_types == ["旋挖钻孔灌注桩", "人工挖孔灌注桩"]


def test_parse_test_dates():
    assert parse_test_dates("") == []
    assert parse_test_dates("2026-10-13 2026-10-13") == [date(2026, 10, 13)]
    assert parse_test_dates("2026-10-30~2026-11-01") == [date(2026, 10, 30), date(2026, 10, 31), date(2026, 11, 1)]
    with pytest.raises(FieldError):
        parse_test_dates("2026-01-01～2026-12-31")


def test_copy_and_delete_remove_files(client, dirs):
    project_id = new_pile_project(client)
    upload(client, project_id, SUMMARY.read_bytes(), WAVEFORMS.read_bytes())
    client.post(f"/pile-low-strain/{project_id}/info", data=INFO_FORM)
    copy_id = client.post(f"/pile-low-strain/{project_id}/copy").headers["location"].split("/")[2]
    copy = store(dirs).load(copy_id)
    assert copy.info.project_name == "示例工程（副本）" and copy.info.report_no == "" and copy.files == {}
    assert copy.info.client == "示例委托单位" and copy.pile_types == ["旋挖钻孔灌注桩"]
    folder = models.files_dir(dirs[0], project_id)
    assert folder.is_dir()
    r = client.post(f"/pile-low-strain/{project_id}/delete")
    assert r.status_code == 303 and r.headers["location"].startswith("/?deleted=")
    assert not folder.exists() and store(dirs).list_ids() == [copy_id]
    assert client.get(f"/pile-low-strain/{project_id}/info").status_code == 404


def test_download_uploaded_file(client, dirs):
    project_id = new_pile_project(client)
    assert client.get(f"/pile-low-strain/{project_id}/files/summary").status_code == 404
    upload(client, project_id, SUMMARY.read_bytes())
    r = client.get(f"/pile-low-strain/{project_id}/files/summary")
    assert r.status_code == 200 and r.content == SUMMARY.read_bytes()
    assert client.get(f"/pile-low-strain/{project_id}/files/other").status_code == 404


def test_project_id_cannot_escape_data_dir(client):
    assert client.post("/pile-low-strain/bad.id/delete").status_code == 404
    assert client.get("/pile-low-strain/bad.id/info").status_code == 400


# ---------------------------------------------------------------- 平台：新建、设置、提示


def test_new_requires_known_type(client):
    assert client.post("/new", data={"report_type": "unknown"}).status_code == 400
    assert client.post("/pile-low-strain/new").status_code == 303  # 各类型的新建地址仍可直接使用
    assert client.post("/indoor-air/new").status_code == 303


def test_home_page_new_project_choice(client):
    html = client.get("/").text
    assert 'name="report_type"' in html and 'value="indoor_air"' in html and 'value="pile_low_strain"' in html


def test_settings_sections(client, dirs, tmp_path):
    """公司信息、Logo 共用；报告编号前缀、仪器按报告类型分区；室内空气的输入框名称不变。"""
    save_all_settings(client, tmp_path)
    settings = load_settings(dirs[0])
    assert indoor_models.report_no_prefix(settings) == "XX-KQHJ-"
    assert models.report_no_prefix(settings) == "XX-DJJC-"
    assert models.instrument(settings) == ("RSM-PRT(T)", "SB-001")
    html = client.get("/settings").text
    assert "室内空气检测" in html and "基桩低应变检测" in html and 'name="pile_instrument_serial"' in html
    assert 'value="SB-001"' in html
    # 不含低应变输入框的提交（旧页面）不改动低应变的设置
    client.post("/settings", data=COMPANY_FORM | full_settings_params())
    assert models.instrument(load_settings(dirs[0])) == ("RSM-PRT(T)", "SB-001")


def test_existing_settings_file_still_works(client, dirs):
    """已有用户的 data/settings.json（只有室内空气）照常读取，低应变分区为空。"""
    dirs[0].mkdir(parents=True)
    doc = {"company": "示例检测有限公司", "report_types": {"indoor_air": {"report_no_prefix": "XX-KQHJ-"}}}
    (dirs[0] / "settings.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    html = client.get("/settings").text
    assert 'value="XX-KQHJ-"' in html
    settings = load_settings(dirs[0])
    assert models.report_no_prefix(settings) == "" and models.instrument(settings) == ("", "")


def test_setup_reminder_covers_both_types(client, dirs):
    """首页提示：第一次使用时列出两种报告类型的设置；室内空气设置完、还没做低应变项目时只轻提示；
    有了低应变项目后，低应变的设置也算“没填完”。"""
    html = client.get("/").text
    assert "本机设置还没有填完" in html and "还缺（基桩低应变检测）：报告编号前缀、检测仪器型号、检测仪器设备编号" in html

    data = COMPANY_FORM | full_settings_params()
    files = {"cover_logo_file": ("a.png", PNG, "image/png"), "header_logo_file": ("b.png", PNG, "image/png")}
    client.post("/settings", data=data, files=files)
    html = client.get("/").text
    assert "本机设置还没有填完" not in html
    assert "基桩低应变检测的设置还空着" in html

    new_pile_project(client)
    html = client.get("/").text
    assert "本机设置还没有填完" in html and "还缺（基桩低应变检测）" in html

    client.post("/settings", data=data | PILE_SETTINGS)
    assert "本机设置还没有填完" not in client.get("/").text


def test_preview_lists_missing_settings(client, dirs):
    project_id = new_pile_project(client)
    upload(client, project_id, SUMMARY.read_bytes(), WAVEFORMS.read_bytes())
    client.post(f"/pile-low-strain/{project_id}/info", data=INFO_FORM)
    html = client.get(f"/pile-low-strain/{project_id}/preview").text
    assert "本机设置未填写低应变检测仪器型号" in html and 'href="/settings"' in html
    assert "本机设置未填写公司名称" in html


def test_unreadable_logo_is_reported_not_crash(client, dirs, tmp_path):
    save_all_settings(client, tmp_path)
    (dirs[0] / "logo_cover.png").write_bytes(PNG)  # 文件头是 PNG，内容 python-docx 读不出来
    project_id = new_pile_project(client)
    upload(client, project_id, SUMMARY.read_bytes(), WAVEFORMS.read_bytes())
    client.post(f"/pile-low-strain/{project_id}/info", data=INFO_FORM)
    r = client.get(f"/pile-low-strain/{project_id}/export/report")
    assert r.status_code == 400 and "Logo 图片格式无法识别" in r.text
