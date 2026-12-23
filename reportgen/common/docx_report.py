"""检验检测报告（Word）各报告类型共用的处理：以公司现行报告的脱敏副本为模板，用 python-docx 改 XML。

各报告类型的 `report.py` 只决定“填什么、改哪里”，具体做法都在这里，保证各类报告的版式修改一致
（indoor-air.md §5.2、pile-low-strain.md §5）：

- 占位符替换（可跨多个 run，保留占位符开头所在 run 的格式）、残留占位符检查；
- 公司信息占位符、Logo（保持比例缩放到原图片框）；
- 封面栏目（标签、值、下划线起止对齐，短值居中，长值换行左对齐）、页眉去横线、“共 N 页”改为页数域；
- 声明第 1、4、6 条的修改，“声明”段前分页、上方不空行；
- 签字区（三条签名横线，“批准、审核、主检”居中在横线下方）；
- 表格单元格写字、行属性（跨页重复表头、行不跨页断开）；
- 模拟项目水印、文档属性清理。
"""

from __future__ import annotations

import copy
import re
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from docx.document import Document
from docx.enum.text import WD_TAB_ALIGNMENT
from docx.image.exceptions import UnrecognizedImageError
from docx.oxml import parse_xml
from docx.oxml.ns import qn
from docx.parts.hdrftr import FooterPart, HeaderPart
from docx.shared import Emu, Twips
from docx.text.paragraph import Paragraph
from lxml import etree

from .errors import ValidationError
from .settings import LOGO_FIELDS, Settings

W_P, W_R, W_T, W_TC, W_TR, W_TBL = (qn(f"w:{t}") for t in ("p", "r", "t", "tc", "tr", "tbl"))


@dataclass
class ReportOutput:
    document: Document
    warnings: list[str] = field(default_factory=list)  # 需要检测人员核查的问题（不影响输出）
    notices: list[str] = field(default_factory=list)  # 其他提示，如 Logo 未配置
    path: Path | None = None  # write_report 保存的文件


def fmt_date(d: date) -> str:
    """报告中的日期写法：2026年8月4日（不补零）。"""
    return f"{d.year}年{d.month}月{d.day}日"


# 日期还没确定时报告中的写法：留出空位，打印后可手写（用户 2026-12-21：确定不了具体时间的项目允许留空，先出报告）
BLANK_DATE = "\u3000\u3000年\u3000\u3000月\u3000\u3000日"


def fmt_date_or_blank(d: date | None) -> str:
    """有日期时同 fmt_date；没填时为 BLANK_DATE。"""
    return BLANK_DATE if d is None else fmt_date(d)


def safe_filename(stem: str) -> str:
    return re.sub(r'[\\/:*?"<>|]', "_", stem)


# ---------------------------------------------------------------- 本机设置：公司信息、Logo


def company_placeholders(settings: Settings) -> tuple[dict[str, str], list[str]]:
    """公司信息占位符的值，以及未填写的项（“本机设置未填写××”）。"""
    errors = [f"本机设置未填写{label}" for label in settings.missing_company_fields()]
    values = {
        "company": settings.company,
        "company_address": settings.company_address,
        "company_address_short": settings.company_address_short,
        "company_postcode": settings.company_postcode,
        "company_phone": settings.company_phone,
        "company_fax": settings.company_fax,
    }
    return values, errors


def logo_files(settings: Settings, data_root: Path | str) -> tuple[dict[str, Path], list[str]]:
    """已配置的 Logo 文件；未配置时给出提示，配置了但文件不存在时报错（ValidationError）。"""
    logos: dict[str, Path] = {}
    notices: list[str] = []
    errors: list[str] = []
    for name, label in LOGO_FIELDS:
        path = settings.logo_path(name, data_root)
        if path is None:
            notices.append(f"本机设置未配置{label}，报告中保留灰色占位图")
        elif not path.is_file():
            errors.append(f"{label}图片不存在：{path}")
        else:
            logos[name] = path
    if errors:
        raise ValidationError(errors)
    return logos, notices


def missing_logos(settings: Settings, data_root: Path | str) -> list[str]:
    """未配置或文件不存在的 Logo（中文名称），用于首页“本机设置还没有填完”的提示。"""
    missing = []
    for name, label in LOGO_FIELDS:
        path = settings.logo_path(name, data_root)
        if path is None or not path.is_file():
            missing.append(label)
    return missing


# ---------------------------------------------------------------- 文本替换（保留格式，可跨 run）


