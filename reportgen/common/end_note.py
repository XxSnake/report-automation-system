"""“（此页以下无正文）”按排版结果决定留不留（用户 2026-12-23）。

模板在结论、附图等正文最后一部分后面写“（此页以下无正文）”，是为了说明下面的大片空白不是漏印。
正文已经排到页末时（下面只剩一两行），或者这句话被单独挤到下一页时，就不应该再加。

这句话下面还剩多少空白，生成 docx 时并不知道：行高、表格行高在 WPS 和 LibreOffice 里就差好几行
（22 根桩的低应变报告，LibreOffice 里结论下面还空 4 行，WPS 里已经到最后一行）。所以由用户打开、
打印报告用的 WPS 实际排一次版来判断（`wps_to_pdf.ps1 -Kind notes`）：

- 这句话下面同一页还有别的内容（如首页结论后面的签字区）：保留；
- 它前面的正文在上一页，它单独排到了新的一页：删掉；
- 它这一行的顶端到版心底部不足 NOTE_LINES 行（即下面的空白只剩一两行）：删掉；
- 其余（下面有大片空白）：保留。

导出报告和网页预览都先这样处理再给出文件，两者一致。没有 WPS（用 LibreOffice 预览或都没有）、
或 WPS 测量失败时，照旧全部保留，不影响导出。
"""

from __future__ import annotations

import re
from pathlib import Path

import docx
from docx.oxml.ns import qn
from lxml import etree

from .docx_report import own_texts

END_NOTE = "（此页以下无正文）"
NOTE_LINES = 2.5  # 与 wps_to_pdf.ps1 中的 $NoteLines 相同：空白不足 2.5 行（即只剩一两行）时不加

_W_P = qn("w:p")
_SKIP = (qn("w:txbxContent"), "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback")


def _clean(s: str) -> str:
    return re.sub(r"\s", "", s)


def note_paragraphs(body: etree._Element) -> list[etree._Element]:
    """正文中（不含文本框）文字为“（此页以下无正文）”的段落，按文档顺序；与 WPS 中 Document.Paragraphs 的顺序一致。"""
    notes = []
    for p in body.iter(_W_P):
        if any(a.tag in _SKIP for a in p.iterancestors()):
            continue
        if _clean("".join(t.text or "" for t in own_texts(p))) == END_NOTE:
            notes.append(p)
    return notes


def remove_note(p: etree._Element) -> None:
    """删掉一段“（此页以下无正文）”。段落带分节符或是单元格里唯一的段落时不能删段落，只清空文字。"""
    parent = p.getparent()
    has_sect = p.find(f"{qn('w:pPr')}/{qn('w:sectPr')}") is not None
    only_in_cell = parent.tag == qn("w:tc") and len(parent.findall(_W_P)) == 1
    if has_sect or only_in_cell:
        for child in list(p):
            if child.tag != qn("w:pPr"):
                p.remove(child)
    else:
        parent.remove(p)


def parse_measurement(output: str) -> tuple[int, list[int]] | None:
    """解析 wps_to_pdf.ps1 -Kind notes 的输出：COUNT=段数，REMOVE=要删的序号（从 0 起，逗号分隔）。格式不对时为 None。"""
    count = re.search(r"^COUNT=(\d+)\s*$", output, re.M)
    remove = re.search(r"^REMOVE=([\d,]*)\s*$", output, re.M)
    if not count or not remove:
        return None
    ordinals = sorted({int(x) for x in remove.group(1).split(",") if x})
    return int(count.group(1)), ordinals


def apply(path: Path, count: int, ordinals: list[int]) -> list[int]:
    """按测量结果删掉 docx 中的第 ordinals 段“（此页以下无正文）”并保存，返回实际删掉的序号。

    文件中的段数与 WPS 数出的 count 不同时（对不上号），什么也不删。"""
    if not ordinals:
        return []
    document = docx.Document(str(path))
    notes = note_paragraphs(document.element.body)
    if len(notes) != count or any(i >= count for i in ordinals):
        return []
    for i in ordinals:
        remove_note(notes[i])
    document.save(str(path))
    return ordinals


def trim(path: Path | str, backend: str | None = None) -> list[int] | None:
    """用 WPS 排版判断 path（docx）中每段“（此页以下无正文）”留不留，删掉不该加的并保存。

    返回删掉的序号；没有 WPS 或测量失败时返回 None，文件不变。"""
    from . import pdf_convert  # 避免循环引用：pdf_convert 不依赖本模块

    path = Path(path)
    backend = backend or pdf_convert.choose_backend()
    if backend != pdf_convert.WPS:
        return None
    try:
        output = pdf_convert.measure_end_notes(path)
    except pdf_convert.PreviewError:
        return None
    parsed = parse_measurement(output)
    if parsed is None:
        return None
    return apply(path, *parsed)
