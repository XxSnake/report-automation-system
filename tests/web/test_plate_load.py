"""浅层平板载荷试验的页面：新建、项目信息、上传多个文件、逐点 fak 和破坏、“全部设置”、预览、导出、设置分区。"""

from __future__ import annotations

import docx
import pytest
from fastapi.testclient import TestClient

from reportgen.common.settings import load_settings
from reportgen.report_types.plate_load import models
from reportgen.web.app import create_app

from ..plate_load.factory import FIXTURES, SAMPLE_FILES
from .test_pile_static_load import DOCX, GAUGE_1, JACK_1, STATIC_SETTINGS, save_settings

PLATE_SETTINGS = {"plate_report_no_prefix": "XX-DJJC-"}
INFO_FORM = {
    "report_no": "2026-030",
    "project_name": "示例工程",
    "project_address": "示例市示例路1号",
    "client": "示例委托单位",
    "client_phone": "联系人甲 0000-1234567",
    "participant_owner": "示例建设单位",
    "participant_designer": "示例设计单位",
    "participant_supervisor": "示例监理单位",
    "participant_contractor": "示例施工单位",
    "inspectors": "检测员甲、检测员乙",
    "report_date": "2025-04-17",
    "fak": "180",
}


@pytest.fixture
def dirs(tmp_path):
    return tmp_path / "data", tmp_path / "output"


@pytest.fixture
def client(dirs):
    return TestClient(create_app(*dirs, allowed_hosts=["testserver"]), follow_redirects=False)


def save_all_settings(client, tmp_path):
    save_settings(client, tmp_path)  # 公司信息、Logo、静载（百分表、千斤顶及压力表）
    from .test_app import COMPANY_FORM, full_settings_params
    data = COMPANY_FORM | full_settings_params() | STATIC_SETTINGS | PLATE_SETTINGS
    assert client.post("/settings", data=data).status_code == 303


def new_project(client) -> str:
    r = client.post("/new", data={"report_type": "plate_load"})
    assert r.status_code == 303 and r.headers["location"].startswith("/plate-load/")
    return r.headers["location"].split("/")[2]


def upload(client, project_id, names=SAMPLE_FILES):
    files = [("files", (n, (FIXTURES / n).read_bytes(), DOCX)) for n in names]
    return client.post(f"/plate-load/{project_id}/upload", files=files)


def load(dirs, project_id):
    return models.project_store(dirs[0]).load(project_id)


def test_settings_section(client, dirs, tmp_path):
    save_all_settings(client, tmp_path)
    settings = load_settings(dirs[0])
    assert models.report_no_prefix(settings) == "XX-DJJC-"
    assert [g.serial for g in models.dial_gauges(settings)] == ["BF-01", "BF-02", "BF-03"]  # 与静载共用
    html = client.get("/settings").text
    assert 'id="plate-load"' in html and 'value="XX-DJJC-"' in html
    assert "浅层平板载荷试验" in client.get("/").text