def own_texts(p: etree._Element) -> list[etree._Element]:
    """段落自己的 w:t（不含文本框里嵌套段落的文字）。"""
    return [t for t in p.iter(W_T) if next(t.iterancestors(W_P)) is p]


def set_t(t: etree._Element, text: str) -> None:
    t.text = text
    t.set(qn("xml:space"), "preserve")


def sub(p: etree._Element, pattern: re.Pattern, repl: Callable[[re.Match], str]) -> int:
    """在段落中按正则替换（匹配可以跨多个 run），替换文字放在匹配开头所在的 run 中。返回替换次数。"""
    ts = own_texts(p)
    texts = [t.text or "" for t in ts]
    starts, pos = [], 0
    for text in texts:
        starts.append(pos)
        pos += len(text)
    matches = list(pattern.finditer("".join(texts)))
    for m in reversed(matches):
        s, e = m.span()
        i = max(k for k in range(len(ts)) if starts[k] <= s and (starts[k] < e or s == e))
        j = max(k for k in range(len(ts)) if starts[k] < e) if e > s else i
        new = repl(m)
        if i == j:
            texts[i] = texts[i][: s - starts[i]] + new + texts[i][e - starts[i] :]
        else:
            texts[i] = texts[i][: s - starts[i]] + new
            for k in range(i + 1, j):
                texts[k] = ""
            texts[j] = texts[j][e - starts[j] :]
    if matches:
        for t, text in zip(ts, texts):
            if text != (t.text or ""):
                set_t(t, text)
    return len(matches)


PLACEHOLDER = re.compile(r"\{\{\s*(\w+)\s*\}\}")


def replace_placeholders(p: etree._Element, values: dict[str, str]) -> None:
    def repl(m: re.Match) -> str:
        if m.group(1) not in values:
            raise RuntimeError(f"报告模板中有未知的占位符 {m.group(0)}")
        return values[m.group(1)]

    sub(p, PLACEHOLDER, repl)


def replace_literal(p: etree._Element, old: str, new: str) -> int:
    return sub(p, re.compile(re.escape(old)), lambda m: new)


def text(el: etree._Element) -> str:
    return "".join(t.text or "" for t in el.iter(W_T))


def all_text(el: etree._Element) -> str:
    return "".join(t.text or "" for t in el.iter(W_T, qn("w:instrText")))


def story_parts(doc: Document) -> list:
    """正文、页眉、页脚。"""
    return [doc.part] + [p for p in doc.part.package.iter_parts() if isinstance(p, (HeaderPart, FooterPart))]


def fill_placeholders(doc: Document, values: dict[str, str]) -> None:
    """正文、页眉、页脚中的全部占位符。"""
    for part in story_parts(doc):
        for p in list(part.element.iter(W_P)):
            replace_placeholders(p, values)


def check_no_placeholders(doc: Document) -> None:
    """输出中不得残留 "{{"（模板与代码不一致时及早发现）。"""
    for part in story_parts(doc):
        leftover = re.search(r"\{\{\s*\w*\s*\}?\}?", all_text(part.element))
        if leftover:
            raise RuntimeError(f"报告中残留占位符 {leftover.group(0)}（{part.partname}）")


def set_paragraph_text(p: etree._Element, s: str) -> None:
    """整段换成新文字，沿用第一个有文字的 run 的格式。"""
    runs = p.findall(W_R)
    keep = next((r for r in runs if text(r)), runs[0] if runs else None)
    for r in runs:
        if r is not keep:
            p.remove(r)
    if keep is None:
        keep = etree.SubElement(p, W_R)
    for child in list(keep):
        if child.tag != qn("w:rPr"):
            keep.remove(child)
    set_t(etree.SubElement(keep, qn("w:t")), s)


def set_run_font(run: etree._Element, name: str) -> None:
    """run 的中西文字体都设为 name（去掉主题字体，否则主题字体优先）。"""
    rpr = run.find(qn("w:rPr"))
    if rpr is None:
        rpr = etree.Element(qn("w:rPr"))
        run.insert(0, rpr)
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = etree.Element(qn("w:rFonts"))
        rpr.insert(1 if rpr.find(qn("w:rStyle")) is not None else 0, fonts)
    fonts.attrib.clear()
    for attr in ("ascii", "hAnsi", "eastAsia", "cs"):
        fonts.set(qn(f"w:{attr}"), name)


