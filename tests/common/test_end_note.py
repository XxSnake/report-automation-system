"""“（此页以下无正文）”按 WPS 排版决定留不留（用户 2026-12-23）：解析测量结果、按序号删段落、对不上号不删。

WPS 的排版测量（wps_to_pdf.ps1 -Kind notes）只能在用户的 Windows 电脑上运行，这里用假的测量结果。
"""

from __future__ import annotations

import docx
import pytest
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn

from reportgen.common import end_note, pdf_convert
from reportgen.report_types.pile_low_strain import models, report

from ..pile_low_strain.factory import Row, make_project, make_settings

NOTE = end_note.END_NOTE


def body_texts(path) -> list[str]:
    doc = docx.Document(str(path))
    return ["".join(t.text or "" for t in p.iter(qn("w:t"))) for p in doc.element.body.iter(qn("w:p"))]


@pytest.fixture
def low_strain_docx(tmp_path):
    """22 根桩的低应变报告（用户截图中的情形：结论排到页末）。正文中有三段“（此页以下无正文）”：
    首页信息表的检测结论里（下面还有签字区）、八、结论后、附图后。"""
    rows = [Row(str(i), length="12.0", diameter="600") for i in range(1, 23)]
    project = make_project(tmp_path, rows)
    output = report.build_report(project, models.load_inputs(project, tmp_path), make_settings(), tmp_path)
    path = tmp_path / "report.docx"
    output.document.save(str(path))
    return path


def test_parse_measurement():
    assert end_note.parse_measurement("COUNT=2\r\nREMOVE=0\r\n") == (2, [0])
    assert end_note.parse_measurement("COUNT=3\nREMOVE=2,0,2\n") == (3, [0, 2])
    assert end_note.parse_measurement("COUNT=2\nREMOVE=\n") == (2, [])
    assert end_note.parse_measurement("没有找到 WPS 的自动化接口") is None
    assert end_note.parse_measurement("COUNT=2\n") is None


def test_note_paragraphs_in_document_order(low_strain_docx):
    doc = docx.Document(str(low_strain_docx))
    notes = end_note.note_paragraphs(doc.element.body)
    assert len(notes) == 3
    texts = body_texts(low_strain_docx)
    conclusion = next(i for i, t in enumerate(texts) if t.startswith("本次低应变试验共检测22根"))
    assert texts[conclusion + 1] == NOTE  # 第 1 段紧跟八、结论
    assert notes[1].getprevious() is not None and "".join(notes[1].getprevious().itertext()).startswith("本次低应变")


def test_note_paragraphs_skip_text_boxes():
    body = parse_xml(
        f'<w:body {nsdecls("w")}><w:p><w:r><w:t>{NOTE}</w:t></w:r></w:p>'
        f'<w:p><w:r><w:txbxContent><w:p><w:r><w:t>{NOTE}</w:t></w:r></w:p></w:txbxContent></w:r></w:p>'
        f'<w:p><w:r><w:t xml:space="preserve">  （此页以下 无正文） </w:t></w:r></w:p></w:body>'
    )
    assert len(end_note.note_paragraphs(body)) == 2  # 文本框里的不算；空格不影响


def test_apply_removes_only_the_measured_note(low_strain_docx):
    """WPS 量出八、结论后的那段已经到页末（第 1 段）：删掉它，首页和附图后的两段保留。"""
    before = body_texts(low_strain_docx)
    assert end_note.apply(low_strain_docx, 3, [1]) == [1]
    after = body_texts(low_strain_docx)
    assert after.count(NOTE) == 2 and len(after) == len(before) - 1
    conclusion = next(i for i, t in enumerate(after) if t.startswith("本次低应变试验共检测22根"))
    assert after[conclusion + 1] == "九、附图表（测试波形图）"  # 结论后面不再有这句话，接着就是另起一页的附图
    last = len(after) - 1 - after[::-1].index(NOTE)
    assert last > after.index("九、附图表（测试波形图）")  # 附图后的仍在


def test_apply_does_nothing_when_counts_differ(low_strain_docx):
    before = low_strain_docx.read_bytes()
    assert end_note.apply(low_strain_docx, 4, [1]) == []  # WPS 数出 4 段、文件里只有 3 段：对不上号，不删
    assert end_note.apply(low_strain_docx, 3, [5]) == []
    assert end_note.apply(low_strain_docx, 3, []) == []
    assert low_strain_docx.read_bytes() == before


