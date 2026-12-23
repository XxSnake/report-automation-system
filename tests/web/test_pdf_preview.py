"""在网页里预览报告（用户 2026-12-07）：生成 → 转 PDF → 内嵌显示；内容不变不重转；失败时的说明页。

大部分测试用假的转换（直接写一个小 PDF），只有 test_real_libreoffice_conversion 真的调用 LibreOffice。
WPS 只在 Windows 上有，这里只核对调用 PowerShell 的命令行和出错时的提示；实际转换由用户在办公室电脑上验证。
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from reportgen.common import pdf_convert
from reportgen.web import pdf_preview

from .test_app import client, dirs, enter_sample, new_project, save_company_settings  # noqa: F401  （夹具）

FAKE_PDF = b"%PDF-1.4\n% fake preview\n%%EOF\n"


@pytest.fixture
def fake_convert(monkeypatch):
    """假的转换：记录被转换的文件，写一个小 PDF。"""
    calls: list[Path] = []

    def convert(src: Path, pdf: Path, backend=None) -> str:
        calls.append(src)
        pdf.write_bytes(FAKE_PDF)
        return backend or pdf_convert.WPS

    monkeypatch.setattr(pdf_convert, "choose_backend", lambda: pdf_convert.WPS)
    monkeypatch.setattr(pdf_convert, "convert", convert)
    return calls


def _ready_indoor(client) -> str:  # noqa: F811
    save_company_settings(client)
    project_id = new_project(client)
    enter_sample(client, project_id)
    return project_id


def test_preview_report_and_raw_records(client, dirs, fake_convert):  # noqa: F811
    project_id = _ready_indoor(client)
    r = client.get(f"/indoor-air/{project_id}/preview/report.pdf")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"].startswith("inline")  # 在页面里显示，不是下载
    assert r.headers["cache-control"] == "no-store" and r.headers["x-preview-backend"] == "WPS"
    assert r.content == FAKE_PDF
    assert [p.suffix for p in fake_convert] == [".docx"]

    r = client.get(f"/indoor-air/{project_id}/preview/raw.pdf")
    assert r.status_code == 200 and [p.suffix for p in fake_convert] == [".docx", ".xlsx"]
    assert not list(dirs[1].glob("*.docx")) and not list(dirs[1].glob("*.xlsx"))  # 预览不往 output/ 放文件
    assert client.get(f"/indoor-air/{project_id}/preview/other.pdf").status_code == 404


def test_same_content_is_not_converted_again(client, dirs, fake_convert):  # noqa: F811
    project_id = _ready_indoor(client)
    client.get(f"/indoor-air/{project_id}/preview/report.pdf")
    client.get(f"/indoor-air/{project_id}/preview/report.pdf")
    assert len(fake_convert) == 1  # 数据没改：直接返回上次的 PDF
    folder = dirs[1] / pdf_preview.PREVIEW_DIR / project_id
    first = list(folder.glob("report-*.pdf"))
    assert len(first) == 1

    from .test_app import info_form
    from ..indoor_air.factory import make_project
    form = info_form(make_project()) | {"project_name": "改过的工程名称"}
    assert client.post(f"/indoor-air/{project_id}/info", data=form).status_code == 303
    client.get(f"/indoor-air/{project_id}/preview/report.pdf")
    assert len(fake_convert) == 2  # 数据改了：重新转换
    second = list(folder.glob("report-*.pdf"))
    assert len(second) == 1 and second != first  # 旧的删掉，只留最新的


def test_cannot_preview_incomplete_project(client, fake_convert):  # noqa: F811
    save_company_settings(client)
    project_id = new_project(client)
    r = client.get(f"/indoor-air/{project_id}/preview/report.pdf")
    assert r.status_code == 400 and "还不能预览" in r.text and "未录入" in r.text
    assert fake_convert == []


def test_no_converter_and_conversion_failure(client, monkeypatch):  # noqa: F811
    project_id = _ready_indoor(client)
    monkeypatch.setattr(pdf_convert, "choose_backend", lambda: None)
    r = client.get(f"/indoor-air/{project_id}/preview/report.pdf")
    assert r.status_code == 503 and "没有找到 WPS" in r.text and "下载" in r.text

    def failing(src, pdf, backend=None):
        raise pdf_convert.PreviewError("WPS 在 120 秒内没有完成，可能被弹窗挡住了")

    monkeypatch.setattr(pdf_convert, "choose_backend", lambda: pdf_convert.WPS)
    monkeypatch.setattr(pdf_convert, "convert", failing)
    r = client.get(f"/indoor-air/{project_id}/preview/report.pdf")
    assert r.status_code == 500 and "预览失败" in r.text and "弹窗" in r.text


def test_preview_card_on_page(client, fake_convert):  # noqa: F811
    project_id = new_project(client)
    html = client.get(f"/indoor-air/{project_id}/preview").text
    assert 'id="pdf-preview"' in html and "预览检验检测报告" in html and "预览原始记录表" in html
    assert 'data-pdf-preview="/indoor-air/%s/preview/report.pdf" disabled' % project_id in html  # 未录入完不能预览

    project_id = _ready_indoor(client)
    html = client.get(f"/indoor-air/{project_id}/preview").text
    assert 'data-pdf-preview="/indoor-air/%s/preview/report.pdf" >' % project_id in html  # 录入完整：按钮可用


def test_delete_project_removes_previews(client, dirs, fake_convert):  # noqa: F811
    project_id = _ready_indoor(client)
    client.get(f"/indoor-air/{project_id}/preview/report.pdf")
    folder = dirs[1] / pdf_preview.PREVIEW_DIR / project_id
    assert folder.is_dir()
    client.post(f"/indoor-air/{project_id}/delete")
    assert not folder.exists()


def test_pile_reports_preview(client, dirs, tmp_path, fake_convert):  # noqa: F811
    from .test_pile_low_strain import SUMMARY, WAVEFORMS, new_pile_project, save_all_settings, upload
    from .test_pile_low_strain import INFO_FORM as LOW_STRAIN_INFO

    save_all_settings(client, tmp_path)
    project_id = new_pile_project(client)
    upload(client, project_id, SUMMARY.read_bytes(), WAVEFORMS.read_bytes())
    client.post(f"/pile-low-strain/{project_id}/info", data=LOW_STRAIN_INFO)
    assert 'id="pdf-preview"' in client.get(f"/pile-low-strain/{project_id}/preview").text
    r = client.get(f"/pile-low-strain/{project_id}/preview/report.pdf")
    assert r.status_code == 200 and r.content == FAKE_PDF, r.text[:300]


def test_static_load_preview(client, dirs, tmp_path, fake_convert):  # noqa: F811
    from .test_pile_static_load import GAUGE_1, INFO_FORM, JACK_1, new_project as new_static, save_settings, upload

    save_settings(client, tmp_path)
    project_id = new_static(client)
    upload(client, project_id)
    client.post(f"/pile-static-load/{project_id}/info", data=INFO_FORM | {"gauge": [GAUGE_1], "jack": [JACK_1]})
    assert 'id="pdf-preview"' in client.get(f"/pile-static-load/{project_id}/preview").text
    r = client.get(f"/pile-static-load/{project_id}/preview/report.pdf")
    assert r.status_code == 200 and r.content == FAKE_PDF, r.text[:300]


def test_content_key_ignores_document_properties(tmp_path):
    import zipfile

    a, b = tmp_path / "a.docx", tmp_path / "b.docx"
    for path, created in ((a, "2026-12-07T08:00:00Z"), (b, "2026-12-07T09:30:00Z")):
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("word/document.xml", "<w:document/>")
            z.writestr("docProps/core.xml", f"<created>{created}</created>")
    assert pdf_preview.content_key(a) == pdf_preview.content_key(b)
    with zipfile.ZipFile(b, "a") as z:
        z.writestr("word/header1.xml", "<w:hdr/>")
    assert pdf_preview.content_key(a) != pdf_preview.content_key(b)


# ---------------------------------------------------------------- 转换程序


def test_backend_choice(monkeypatch):
    monkeypatch.setenv("REPORTGEN_PREVIEW_BACKEND", "wps")
    assert pdf_convert.choose_backend() == pdf_convert.WPS
    monkeypatch.setenv("REPORTGEN_PREVIEW_BACKEND", "")
    monkeypatch.setattr(pdf_convert, "_wps_registered", lambda: False)
    monkeypatch.setattr(pdf_convert, "_soffice", lambda: None)
    assert pdf_convert.choose_backend() is None
    monkeypatch.setattr(pdf_convert, "_soffice", lambda: "/usr/bin/soffice")
    assert pdf_convert.choose_backend() == pdf_convert.LIBREOFFICE
    monkeypatch.setattr(pdf_convert, "_wps_registered", lambda: True)
    assert pdf_convert.choose_backend() == pdf_convert.WPS  # 有 WPS 时优先用 WPS


def test_wps_command_and_errors(monkeypatch, tmp_path):
    """WPS：通过 PowerShell 调用 wps_to_pdf.ps1；失败时把脚本输出的原因告诉用户；超时时提示可能被弹窗挡住。"""
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 3, "ExportAsFixedFormat：文件已损坏".encode("utf-8"), b"")

    monkeypatch.setattr(pdf_convert.subprocess, "run", fake_run)
    src = tmp_path / "示例.xlsx"
    src.write_bytes(b"x")
    with pytest.raises(pdf_convert.PreviewError, match="WPS 导出 PDF 失败：ExportAsFixedFormat：文件已损坏"):
        pdf_convert._convert_wps(src, tmp_path / "out.pdf")
    cmd = seen["cmd"]
    assert cmd[0] == "powershell" and str(pdf_convert.WPS_SCRIPT) in cmd
    assert cmd[cmd.index("-Kind") + 1] == "sheet" and cmd[cmd.index("-Src") + 1] == str(src)

    def timeout(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    monkeypatch.setattr(pdf_convert.subprocess, "run", timeout)
    with pytest.raises(pdf_convert.PreviewError, match="弹窗"):
        pdf_convert._convert_wps(tmp_path / "a.docx", tmp_path / "out.pdf")


def test_wps_script_encoding():
    """wps_to_pdf.ps1 须为 UTF-8 带 BOM（Windows PowerShell 5.1 才能读对中文）、CRLF 换行。"""
    raw = pdf_convert.WPS_SCRIPT.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    assert raw.count(b"\r\n") == raw.count(b"\n")
    text = raw.decode("utf-8-sig")
    assert "KWps.Application" in text and "ExportAsFixedFormat" in text and "$KeepRunning" in text


@pytest.mark.skipif(pdf_convert._soffice() is None, reason="没有安装 LibreOffice")
def test_real_libreoffice_conversion(client, dirs, monkeypatch):  # noqa: F811
    monkeypatch.setenv("REPORTGEN_PREVIEW_BACKEND", "libreoffice")
    project_id = _ready_indoor(client)
    r = client.get(f"/indoor-air/{project_id}/preview/report.pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF") and r.headers["x-preview-backend"] == "LibreOffice"


def _note_count(path: Path) -> int:
    import docx

    from reportgen.common import end_note
    return len(end_note.note_paragraphs(docx.Document(str(path)).element.body))


def test_end_notes_trimmed_before_preview_and_export(client, dirs, tmp_path, monkeypatch):  # noqa: F811
    """预览和导出的报告都先按 WPS 排版删掉到了页末的“（此页以下无正文）”（用户 2026-12-23），两者一致。"""
    from .test_pile_low_strain import SUMMARY, WAVEFORMS, new_pile_project, save_all_settings, upload
    from .test_pile_low_strain import INFO_FORM as LOW_STRAIN_INFO

    measured: list[int] = []

    def measure(src: Path) -> str:  # 低应变报告有 3 段：首页、八、结论后、附图后；假定结论后那段到了页末
        measured.append(_note_count(src))
        return "COUNT=3\r\nREMOVE=1\r\n"

    converted: list[int] = []

    def convert(src: Path, pdf: Path, backend=None) -> str:
        converted.append(_note_count(src))
        pdf.write_bytes(FAKE_PDF)
        return pdf_convert.WPS

    monkeypatch.setattr(pdf_convert, "choose_backend", lambda: pdf_convert.WPS)
    monkeypatch.setattr(pdf_convert, "measure_end_notes", measure)
    monkeypatch.setattr(pdf_convert, "convert", convert)
    save_all_settings(client, tmp_path)
    project_id = new_pile_project(client)
    upload(client, project_id, SUMMARY.read_bytes(), WAVEFORMS.read_bytes())
    client.post(f"/pile-low-strain/{project_id}/info", data=LOW_STRAIN_INFO)

    assert client.get(f"/pile-low-strain/{project_id}/preview/report.pdf").status_code == 200
    assert measured == [3] and converted == [2]  # 转换的是删掉一段后的文件
    client.get(f"/pile-low-strain/{project_id}/preview/report.pdf")
    assert measured == [3] and converted == [2]  # 内容没变：用缓存，不再测量

    r = client.get(f"/pile-low-strain/{project_id}/export/report")
    assert r.status_code == 200 and measured == [3, 3]
    saved = dirs[1] / "XX-DJJC-2026-001.docx"
    assert _note_count(saved) == 2
    out = tmp_path / "downloaded.docx"
    out.write_bytes(r.content)
    assert _note_count(out) == 2  # 下载的就是处理后的文件


def test_preview_cache_key_changes_with_cache_version(tmp_path, monkeypatch):
    """转换前的处理（删“此页以下无正文”）是新加的：以前缓存的 PDF 不能再用。"""
    import zipfile

    src = tmp_path / "a.docx"
    with zipfile.ZipFile(src, "w") as z:
        z.writestr("word/document.xml", "<x/>")
    key = pdf_preview.content_key(src)
    monkeypatch.setattr(pdf_preview, "CACHE_VERSION", b"other")
    assert pdf_preview.content_key(src) != key