def find_paragraph(body: etree._Element, predicate: Callable[[str], bool], what: str) -> etree._Element:
    for p in body.iter(W_P):
        if predicate(text(p)):
            return p
    raise RuntimeError(f"报告模板与预期不符：找不到{what}")


Replacement = tuple[Callable[[str], bool], str, str, str]  # (找段落, 原文, 新文字, 说明)


def apply_replacements(body: etree._Element, replacements: Iterable[Replacement]) -> None:
    """逐条做固定修正：找到段落并替换其中的文字；模板与预期不符时报错（不悄悄跳过）。"""
    for predicate, old, new, what in replacements:
        p = find_paragraph(body, predicate, what)
        if not replace_literal(p, old, new):
            raise RuntimeError(f"报告模板与预期不符：{what}中没有“{old}”")


def is_blank(p: etree._Element) -> bool:
    """没有文字、图片、分页符、分节符的空段落。"""
    if text(p).strip():
        return False
    return next(p.iter(qn("w:drawing"), qn("w:pict"), qn("w:br"), qn("w:sectPr")), None) is None


def page_break_before(body: etree._Element, p: etree._Element) -> None:
    """段落改为段前分页，并去掉前面原来用来“挤到下一页”的空段落（内容变长时空段落会让页面错位）。"""
    prev = p.getprevious()
    while prev is not None and prev.tag == W_P and is_blank(prev):
        body.remove(prev)
        prev = p.getprevious()
    Paragraph(p, None).paragraph_format.page_break_before = True


# ---------------------------------------------------------------- 声明（用户 2026-12-01 确定的写法）


STATEMENT_1_OLD = "“检验检测专用章”、“ 检测机构资料专用章”及“骑缝章”无效；"
STATEMENT_1_NEW = "“检测机构资质专用章”、“检测专用章”及“骑缝章”无效；"
STATEMENT_6_OLD = "本公司不负责抽样，检验检测结果仅适用于委托单位提供的样品。"


def fix_statement(body: etree._Element, statement_6: str | None) -> None:
    """声明：第 1 条改为“检测机构资质专用章”“检测专用章”“骑缝章”，第 4 条括号用全角，
    第 6 条换成 statement_6（None 时保留模板原文）；“声明”段前分页、上方不空行。"""
    replacements: list[Replacement] = [
        (lambda t: t.startswith("1.本检验检测报告无我公司"), STATEMENT_1_OLD, STATEMENT_1_NEW, "声明第 1 条"),
        (lambda t: t.startswith("4.未经本公司书面批准"), "(完整复制除外)", "（完整复制除外）", "声明第 4 条"),
    ]
    if statement_6 is not None:
        replacements.append((lambda t: t.startswith("6.本公司不负责抽样"), STATEMENT_6_OLD, statement_6, "声明第 6 条"))
    apply_replacements(body, replacements)
    item1 = find_paragraph(body, lambda t: t.startswith("1.本检验检测报告无我公司"), "声明第 1 条")
    sub(item1, re.compile(r"[\s\xa0]+$"), lambda m: "")
    # 原来靠封面末尾的空段落把“声明”挤到下一页，封面高度一变就会错位：改为段前分页，上方不空行
    page_break_before(body, find_paragraph(body, lambda t: t.strip() == "声明", "“声明”标题"))


# ---------------------------------------------------------------- 封面栏目


@dataclass(frozen=True)
class CoverLayout:
    """封面“工程名称”“委托单位”“检测类别”等栏目的位置（缇，距版心左边）。

    标签从 label_start 开始，值紧接标签（5 个汉字）之后，下划线用带下划线的制表符画到同一个右端 line_end，
    各栏（含换行）的下划线起止都对齐（用户 2026-12-01 要求）。
    """

    label_start: int = 1400
    char_twips: int = 280  # 四号字（14 磅）一个汉字宽
    # 下划线右端：值从 2800 开始，20 个汉字到 8400；再留半个字（140 缇），20 个字的名称放在一行时，
    # 文字不会正好压在制表位上（Word 会把制表符挤到下一行）。用户 2026-12-07：20 字的工程名称不应换行
    line_end: int = 8540
    label_chars: int = 5  # “工程名称：”
    margin_em: float = 0.3  # 余量：字母、数字按半个汉字估算，实际可能略宽

    @property
    def value_start(self) -> int:
        return self.label_start + self.label_chars * self.char_twips

    @property
    def value_center(self) -> int:
        """下划线（值起点到右端）的正中，一行放得下的值以此居中。"""
        return (self.value_start + self.line_end) // 2

    @property
    def line_em(self) -> float:
        """每行可容纳的汉字数（留一点余量）：默认 20.2，即一行最多 20 个汉字。"""
        return (self.line_end - self.value_start) / self.char_twips - self.margin_em