def test_full_flow(client, dirs, tmp_path):
    save_all_settings(client, tmp_path)
    project_id = new_project(client)
    assert upload(client, project_id).status_code == 303
    project = load(dirs, project_id)
    assert len(project.files) == 5 and project.info.project_name == "示例工程"
    html = client.get(f"/plate-load/{project_id}/data").text
    order = [html.index(f">{n}<") for n in ("2-F轴", "12-E轴", "12-F轴", "A-B-1轴", "11-12-A轴")]
    assert order == sorted(order)  # 按测试日期，同一天按上传顺序

    info = INFO_FORM | {"gauge": [GAUGE_1], "jack": [JACK_1]}
    assert client.post(f"/plate-load/{project_id}/info", data=info).status_code == 303
    project = load(dirs, project_id)
    assert project.info.report_no == "XX-DJJC-2026-030" and str(project.fak) == "180"
    assert "2025.04.01～2025.04.02" in client.get(f"/plate-load/{project_id}/info").text
    html = client.get(f"/plate-load/{project_id}/data").text
    assert 'data-fill-all="fak-"' in html and 'data-default="180"' in html

    # 逐点：12-E轴 破坏，12-F轴 fak 改为 170；2-F轴 填与项目相同的值（不单独保存）
    form = {f"point_no-{i}": no for i, no in enumerate(("2-F轴", "12-E轴", "12-F轴", "A-B-1轴", "11-12-A轴"))}
    form |= {"fak-0": "180", "fak-1": "180", "fak-2": "170", "fak-3": "", "fak-4": "180", "failed-1": "1"}
    assert client.post(f"/plate-load/{project_id}/points", data=form).status_code == 303
    project = load(dirs, project_id)
    assert set(project.points) == {"12-E轴", "12-F轴"}
    assert project.points["12-E轴"].failed and str(project.points["12-F轴"].fak) == "170"

    html = client.get(f"/plate-load/{project_id}/preview").text
    assert 'id="pdf-preview"' in html
    assert "12-E轴试验点的地基承载力极限值为324kPa，地基承载力特征值为162kPa，不满足设计要求" in html
    assert "12-F轴：最大荷载 360kPa，与录入的 fak 170kPa 的 2 倍 340kPa 不一致" in html

    r = client.get(f"/plate-load/{project_id}/export/report")
    assert r.status_code == 200 and r.headers["content-type"] == DOCX
    out = dirs[1] / "XX-DJJC-2026-030.docx"
    cells = "\n".join(c.text for t in docx.Document(str(out)).tables for row in t.rows for c in row.cells)
    assert "联系人甲 0000-1234567" in cells and "百分表（0～50mm）：BF-01\n千斤顶（320t）及压力表（0～100MPa）：QJD-01" in cells


def test_upload_errors_and_delete(client, dirs):
    project_id = new_project(client)
    upload(client, project_id, ("point_2-F.docx",))
    r = upload(client, project_id, ("point_2-F.docx",))
    assert r.status_code == 400 and "点号 2-F轴 与已上传的" in r.text
    static = FIXTURES.parents[1] / "pile_static_load" / "fixtures" / "pile_76.docx"
    r = client.post(f"/plate-load/{project_id}/upload", files=[("files", ("pile_76.docx", static.read_bytes(), DOCX))])
    assert r.status_code == 400 and "没有读到“试验点号”" in r.text
    stored = load(dirs, project_id).files[0].stored
    assert client.post(f"/plate-load/{project_id}/files/{stored}/delete").status_code == 303
    assert load(dirs, project_id).files == []


def test_copy_project(client, dirs):
    project_id = new_project(client)
    upload(client, project_id, ("point_2-F.docx",))
    client.post(f"/plate-load/{project_id}/info", data=INFO_FORM)
    r = client.post(f"/plate-load/{project_id}/copy")
    copy = load(dirs, r.headers["location"].split("/")[2])
    assert copy.info.project_name == "示例工程（副本）" and copy.files == [] and str(copy.fak) == "180"
    assert copy.info.report_no == "" and copy.info.report_date is None


def test_preview_lists_problems(client):
    project_id = new_project(client)
    html = client.get(f"/plate-load/{project_id}/preview").text
    assert "还没有上传仪器文件" in html and "未填写设计地基承载力特征值 fak" in html


def test_pdf_preview(client, dirs, tmp_path, monkeypatch):
    """预览与导出页的网页内预览（同其他报告）：生成报告、转 PDF（这里用假的转换）。"""
    from reportgen.common import pdf_convert

    monkeypatch.setattr(pdf_convert, "choose_backend", lambda: pdf_convert.WPS)
    monkeypatch.setattr(pdf_convert, "convert", lambda src, pdf, backend=None: pdf.write_bytes(b"%PDF-1.4\n%%EOF\n") or "wps")
    save_all_settings(client, tmp_path)
    project_id = new_project(client)
    upload(client, project_id)
    client.post(f"/plate-load/{project_id}/info", data=INFO_FORM | {"gauge": [GAUGE_1], "jack": [JACK_1]})
    assert f'data-pdf-preview="/plate-load/{project_id}/preview/report.pdf" >' in client.get(f"/plate-load/{project_id}/preview").text
    r = client.get(f"/plate-load/{project_id}/preview/report.pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
