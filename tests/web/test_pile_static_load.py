"""基桩静载试验的页面：新建、项目信息、一次上传多个文件、逐根设置 Ra 和破坏、删除文件、预览、导出、设置分区。"""

from __future__ import annotations

import docx
import pytest
from fastapi.testclient import TestClient

from reportgen.common.settings import load_settings
from reportgen.report_types.pile_static_load import models
from reportgen.web.app import create_app

from ..indoor_air.test_report import fake_png
from ..pile_static_load.factory import FIXTURES, SAMPLE_FILES
from .test_app import COMPANY_FORM, full_settings_params

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
STATIC_SETTINGS = {"static_report_no_prefix": "XX-JZJC-", "static_instruments": " 百分表：示例 1\n\n千斤顶：示例 2 "}
INFO_FORM = {
    "report_no": "2026-001",
    "project_name": "示例工程",
    "project_address": "示例市示例路1号",
    "client": "示例委托单位",
    "client_phone": "",
    "participant_owner": "示例建设单位",
    "participant_designer": "示例设计单位",
    "participant_supervisor": "",
    "participant_contractor": "示例施工单位",
    "inspectors": "检测员甲、检测员乙",
    "report_date": "2026-10-22",
    "pile_type_1": "旋挖钻孔灌注桩",
    "pile_type_2": "",
    "total_piles": "400",
    "ra": "2500",
    "instruments": "百分表：示例 1\n千斤顶：示例 2",
}


@pytest.fixture
def dirs(tmp_path):
    return tmp_path / "data", tmp_path / "output"


@pytest.fixture
def client(dirs):
    return TestClient(create_app(*dirs, allowed_hosts=["testserver"]), follow_redirects=False)


def save_settings(client, tmp_path):
    logo = fake_png(tmp_path / "logo.png", 200, 40).read_bytes()
    files = {"cover_logo_file": ("a.png", logo, "image/png"), "header_logo_file": ("b.png", logo, "image/png")}
    data = COMPANY_FORM | full_settings_params() | STATIC_SETTINGS
    assert client.post("/settings", data=data, files=files).status_code == 303


def new_project(client) -> str:
    r = client.post("/new", data={"report_type": "pile_static_load"})
    assert r.status_code == 303 and r.headers["location"].startswith("/pile-static-load/")
    return r.headers["location"].split("/")[2]


def upload(client, project_id, names=SAMPLE_FILES, contents=None):
    files = [("files", (n, contents[i] if contents else (FIXTURES / n).read_bytes(), DOCX)) for i, n in enumerate(names)]
    return client.post(f"/pile-static-load/{project_id}/upload", files=files)


def load(dirs, project_id):
    return models.project_store(dirs[0]).load(project_id)


def test_settings_section(client, dirs, tmp_path):
    save_settings(client, tmp_path)
    settings = load_settings(dirs[0])
    assert models.report_no_prefix(settings) == "XX-JZJC-"
    assert models.instruments(settings) == "百分表：示例 1\n千斤顶：示例 2"
    html = client.get("/settings").text
    assert "基桩静载试验" in html and 'name="static_instruments"' in html
    # 不含静载输入框的提交不改动静载的设置
    client.post("/settings", data=COMPANY_FORM | full_settings_params())
    assert models.report_no_prefix(load_settings(dirs[0])) == "XX-JZJC-"


def test_full_flow(client, dirs, tmp_path):
    save_settings(client, tmp_path)
    project_id = new_project(client)
    assert load(dirs, project_id).instruments == "百分表：示例 1\n千斤顶：示例 2"  # 新建时取设置中的清单
    assert 'value="pile_static_load"' in client.get("/").text

    r = upload(client, project_id)
    assert r.status_code == 303
    project = load(dirs, project_id)
    assert len(project.files) == 4 and project.info.project_name == "示例工程"  # 用文件中的工程名称预填
    assert (dirs[0] / project_id / project.files[0].stored).is_file()
    html = client.get(f"/pile-static-load/{project_id}/data").text
    assert html.index(">76#<") < html.index(">115#<") < html.index(">255#<") < html.index(">324#<")

    assert client.post(f"/pile-static-load/{project_id}/info", data=INFO_FORM).status_code == 303
    project = load(dirs, project_id)
    assert project.info.report_no == "XX-JZJC-2026-001" and str(project.ra) == "2500"
    assert "2023.09.01、2023.09.08、2023.09.11、2023.09.12" in client.get(f"/pile-static-load/{project_id}/info").text

    # 逐根：115# 破坏，324# 的 Ra 改为 3000；76# 填与项目相同的 Ra（不单独保存）
    form = {f"pile_no-{i}": no for i, no in enumerate(("76#", "115#", "255#", "324#"))}
    form |= {"ra-0": "2500", "ra-1": "2500", "ra-2": "", "ra-3": "3000", "failed-1": "1"}
    assert client.post(f"/pile-static-load/{project_id}/piles", data=form).status_code == 303
    project = load(dirs, project_id)
    assert set(project.piles) == {"115#", "324#"}
    assert project.piles["115#"].failed and project.piles["324#"].ra == 3000

    html = client.get(f"/pile-static-load/{project_id}/preview").text
    assert "下载检验检测报告" in html and "disabled" not in html.split("下载检验检测报告")[0][-200:]
    assert "115#工程桩单桩竖向抗压极限承载力为4500kN，不满足设计要求。" in html
    assert "324#：可能破坏" in html

    r = client.get(f"/pile-static-load/{project_id}/export/report")
    assert r.status_code == 200 and r.headers["content-type"] == DOCX
    out = dirs[1] / "XX-JZJC-2026-001.docx"
    assert out.is_file()
    assert "检测员甲、检测员乙" in "\n".join(c.text for t in docx.Document(str(out)).tables for row in t.rows for c in row.cells)