def em_width(s: str) -> float:
    """按汉字宽度计的文字宽度：全角字符 1，半角字符 0.5。"""
    return sum(1 if unicodedata.east_asian_width(c) in "WF" else 0.5 for c in s)


_ASCII_WORD = re.compile(r"[0-9A-Za-z#\-.]")
_NO_LINE_START = set("、，。；：！？）》」』〕】”’,.;:!?)")


def split_cover_name(name: str, capacity: float) -> list[str]:
    """把封面栏目的值按行宽分行；一行放得下就只有一行（空值也是一行）。"""
    lines, line = [], ""
    for c in name.strip():
        if line and em_width(line + c) > capacity:
            keep = len(line)
            # 行首不能是"、，。）"等标点：把上一行最后一个字一起移到下一行
            if c in _NO_LINE_START and keep > 1:
                keep -= 1
            # 不在字母、数字、"#"连写的中间断行（如"3#楼"），整段移到下一行
            first_moved = line[keep] if keep < len(line) else c
            if _ASCII_WORD.fullmatch(first_moved):
                while keep and _ASCII_WORD.fullmatch(line[keep - 1]):
                    keep -= 1
            if keep == 0:
                keep = len(line)
            lines.append(line[:keep])
            line = line[keep:]
        line += c
    lines.append(line)
    return lines


def make_run(rpr: etree._Element | None, s: str, underline: bool, tab: bool = False) -> etree._Element:
    """新建 run：沿用 rpr 的格式，指定有无下划线；tab=True 时文字后接一个制表符。"""
    run = etree.Element(W_R)
    rpr = copy.deepcopy(rpr) if rpr is not None else etree.Element(qn("w:rPr"))
    for u in rpr.findall(qn("w:u")):
        rpr.remove(u)
    etree.SubElement(rpr, qn("w:u")).set(qn("w:val"), "single" if underline else "none")
    run.append(rpr)
    if s:
        set_t(etree.SubElement(run, W_T), s)
    if tab:
        etree.SubElement(run, qn("w:tab"))
    return run


def _cover_layout(p: etree._Element, start: int, line_end: int, center: int | None = None) -> None:
    """段落左缩进 start 缇、无首行缩进，只保留下划线右端的制表位；center 给出时再加一个居中制表位。"""
    fmt = Paragraph(p, None).paragraph_format
    fmt.first_line_indent = Twips(0)
    fmt.left_indent = Twips(start)
    ppr = p.find(qn("w:pPr"))
    ind = ppr.find(qn("w:ind"))
    # 按字符计的缩进（如模板里的 firstLineChars="500"）在 Word、WPS 中优先于按缇计的值，必须一并去掉，
    # 否则整栏右移、第一行放不下时下划线被挤到下一行（LibreOffice 忽略这些属性，预览里看不出来）
    for attr in ("start", "firstLine", "hanging", "startChars", "leftChars", "firstLineChars", "hangingChars"):
        ind.attrib.pop(qn(f"w:{attr}"), None)
    ind.set(qn("w:left"), str(start))
    ind.set(qn("w:firstLine"), "0")
    tabs = ppr.find(qn("w:tabs"))
    if tabs is not None:
        ppr.remove(tabs)
    if center is not None:
        fmt.tab_stops.add_tab_stop(Twips(center), WD_TAB_ALIGNMENT.CENTER)
    fmt.tab_stops.add_tab_stop(Twips(line_end))


