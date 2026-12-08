"""报告附件：复制 RS-JYC 仪器文件中的汇总表和曲线表（静载、浅层平板载荷共用）。

每个文件复制汇总表上方的段落（标题、工程名称、编号、尺寸）、汇总表、曲线表（含原始 EMF，相同图片只存一份）；
不放详测表。标题换成报告类型的写法，工程名称换成项目信息中的写法，另可按报告类型补单位等。
汇总表、曲线表各从新的一页开始；文末段落设为极小，避免最后一张曲线表后多出一页空白。
"""

from __future__ import annotations

import copy
import hashlib
import re
from collections.abc import Callable, Iterable
from typing import Protocol

from docx.document import Document
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.parts.image import ImagePart
from docx.text.paragraph import Paragraph
from lxml import etree

from reportgen.common import docx_report as wr
from reportgen.common.docx_report import W_P, set_paragraph_text

_W14 = "http://schemas.microsoft.com/office/word/2010/wordml"
_THEME_FONT_ATTRS = [qn(f"w:{a}") for a in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme")]
_PROJECT = re.compile(r"(工程名称[:：]).*$")

Substitution = tuple[re.Pattern, Callable[[re.Match], str]]


class LoadTestFile(Protocol):
    """读出的仪器文件（静载 PileTest、平板载荷 PlateTest 都有这些属性）。"""

    document: Document
    summary_heading: list[etree._Element]
    summary_table: etree._Element
    curve_table: etree._Element


def clear_after(doc: Document, anchor: etree._Element) -> None:
    """删掉 anchor 之后直到文末分节属性之前的全部内容（模板中作版式参考的附件），并去掉不再用的图片关系。"""
    body = doc.element.body
    removed: set[str] = set()
    el = anchor.getnext()
    while el is not None and el.tag != qn("w:sectPr"):
        nxt = el.getnext()
        removed |= {b.get(qn("r:embed")) for b in el.iter(qn("a:blip"))}
        body.remove(el)
        el = nxt
    used = {b.get(qn("r:embed")) for b in body.iter(qn("a:blip"))}
    for rid in removed - used:
        doc.part.drop_rel(rid)


def append_tests(doc: Document, tests: Iterable[LoadTestFile], title: str, project_name: str,
                 substitutions: Iterable[Substitution] = ()) -> None:
    """在文末（分节属性之前）依次放入各文件的汇总表和曲线表。"""
    body = doc.element.body
    end = body.find(qn("w:sectPr"))
    subs = [(_PROJECT, lambda m: m.group(1) + project_name), *substitutions]
    images: dict[str, str] = {}
    doc_pr_ids = [int(x.get("id")) for x in body.iter(qn("wp:docPr")) if (x.get("id") or "").isdigit()]
    next_id = [max(doc_pr_ids, default=0) + 1]
    for test in tests:
        elements = [copy.deepcopy(p) for p in test.summary_heading]
        elements.append(copy.deepcopy(test.summary_table))
        elements.append(tiny_paragraph())  # 两个表格之间要有段落（曲线表第一段自带段前分页）
        curve = copy.deepcopy(test.curve_table)
        elements.append(curve)
        heading = elements[0]
        set_paragraph_text(heading, title)
        Paragraph(heading, None).paragraph_format.page_break_before = True
        Paragraph(next(curve.iter(W_P)), None).paragraph_format.page_break_before = True
        for el in elements:
            _adopt(doc, test, el, images, next_id)
            for p in el.iter(W_P):
                for pattern, repl in subs:
                    wr.sub(p, pattern, repl)
            end.addprevious(el)
    end.addprevious(tiny_paragraph())


def tiny_paragraph() -> etree._Element:
    return parse_xml(
        f'<w:p {nsdecls("w")}><w:pPr><w:snapToGrid w:val="0"/>'
        '<w:spacing w:before="0" w:after="0" w:line="20" w:lineRule="exact"/>'
        '<w:rPr><w:sz w:val="2"/></w:rPr></w:pPr></w:p>'
    )


def _adopt(doc: Document, test: LoadTestFile, el: etree._Element, images: dict, next_id: list[int]) -> None:
    """复制来的内容放进报告前的处理：不用原文件的样式和主题字体（报告里没有，套用报告正文的宋体、
    Times New Roman），图片换成报告中的关系编号（相同的图片只存一份），图片编号不重复。"""
    for tag in ("w:tblStyle", "w:pStyle", "w:rStyle"):
        for style in list(el.iter(qn(tag))):
            style.getparent().remove(style)
    for fonts in el.iter(qn("w:rFonts")):
        for attr in _THEME_FONT_ATTRS:
            fonts.attrib.pop(attr, None)
    for node in el.iter():
        for attr in (f"{{{_W14}}}paraId", f"{{{_W14}}}textId"):
            node.attrib.pop(attr, None)
    for doc_pr in el.iter(qn("wp:docPr"), qn("pic:cNvPr")):
        doc_pr.set("id", str(next_id[0]))
        if doc_pr.tag == qn("pic:cNvPr"):
            next_id[0] += 1
    for blip in el.iter(qn("a:blip")):
        blip.set(qn("r:embed"), _copy_image(doc, test, blip.get(qn("r:embed")), images))


def _copy_image(doc: Document, test: LoadTestFile, rid: str, images: dict) -> str:
    """把仪器文件中的图片原样（EMF）放进报告，返回报告中的关系编号。"""
    src = test.document.part.related_parts[rid]
    digest = hashlib.sha1(src.blob).hexdigest()
    if digest not in images:
        ext = src.partname.ext or "bin"
        partname = doc.part.package.next_partname(f"/word/media/image%d.{ext}")
        images[digest] = doc.part.relate_to(ImagePart(partname, src.content_type, src.blob), RT.IMAGE)
    return images[digest]