def test_remove_note_keeps_section_break_and_cell_paragraph():
    body = parse_xml(
        f'<w:body {nsdecls("w")}>'
        f'<w:p><w:pPr><w:sectPr/></w:pPr><w:r><w:t>{NOTE}</w:t></w:r></w:p>'
        f'<w:tbl><w:tr><w:tc><w:p><w:r><w:t>{NOTE}</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
        f'<w:p><w:r><w:t>{NOTE}</w:t></w:r></w:p></w:body>'
    )
    for p in end_note.note_paragraphs(body):
        end_note.remove_note(p)
    paragraphs = list(body.iter(qn("w:p")))
    assert len(paragraphs) == 2  # 带分节符的段落、单元格里唯一的段落只清空文字
    assert paragraphs[0].find(f"{qn('w:pPr')}/{qn('w:sectPr')}") is not None
    assert not list(body.iter(qn("w:t")))


def test_trim_uses_wps_measurement(low_strain_docx, monkeypatch):
    calls = []

    def measure(src):
        calls.append(src)
        return "COUNT=3\r\nREMOVE=1\r\n"

    monkeypatch.setattr(pdf_convert, "measure_end_notes", measure)
    assert end_note.trim(low_strain_docx, pdf_convert.WPS) == [1]
    assert calls == [low_strain_docx]
    texts = body_texts(low_strain_docx)
    assert texts.count(NOTE) == 2
    assert not any(a.startswith("本次低应变试验共检测22根") and b == NOTE for a, b in zip(texts, texts[1:]))


def test_trim_keeps_notes_without_wps(low_strain_docx, monkeypatch):
    before = low_strain_docx.read_bytes()
    monkeypatch.setattr(pdf_convert, "measure_end_notes", lambda src: pytest.fail("不该调用 WPS"))
    assert end_note.trim(low_strain_docx, pdf_convert.LIBREOFFICE) is None  # LibreOffice 排版与 WPS 不同，不据此删
    monkeypatch.setattr(pdf_convert, "choose_backend", lambda: None)
    assert end_note.trim(low_strain_docx) is None
    # WPS 测量失败（autouse 夹具）或输出看不懂：照旧保留
    monkeypatch.setattr(pdf_convert, "measure_end_notes", lambda src: "出错了")
    assert end_note.trim(low_strain_docx, pdf_convert.WPS) is None
    assert low_strain_docx.read_bytes() == before


def test_measure_command_line(tmp_path, monkeypatch):
    """调用 PowerShell 脚本的 notes 模式（不导出 PDF）；脚本出错时抛出给用户看的说明。"""
    import subprocess

    seen = []

    def run(cmd, what):
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "COUNT=1\r\nREMOVE=\r\n".encode(), b"")

    monkeypatch.undo()  # 去掉 autouse 夹具对 measure_end_notes 的替换
    monkeypatch.setattr(pdf_convert, "_run", run)
    src = tmp_path / "report.docx"
    assert pdf_convert.measure_end_notes(src).splitlines() == ["COUNT=1", "REMOVE="]
    cmd = seen[0]
    assert cmd[cmd.index("-File") + 1] == str(pdf_convert.WPS_SCRIPT)
    assert cmd[cmd.index("-Kind") + 1] == "notes" and "-Pdf" not in cmd and cmd[cmd.index("-Src") + 1] == str(src)

    monkeypatch.setattr(pdf_convert, "_run", lambda cmd, what: subprocess.CompletedProcess(cmd, 3, "排版测量：出错".encode(), b""))
    with pytest.raises(pdf_convert.PreviewError, match="WPS 排版测量失败：排版测量：出错"):
        pdf_convert.measure_end_notes(src)


def test_wps_script_has_notes_mode():
    """脚本须是 UTF-8 带 BOM、CRLF（Windows PowerShell 5.1）；notes 模式的阈值与 end_note.NOTE_LINES 相同。"""
    raw = pdf_convert.WPS_SCRIPT.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    script = raw[3:].decode("utf-8")
    assert "'notes'" in script and f"$EndNote = '{NOTE}'" in script
    assert f"$NoteLines = {end_note.NOTE_LINES}" in script
