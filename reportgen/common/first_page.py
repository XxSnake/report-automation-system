"""首页表格始终留在一页上（静载、浅层平板载荷共用；pile-static-load.md §6，用户 2026-12-07 WPS 实测）。

模板中“检测结论”（或“检验检测结论”）下面一行有最小高度，让首页表格正好占满一页；上面各行比模板多出几行字时
（检测日期多、勾选的仪器多……），表格变高，“报告日期”就被挤到下一页，留下几乎空白的一页。
按各格文字估计行数，比模板多出几行，就把结论一行的最小高度减少几行的高度，再多留一点余量（WPS 的排版比估计略紧）；
但不小于结论文字本身需要的高度。检测日期不连续时，按格宽自己分行（行末是“、”，下一行从日期开始，左对齐）。
"""

from __future__ import annotations

import copy
import math

from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph
from lxml import etree

from reportgen.common import docx_report as wr
from reportgen.common.docx_report import W_P, W_R, W_TR

LINE = 330  # 缇：首页表格五号字一行的高度（含行距），略往大估
SLACK = 400  # 缇：余量（约 0.7 cm）
CHAR = 210  # 缇：五号字（10.5 磅）一个汉字宽
CELL_PADDING = 220  # 缇：格子左右边距合计


def _cell_width(tc: etree._Element) -> int:
    width_el = tc.find(qn("w:tcPr") + "/" + qn("w:tcW"))
    return int(width_el.get(qn("w:w"))) if width_el is not None and width_el.get(qn("w:w")) else 2000


def cell_lines(tc: etree._Element) -> int:
    """格子里文字大约占几行：每段按格宽折行。"""
    per_line = max(1.0, (_cell_width(tc) - CELL_PADDING) / CHAR)
    total = 0
    for p in tc.iter(W_P):
        segments, current = [], ""
        for el in p.iter(qn("w:t"), qn("w:br")):  # 手动换行分开算
            if el.tag == qn("w:br"):
                segments.append(current)
                current = ""
            else:
                current += el.text or ""
        segments.append(current)
        total += sum(max(1, math.ceil(wr.em_width(s.strip()) / per_line)) for s in segments)
    return total


def row_lines(table: etree._Element) -> list[int]:
    """表格各行的行数（取一行中最多的格子）。"""
    return [max(cell_lines(tc) for tc in wr.cells(tr)) for tr in table.findall(W_TR)]


def wrap_dates(tc: etree._Element) -> None:
    """检测日期不连续时（“2023.09.01、2023.09.08、……”）按格宽自己分行：每行放得下几个就放几个，
    行末是“、”，下一行从日期开始；左对齐。原来交给 WPS/LibreOffice 折行，两端对齐时“、”被拉开，
    或者“、”落到下一行行首（用户 2026-12-07）。"""
    paragraphs = list(tc.iter(W_P))
    if len(paragraphs) != 1:
        return
    p = paragraphs[0]
    Paragraph(p, None).paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
    items = [s for s in wr.text(p).strip().split("、") if s]
    capacity = (_cell_width(tc) - CELL_PADDING) / CHAR
    lines, line = [], ""
    for k, item in enumerate(items):
        piece = item + ("、" if k < len(items) - 1 else "")
        if line and wr.em_width(line + piece) > capacity:
            lines.append(line)
            line = ""
        line += piece
    lines.append(line)
    if len(lines) == 1:
        return
    runs = list(p.iter(W_R))
    rpr = runs[0].find(qn("w:rPr")) if runs else None
    for r in runs:
        r.getparent().remove(r)
    for k, s in enumerate(lines):
        run = etree.SubElement(p, W_R)
        if rpr is not None:
            run.append(copy.deepcopy(rpr))
        if k:
            etree.SubElement(run, qn("w:br"))
        wr.set_t(etree.SubElement(run, qn("w:t")), s)


def fit_first_page(table: etree._Element, template_lines: list[int], conclusion_label: str,
                   date_label: str = "检测日期") -> None:
    """template_lines 为填数之前（模板）的 `row_lines(table)`。conclusion_label 是结论标题一行的文字，
    它下面一行（结论正文）的最小高度随上面多出的行数减小。"""
    rows = table.findall(W_TR)
    k = next(i for i, tr in enumerate(rows) if wr.text(tr).strip() == conclusion_label)
    for tr in rows[:k]:
        tcs = wr.cells(tr)
        for a, b in zip(tcs, tcs[1:]):  # 标签格后面的那一格
            if wr.text(a).replace(" ", "").strip() == date_label:
                wrap_dates(b)
    now = row_lines(table)
    extra = sum(max(0, a - b) for a, b in zip(now[:k], template_lines[:k]))
    height = rows[k + 1].find(qn("w:trPr") + "/" + qn("w:trHeight"))
    if height is None:
        return
    needed = cell_lines(wr.cells(rows[k + 1])[0]) * LINE + 300
    old = int(height.get(qn("w:val")))
    height.set(qn("w:val"), str(max(needed, old - extra * LINE - SLACK)))