def fill_cover_field(p: etree._Element, label: str, value: str, layout: CoverLayout) -> list[etree._Element]:
    """填一栏：标签（无下划线）+ 值（带下划线）+ 带下划线的制表符到右端。返回这一栏的各行段落。

    一行放得下时，值在下划线上居中（下划线起点到右端的正中设居中制表位，前后都用带下划线的制表符）；
    放不下时换行，值从下划线起点左对齐，续行与值的起点对齐，下划线同样画到右端（用户 2026-12-23 要求）。"""
    runs = list(p.iter(W_R))
    label_rpr = runs[0].find(qn("w:rPr"))

    def underlined(r: etree._Element) -> bool:
        rpr = r.find(qn("w:rPr"))
        u = rpr.find(qn("w:u")) if rpr is not None else None
        return u is not None and u.get(qn("w:val")) == "single"

    value_rpr = next((r.find(qn("w:rPr")) for r in runs if underlined(r)), label_rpr)
    for r in runs:
        r.getparent().remove(r)
    lines = split_cover_name(value, layout.line_em)
    if len(lines) == 1:
        _cover_layout(p, layout.label_start, layout.line_end, center=layout.value_center)
        p.append(make_run(label_rpr, label, underline=False))
        p.append(make_run(value_rpr, "", underline=True, tab=True))
        p.append(make_run(value_rpr, lines[0], underline=True, tab=True))
        return [p]
    _cover_layout(p, layout.label_start, layout.line_end)
    p.append(make_run(label_rpr, label, underline=False))
    p.append(make_run(value_rpr, lines[0], underline=True, tab=True))
    paragraphs = [p]
    for line in lines[1:]:
        extra = copy.deepcopy(p)
        for r in list(extra.iter(W_R)):
            r.getparent().remove(r)
        _cover_layout(extra, layout.value_start, layout.line_end)
        extra.append(make_run(value_rpr, line, underline=True, tab=True))
        paragraphs[-1].addnext(extra)
        paragraphs.append(extra)
    return paragraphs


def keep_cover_height(body: etree._Element, last_field: etree._Element, delta: int) -> None:
    """封面总高度不变：delta > 0 时去掉最后一栏与 Logo 之间的 delta 个空段落，delta < 0 时补上。"""

    def has_drawing(el: etree._Element) -> bool:
        return next(el.iter(qn("w:drawing")), None) is not None

    end = last_field
    while end.getnext() is not None and end.getnext().tag == W_P and text(end.getnext()).strip() \
            and not has_drawing(end.getnext()):
        end = end.getnext()
    blanks = []
    nxt = end.getnext()
    while nxt is not None and nxt.tag == W_P and not has_drawing(nxt):
        if is_blank(nxt) and not text(nxt):
            blanks.append(nxt)
        nxt = nxt.getnext()
    if delta > 0:
        for b in blanks[: min(delta, len(blanks))]:
            body.remove(b)
    elif delta < 0 and blanks:
        for _ in range(-delta):
            blanks[-1].addnext(copy.deepcopy(blanks[-1]))


# ---------------------------------------------------------------- 签字区


SIGN_LABELS = ("批　　准", "审　　核", "主　　检")


def sign_slots(text_width: int) -> tuple[tuple[int, int], ...]:
    """三条签名横线的位置（缇，距版心左边）：按现行报告量取，约占版心宽 13%～33%、42%～63%、73%～94%。"""
    reference = ((1224, 3132), (4048, 6072), (7036, 9060))  # 版心宽 9638 缇时的位置
    return tuple((round(a * text_width / 9638), round(b * text_width / 9638)) for a, b in reference)