def test_manual_values_for_failed_pile(client, dirs):
    project_id = new_project(client)
    upload(client, project_id, names=("pile_76.docx",))
    form = {"pile_no-0": "76#", "ra-0": "", "failed-0": "1", "ultimate-0": "4800", "settlement-0": "abc"}
    r = client.post(f"/pile-static-load/{project_id}/piles", data=form)
    assert r.status_code == 400 and "不是数字" in r.text
    form["settlement-0"] = "40.00"
    assert client.post(f"/pile-static-load/{project_id}/piles", data=form).status_code == 303
    s = load(dirs, project_id).piles["76#"]
    assert str(s.ultimate) == "4800" and str(s.settlement) == "40.00"
    # 取消“破坏”后手动填的数保留（误点不丢失），报告按未破坏处理
    assert client.post(f"/pile-static-load/{project_id}/piles", data={"pile_no-0": "76#"}).status_code == 303
    s = load(dirs, project_id).piles["76#"]
    assert not s.failed and str(s.ultimate) == "4800"


def test_upload_errors(client, dirs):
    project_id = new_project(client)
    assert upload(client, project_id, names=("pile_76.docx",)).status_code == 303
    r = upload(client, project_id, names=("pile_76.docx", "pile_115.docx", "坏文件.docx", "说明.txt"),
               contents=[(FIXTURES / "pile_76.docx").read_bytes(), (FIXTURES / "pile_115.docx").read_bytes(), b"xx", b"x"])
    assert r.status_code == 400
    assert "已保存 1 个文件" in r.text and "桩号 76# 与已上传的“pile_76.docx”重复" in r.text
    assert "“说明.txt”不是 .docx 文件" in r.text and "“坏文件.docx”不是 .docx 文件" in r.text
    assert len(load(dirs, project_id).files) == 2
    assert upload(client, project_id, names=()).status_code == 400


def test_delete_file_and_download(client, dirs):
    project_id = new_project(client)
    upload(client, project_id, names=("pile_76.docx", "pile_115.docx"))
    project = load(dirs, project_id)
    stored = project.files[0].stored
    r = client.get(f"/pile-static-load/{project_id}/files/{stored}")
    assert r.status_code == 200 and r.content == (FIXTURES / "pile_76.docx").read_bytes()
    assert client.post(f"/pile-static-load/{project_id}/files/{stored}/delete").status_code == 303
    assert [f.filename for f in load(dirs, project_id).files] == ["pile_115.docx"]
    assert not (dirs[0] / project_id / stored).exists()
    assert client.get(f"/pile-static-load/{project_id}/files/{stored}").status_code == 404
    assert client.post(f"/pile-static-load/{project_id}/files/nope/delete").status_code == 404


def test_copy_and_delete_project(client, dirs):
    project_id = new_project(client)
    upload(client, project_id, names=("pile_76.docx",))
    client.post(f"/pile-static-load/{project_id}/info", data=INFO_FORM)
    r = client.post(f"/pile-static-load/{project_id}/copy")
    copy_id = r.headers["location"].split("/")[2]
    copied = load(dirs, copy_id)
    assert copied.files == [] and copied.info.report_no == "" and str(copied.ra) == "2500"
    assert copied.info.project_name == "示例工程（副本）"
    assert client.post(f"/pile-static-load/{project_id}/delete").status_code == 303
    assert not (dirs[0] / project_id).exists()


def test_info_validation(client, dirs):
    project_id = new_project(client)
    r = client.post(f"/pile-static-load/{project_id}/info", data=INFO_FORM | {"ra": "-1", "total_piles": "x"})
    assert r.status_code == 400 and "必须大于 0" in r.text


def test_preview_lists_problems(client):
    project_id = new_project(client)
    html = client.get(f"/pile-static-load/{project_id}/preview").text
    assert "还没有上传仪器文件" in html and "未填写设计单桩竖向抗压承载力特征值 Ra" in html
    assert "本机设置未填写公司名称" in html


def test_home_setup_reminder(client, dirs):
    new_project(client)
    html = client.get("/").text
    assert "还缺（基桩静载试验）：报告编号前缀、检测仪器清单" in html