def fill_signature(body: etree._Element, slots: tuple[tuple[int, int], ...], labels: tuple[str, ...] = SIGN_LABELS) -> None:
    """签字区（用户 2026-12-01 要求，与现行报告一致）："签字："后三条签名横线，"批准""审核""主检"居中在各自横线下方。"""
    sign = find_paragraph(body, lambda t: t.startswith("签字："), "签字行")
    label_p = find_paragraph(body, lambda t: t.replace(" ", "").startswith("批准审核主检"), "批准审核主检")
    rpr = next(sign.iter(W_R)).find(qn("w:rPr"))
    for p in (sign, label_p):
        for r in list(p.iter(W_R)):
            r.getparent().remove(r)
        fmt = Paragraph(p, None).paragraph_format
        for stop in list(fmt.tab_stops):
            fmt.tab_stops._pPr.tabs.remove(stop._tab)
    # 签字行：签字：→（不带下划线的制表符）→ 带下划线的制表符画出一条横线，共三条
    for start, end in slots:
        Paragraph(sign, None).paragraph_format.tab_stops.add_tab_stop(Twips(start))
        Paragraph(sign, None).paragraph_format.tab_stops.add_tab_stop(Twips(end))
    sign.append(make_run(rpr, "签字：", underline=False))
    for _ in slots:
        sign.append(make_run(rpr, "", underline=False, tab=True))
        sign.append(make_run(rpr, "", underline=True, tab=True))
    # 标签行：居中制表位在每条横线的中点
    fmt = Paragraph(label_p, None).paragraph_format
    fmt.first_line_indent = Twips(0)
    for (start, end), label in zip(slots, labels):
        fmt.tab_stops.add_tab_stop(Twips((start + end) // 2), WD_TAB_ALIGNMENT.CENTER)
        label_p.append(make_run(rpr, "", underline=False, tab=True))
        label_p.append(make_run(rpr, label, underline=False))


# ---------------------------------------------------------------- 表格


def table_starting_with(body: etree._Element, prefix: str) -> etree._Element:
    for tbl in body.iter(W_TBL):
        first_cell = tbl.find(W_TR).find(W_TC)
        if text(first_cell).strip().startswith(prefix):
            return tbl
    raise RuntimeError(f"报告模板与预期不符：找不到以“{prefix}”开头的表格")


def cells(tr: etree._Element) -> list[etree._Element]:
    return tr.findall(W_TC)


def set_cell_text(tc: etree._Element, s: str) -> None:
    """单元格只保留第一段、第一个 run（沿用其格式），写入文字。"""
    ps = tc.findall(W_P)
    for extra in ps[1:]:
        tc.remove(extra)
    p = ps[0]
    runs = [r for r in p.findall(W_R)]
    if not runs:
        run = etree.SubElement(p, W_R)
        mark = p.find(qn("w:pPr") + "/" + qn("w:rPr"))
        if mark is not None:
            run.append(copy.deepcopy(mark))
        runs = [run]
    for extra in runs[1:]:
        p.remove(extra)
    run = runs[0]
    for child in list(run):
        if child.tag != qn("w:rPr"):
            run.remove(child)
    if s:
        set_t(etree.SubElement(run, W_T), s)


def set_row_props(tr: etree._Element, *, header: bool = False) -> None:
    """行不跨页断开；header=True 时为跨页重复的表头行。"""
    tr_pr = tr.find(qn("w:trPr"))
    if tr_pr is None:
        tr_pr = etree.Element(qn("w:trPr"))
        tr.insert(1 if tr.find(qn("w:tblPrEx")) is not None else 0, tr_pr)
    if tr_pr.find(qn("w:cantSplit")) is None:
        tr_pr.insert(0, etree.Element(qn("w:cantSplit")))  # 顺序：cantSplit 在 trHeight 之前
    if header and tr_pr.find(qn("w:tblHeader")) is None:
        height = tr_pr.find(qn("w:trHeight"))
        if height is not None:
            height.addnext(etree.Element(qn("w:tblHeader")))
        else:
            tr_pr.append(etree.Element(qn("w:tblHeader")))


# ---------------------------------------------------------------- 封面单独一节；页眉：横线、总页数


def cover_own_section(doc: Document, first_body_p: etree._Element) -> None:
    """封面不计页数（用户 2026-12-01 确定，所有报告）：在 first_body_p（“声明”）前分节。

    模板只有一节、封面用“首页不同”的页眉页脚时：封面一节沿用原来的首页页眉页脚；
    正文一节去掉“首页不同”，页码从 1 开始（声明页为第 1 页），“共 N 页”用 SECTIONPAGES（本节页数）。
    """
    if len(doc.sections) != 1:
        raise RuntimeError("报告模板与预期不符：封面分节前应只有一节")
    body_sect = doc.sections[0]._sectPr
    cover_sect = copy.deepcopy(body_sect)
    for kind in ("header", "footer"):
        refs = {r.get(qn("w:type")): r for r in cover_sect.findall(qn(f"w:{kind}Reference"))}
        if "first" in refs and "default" in refs:  # 封面一节的默认页眉页脚也用原来的首页页眉页脚
            refs["default"].set(qn("r:id"), refs["first"].get(qn("r:id")))
        for r in body_sect.findall(qn(f"w:{kind}Reference")):
            if r.get(qn("w:type")) == "first":
                body_sect.remove(r)
    title_pg = body_sect.find(qn("w:titlePg"))
    if title_pg is not None:
        body_sect.remove(title_pg)
    pg_num = body_sect.find(qn("w:pgNumType"))
    if pg_num is None:
        pg_num = etree.SubElement(body_sect, qn("w:pgNumType"))
    pg_num.set(qn("w:start"), "1")

    last = first_body_p.getprevious()
    if last is None or last.tag != W_P or last.find(f"{qn('w:pPr')}/{qn('w:sectPr')}") is not None:
        last = parse_xml(f'<w:p {_W_NS}/>')
        first_body_p.addprevious(last)
    ppr = Paragraph(last, None)._p.get_or_add_pPr()
    change = ppr.find(qn("w:pPrChange"))
    if change is not None:
        change.addprevious(cover_sect)
    else:
        ppr.append(cover_sect)
    Paragraph(first_body_p, None).paragraph_format.page_break_before = None  # 分节已换页


_W_NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def remove_header_line(paragraphs: Iterable[Paragraph]) -> None:
    """去掉页眉段落下方的横线（“页眉”样式自带下边框）。封面用（用户 2026-12-01 要求）。"""
    for p in paragraphs:
        ppr = p._p.get_or_add_pPr()
        for old in ppr.findall(qn("w:pBdr")):
            ppr.remove(old)
        bdr = parse_xml('<w:pBdr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:bottom w:val="nil"/></w:pBdr>')
        # pBdr 须排在 pStyle、keepNext 等之后、shd/tabs/spacing 之前；放在 pStyle 后面即可
        style = ppr.find(qn("w:pStyle"))
        if style is not None:
            style.addnext(bdr)
        else:
            ppr.insert(0, bdr)


def use_page_count_field(
    header: etree._Element, cached: str, field_name: str = "NUMPAGES", display: str | None = None
) -> None:
    """页眉“共 N 页”的 N 是写死的文字，改为页数域（内容变长时总页数随之变化）。

    field_name 一般为 NUMPAGES（全文总页数）；封面单独一节、页码从正文重新编起时用 SECTIONPAGES（本节页数）。
    cached 为模板中写死的页数，用于核对模板；display 为域的缓存值（不重新计算域的软件显示它），默认同 cached。
    """
    seen_total = False
    for run in header.iter(W_R):
        s = text(run)
        if s.strip() == "共":
            seen_total = True
        elif seen_total and s.strip():
            if s.strip() != cached:
                raise RuntimeError("报告模板与预期不符：页眉“共”后面不是页数")
            rpr = run.find(qn("w:rPr"))

            def field_run(child: etree._Element) -> etree._Element:
                r = etree.Element(W_R)
                if rpr is not None:
                    r.append(copy.deepcopy(rpr))
                r.append(child)
                return r

            def fld_char(kind: str) -> etree._Element:
                el = etree.Element(qn("w:fldChar"))
                el.set(qn("w:fldCharType"), kind)
                return el

            instr = etree.Element(qn("w:instrText"))
            instr.text = f" {field_name} "
            instr.set(qn("xml:space"), "preserve")
            cached_t = etree.Element(W_T)
            cached_t.text = cached if display is None else display
            new_runs = [field_run(fld_char("begin")), field_run(instr), field_run(fld_char("separate")),
                        field_run(cached_t), field_run(fld_char("end"))]
            for r in reversed(new_runs):
                run.addnext(r)
            run.getparent().remove(run)
            return
    raise RuntimeError(f"报告模板与预期不符：页眉中找不到“共 {cached} 页”")


# ---------------------------------------------------------------- Logo


def replace_logo(part, path: Path) -> None:
    """把模板的灰色占位图换成 Logo 图片，保持图片原比例，缩放到能放进模板图片框（宽、高都不超过原框）。

    图片比框扁或窄时，缩小后少出的高度平均加到段前、段后，原框占的高度不变，下面的内容不挪位；
    水平方向沿用段落原来的对齐（封面居中、页眉靠左）。part 中应只有这一张图片。
    """
    blips = list(part.element.iter(qn("a:blip")))
    if len(blips) != 1:
        raise RuntimeError(f"报告模板与预期不符：{part.partname} 中应只有一张 Logo 占位图")
    replace_image(part, blips[0], path)


def replace_image(part, blip: etree._Element, path: Path) -> None:
    """把 blip 引用的图片换成 path 的图片（规则同 replace_logo）。"""
    old = blip.get(qn("r:embed"))
    try:
        rid, image = part.get_or_add_image(str(path))
    except (UnrecognizedImageError, ValueError, IndexError, OSError):  # 文件损坏时 python-docx 抛出的异常种类不一
        raise ValidationError([f"Logo 图片格式无法识别：{path}"]) from None
    blip.set(qn("r:embed"), rid)
    part.drop_rel(old)

    # 模板占位图带有原 Logo 的微量裁剪，换成新图片后不再裁剪
    src_rect = blip.getparent().find(qn("a:srcRect"))
    if src_rect is not None:
        src_rect.getparent().remove(src_rect)

    inline = next(blip.iterancestors(qn("wp:inline")))
    extent = inline.find(qn("wp:extent"))
    box_w, box_h = int(extent.get("cx")), int(extent.get("cy"))
    scale = min(box_w / image.px_width, box_h / image.px_height)
    cx, cy = round(image.px_width * scale), round(image.px_height * scale)
    for el in (extent, next(inline.iter(qn("a:ext")))):
        el.set("cx", str(cx))
        el.set("cy", str(cy))
    if cy < box_h:
        pf = Paragraph(next(inline.iterancestors(W_P)), None).paragraph_format
        half = Emu((box_h - cy) // 2)
        pf.space_before = Emu((pf.space_before or 0) + half)
        pf.space_after = Emu((pf.space_after or 0) + half)


# ---------------------------------------------------------------- 水印、文档属性


WATERMARK_TEXT = "模拟数据·仅供培训"

_VML_NS = (
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:v="urn:schemas-microsoft-com:vml" '
    'xmlns:o="urn:schemas-microsoft-com:office:office" '
    'xmlns:w10="urn:schemas-microsoft-com:office:word"'
)
# Word"自定义水印"的写法：页眉中一个相对版心居中、旋转 315° 的艺术字（VML textpath），每页都显示、打印
_WATERMARK_SHAPETYPE = """<v:shapetype id="_x0000_t136" coordsize="21600,21600" o:spt="136" adj="10800"
 path="m@7,l@8,m@5,21600l@6,21600e">
<v:formulas><v:f eqn="sum #0 0 10800"/><v:f eqn="prod #0 2 1"/><v:f eqn="sum 21600 0 @1"/><v:f eqn="sum 0 0 @2"/>
<v:f eqn="sum 21600 0 @3"/><v:f eqn="if @0 @3 0"/><v:f eqn="if @0 21600 @1"/><v:f eqn="if @0 0 @2"/>
<v:f eqn="if @0 @4 21600"/><v:f eqn="mid @5 @6"/><v:f eqn="mid @8 @5"/><v:f eqn="mid @7 @8"/><v:f eqn="mid @6 @7"/>
<v:f eqn="sum @6 0 @5"/></v:formulas>
<v:path textpathok="t" o:connecttype="custom" o:connectlocs="@9,0;@10,10800;@11,21600;@12,10800"
 o:connectangles="270,180,90,0"/>
<v:textpath on="t" fitshape="t"/><v:handles><v:h position="#0,bottomRight" xrange="6629,14971"/></v:handles>
<o:lock v:ext="edit" text="t" shapetype="t"/></v:shapetype>"""


def add_watermark(header: etree._Element, shape_id: int, watermark: str = WATERMARK_TEXT) -> None:
    """在页眉第一段加水印。每个页眉部件各自带一份 shapetype 定义（与 Word 的写法相同）。"""
    run = parse_xml(
        f"""<w:r {_VML_NS}><w:rPr><w:noProof/></w:rPr><w:pict>{_WATERMARK_SHAPETYPE}
<v:shape id="PowerPlusWaterMarkObject{shape_id}" o:spid="_x0000_s{2048 + shape_id}" type="#_x0000_t136"
 style="position:absolute;margin-left:0;margin-top:0;width:460pt;height:56pt;rotation:315;z-index:-251654144;
mso-position-horizontal:center;mso-position-horizontal-relative:margin;
mso-position-vertical:center;mso-position-vertical-relative:margin"
 o:allowincell="f" fillcolor="#ff0000" stroked="f">
<v:fill opacity=".3"/>
<v:textpath style="font-family:&quot;宋体&quot;;font-size:1pt" string="{watermark}"/>
<w10:wrap anchorx="margin" anchory="margin"/></v:shape></w:pict></w:r>"""
    )
    header.find(W_P).append(run)


def clean_metadata(doc: Document, title: str, subject: str = "") -> None:
    """文档属性：标题为报告编号；去掉模板里 WPS 留下的自定义属性和文档变量（设备、用户标识）。"""
    props = doc.core_properties
    props.title = title
    props.subject = subject
    props.author = "reportgen"
    props.last_modified_by = ""
    props.comments = ""
    package_rels = doc.part.package.rels
    for rid, rel in list(package_rels.items()):
        if rel.reltype.endswith("/custom-properties"):
            package_rels.pop(rid)
    doc_vars = doc.settings.element.find(qn("w:docVars"))
    if doc_vars is not None:
        doc.settings.element.remove(doc_vars)
