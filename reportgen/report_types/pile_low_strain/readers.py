"""读取仪器软件导出的两个文件：结果汇总表、波形图（pile-low-strain.md §1）。

上传的文件只当数据读取：
- 只接受 .docx（Office Open XML）；带宏的 .docm、旧版 .doc 直接拒绝；不执行任何宏、不打开外部链接；
- 限制文件大小、zip 内文件数和解压后的总大小（防止“压缩炸弹”）；
- XML 由 python-docx 解析（不解析外部实体）。

数值保留文件里的写法（桩长“37.0”不会变成“37”），用 Decimal 读取，不经过 float。
"""

from __future__ import annotations

import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

import docx
from docx.document import Document
from docx.oxml.ns import qn
from docx.table import Table
from lxml import etree

from reportgen.common.errors import ValidationError

from .standards import Category, parse_category

MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 单个上传文件的大小上限
_MAX_UNZIPPED_BYTES = 500 * 1024 * 1024  # 解压后的总大小上限
_MAX_ZIP_ENTRIES = 5000

_DOCX_MAIN = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
_DOCM_MAIN = "application/vnd.ms-word.document.macroEnabled.main+xml"


class FileFormatError(ValidationError):
    """上传的文件不是预期的格式或内容有误，`errors` 为逐条中文提示。"""


# ---------------------------------------------------------------- 安全打开 .docx


def open_docx(content: bytes, what: str) -> Document:
    """检查并打开上传的 .docx（what 为“结果汇总表”或“波形图”，用于提示）。格式不对时抛出 FileFormatError。"""
    if not content:
        raise FileFormatError([f"{what}文件是空的"])
    if len(content) > MAX_UPLOAD_BYTES:
        raise FileFormatError([f"{what}文件超过 {MAX_UPLOAD_BYTES // 1024 // 1024} MB，不像是仪器软件导出的文件"])
    if content.startswith(b"\xd0\xcf\x11\xe0"):  # OLE 复合文档：旧版 .doc
        raise FileFormatError([f"{what}是旧版 .doc 文件，请在 Word 中“另存为” .docx 后再上传"])
    try:
        zf = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile:
        raise FileFormatError([f"{what}不是 .docx 文件（请上传仪器软件导出的 Word 文件）"]) from None
    with zf:
        infos = zf.infolist()
        if len(infos) > _MAX_ZIP_ENTRIES or sum(i.file_size for i in infos) > _MAX_UNZIPPED_BYTES:
            raise FileFormatError([f"{what}文件内容过大，不像是仪器软件导出的文件"])
        names = {i.filename for i in infos}
        if "[Content_Types].xml" not in names:
            raise FileFormatError([f"{what}不是 .docx 文件（请上传仪器软件导出的 Word 文件）"])
        types = zf.read("[Content_Types].xml").decode("utf-8", "replace")
        if _DOCM_MAIN in types or any(n.lower().endswith("vbaproject.bin") for n in names):
            raise FileFormatError([f"{what}是带宏的文件（.docm），不支持。请上传仪器软件导出的 .docx"])
        if _DOCX_MAIN not in types:
            raise FileFormatError([f"{what}不是 Word 文档（.docx）"])
    try:
        return docx.Document(io.BytesIO(content))
    except Exception:  # python-docx 对损坏文件抛出的异常种类很多
        raise FileFormatError([f"{what}文件已损坏，无法读取"]) from None


def _cell_text(el: etree._Element) -> str:
    """单元格（或段落）的文字：段落之间不加分隔，去掉首尾空白。"""
    return "".join(t.text or "" for t in el.iter(qn("w:t"))).strip()


def _norm(s: str) -> str:
    """全角转半角、去掉空白（含不间断空格）。"""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s or ""))


# ---------------------------------------------------------------- 结果汇总表


@dataclass(frozen=True)
class PileRecord:
    """汇总表的一行（一根桩）。文字保留文件里的写法，数值为 Decimal（保留小数位）。"""

    seq: str  # 序号（文件中的写法；没有序号列时为行号）
    pile_no: str  # 桩号
    test_date: date
    test_date_text: str  # 测试日期（文件中的写法，结果表照抄）
    length: Decimal  # 桩长 (m)
    diameter: Decimal  # 桩径 (mm)
    strength: str  # 强度等级，如 C30
    wave_speed: Decimal  # 波速 (m/s)
    integrity: str  # 桩身完整性（文件中的写法）
    category: Category


@dataclass
class Summary:
    piles: list[PileRecord]
    project_name: str = ""  # 文件中“工程名称:”后面的文字（新建项目时可用来预填）
    warnings: list[str] = field(default_factory=list)  # 不影响输出、请用户核对的问题

    @property
    def dates(self) -> list[date]:
        """各桩测试日期，去重、排序（pile-low-strain.md §3.4）。"""
        return sorted({p.test_date for p in self.piles})


# 表头文字 → 字段。表头先全角转半角、去掉空白和括号里的单位，再按下表查找（按表头找列，不按位置）。
COLUMNS: tuple[tuple[str, str, tuple[str, ...], bool], ...] = (
    # (字段, 报告中的列名, 可接受的表头写法, 是否必需)
    ("seq", "序号", ("序号",), False),
    ("pile_no", "桩号", ("桩号", "桩编号"), True),
    ("test_date", "测试日期", ("测试日期", "检测日期", "日期"), True),
    ("length", "桩长", ("桩长",), True),
    ("diameter", "桩径", ("桩径",), True),
    ("strength", "强度", ("强度", "强度等级", "混凝土强度", "混凝土强度等级", "设计强度", "设计强度等级"), True),
    ("wave_speed", "波速", ("波速", "桩身波速"), True),
    ("integrity", "桩身完整性", ("桩身完整性", "完整性", "完整性评价"), True),
    ("category", "类别", ("类别", "完整性类别", "桩身完整性类别", "桩类别"), True),
)
_HEADER_LOOKUP = {alias: key for key, _, aliases, _ in COLUMNS for alias in aliases}


def _header_key(text: str) -> str | None:
    s = re.sub(r"\(.*?\)", "", _norm(text))  # 去掉“(m)”“(mm)”“(m/s)”
    return _HEADER_LOOKUP.get(s)


_NUMBER = re.compile(r"^\d+(\.\d+)?$")
_DATE = re.compile(r"^(\d{4})\s*[-./年]\s*(\d{1,2})\s*[-./月]\s*(\d{1,2})\s*日?$")


def parse_number(text: str) -> Decimal:
    s = _norm(text)
    if not _NUMBER.match(s):
        raise ValueError
    try:
        return Decimal(s)
    except InvalidOperation:
        raise ValueError from None


def parse_date(text: str) -> date:
    m = _DATE.match(unicodedata.normalize("NFKC", text).strip())
    if not m:
        raise ValueError
    return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))


def _find_summary_table(doc: Document) -> tuple[Table, dict[str, int]]:
    """表头匹配最多的表格及其列位置 {字段: 列号}。"""
    best: tuple[Table, dict[str, int]] | None = None
    for table in doc.tables:
        if not table.rows:
            continue
        columns: dict[str, int] = {}
        duplicated = []
        for i, cell in enumerate(table.rows[0].cells):
            key = _header_key(cell.text)
            if key is None:
                continue
            if key in columns and columns[key] != i:
                duplicated.append(cell.text.strip())
            columns.setdefault(key, i)
        if duplicated:
            raise FileFormatError([f"结果汇总表的表头有重复的列：{'、'.join(duplicated)}"])
        if best is None or len(columns) > len(best[1]):
            best = (table, columns)
    if best is None or "pile_no" not in best[1]:
        need = "、".join(label for _, label, _, required in COLUMNS if required)
        raise FileFormatError([f"结果汇总表中没有找到桩数据表（表头应包含：{need}）"])
    table, columns = best
    missing = [label for key, label, _, required in COLUMNS if required and key not in columns]
    if missing:
        raise FileFormatError([f"结果汇总表缺少“{'”“'.join(missing)}”列"])
    return table, columns


def read_summary(content: bytes) -> Summary:
    """读取结果汇总表。格式或数据有误时抛出 FileFormatError（逐条提示哪一行、哪一列）。"""
    doc = open_docx(content, "结果汇总表")
    table, columns = _find_summary_table(doc)
    errors: list[str] = []
    warnings: list[str] = []
    piles: list[PileRecord] = []
    for row_no, row in enumerate(table.rows[1:], start=1):
        cells = row.cells
        values = {key: (cells[i].text.strip() if i < len(cells) else "") for key, i in columns.items()}
        if not any(values.values()):
            continue  # 空行
        pile_no = values["pile_no"]
        where = f"第 {row_no} 行" + (f"（桩号 {pile_no}）" if pile_no else "")
        row_errors: list[str] = []
        if not pile_no:
            row_errors.append(f"{where}没有桩号")
        parsed: dict = {}
        for key, label in (("length", "桩长"), ("diameter", "桩径"), ("wave_speed", "波速")):
            try:
                parsed[key] = parse_number(values[key])
            except ValueError:
                row_errors.append(f"{where}{label}“{values[key]}”不是数字")
        try:
            parsed["test_date"] = parse_date(values["test_date"])
        except ValueError:
            row_errors.append(f"{where}测试日期“{values['test_date']}”无法识别（应为 2026-10-13 这样的写法）")
        try:
            parsed["category"] = parse_category(values["category"])
        except ValueError as e:
            row_errors.append(f"{where}{e}")
        if not values["strength"]:
            row_errors.append(f"{where}没有强度等级")
        if row_errors:
            errors += row_errors
            continue
        category = parsed["category"]
        if _norm(values["integrity"]) != _norm(category.integrity):
            warnings.append(
                f"{where}桩身完整性“{values['integrity']}”与类别“{category.value}”不对应"
                f"（{category.value}类应为“{category.integrity}”），报告按文件原样输出，请核对"
            )
        piles.append(PileRecord(
            seq=values.get("seq", "") or str(len(piles) + 1),
            pile_no=pile_no,
            test_date=parsed["test_date"],
            test_date_text=values["test_date"],
            length=parsed["length"],
            diameter=parsed["diameter"],
            strength=values["strength"],
            wave_speed=parsed["wave_speed"],
            integrity=values["integrity"],
            category=category,
        ))
    seen: dict[str, int] = {}
    for p in piles:
        seen[p.pile_no] = seen.get(p.pile_no, 0) + 1
    duplicates = [no for no, n in seen.items() if n > 1]
    if duplicates:
        errors.append(f"桩号重复：{'、'.join(duplicates)}")
    if not piles and not errors:
        errors.append("结果汇总表中没有桩数据")
    if errors:
        raise FileFormatError(errors)
    if "seq" in columns:
        seqs = [p.seq for p in piles]
        if seqs != [str(i) for i in range(1, len(piles) + 1)]:
            warnings.append(f"序号不连续（{'、'.join(seqs)}），报告按文件中的序号输出，请核对是否漏桩")

    project_name = ""
    for p in doc.paragraphs:
        m = re.match(r"^\s*工程名称\s*[:：]\s*(.*)$", p.text)
        if m:
            project_name = m.group(1).strip()
            break
    return Summary(piles, project_name, warnings)


# ---------------------------------------------------------------- 波形图


@dataclass
class WaveformBlock:
    """波形图文件中的一根桩：一张图片及其所在的格子（格子里还有软件写的桩号、桩长等标注）。"""

    element: etree._Element  # 要复制到报告中的元素：顶层表格的单元格（w:tc），或图片所在的段落（w:p）
    blip_rids: list[str]  # 块内图片的关系编号
    content_type: str  # 图片格式，如 image/x-emf
    pile_no: str | None  # 块内文字“桩号:JZ1”读出的桩号；读不到时为 None


@dataclass
class Waveforms:
    blocks: list[WaveformBlock]
    document: Document  # 生成报告时从这里取图片

    @property
    def pile_numbers(self) -> list[str | None]:
        return [b.pile_no for b in self.blocks]


_PILE_LABEL = re.compile(r"^桩号[:：](.+)$")


def _pile_label(block: etree._Element) -> str | None:
    """块内“桩号:JZ1”段落中的桩号（软件把每项标注写在单独的格子里）。"""
    for p in block.iter(qn("w:p")):
        m = _PILE_LABEL.match(_norm(_cell_text(p)))
        if m:
            return m.group(1)
    return None


def read_waveforms(content: bytes) -> Waveforms:
    """读取波形图：按文件中的顺序找出每张图片及其所在的格子（pile-low-strain.md §1.2）。

    仪器软件每根桩一个格子（每页一个 5×1 表格），格子里是桩号、桩长等标注和一张 EMF 图。
    按顺序与汇总表对应；格子里的“桩号:”文字能读到时一并读出，供核对。
    """
    doc = open_docx(content, "波形图")
    body = doc.element.body
    if next(body.iter("{urn:schemas-microsoft-com:vml}imagedata"), None) is not None:
        raise FileFormatError(["波形图中有旧格式（VML）的图片，无法读取，请用仪器软件重新导出"])
    blocks: list[WaveformBlock] = []
    owner: dict[int, int] = {}  # id(块元素) → blocks 中的位置
    errors: list[str] = []
    for n, blip in enumerate(body.iter(qn("a:blip")), start=1):
        rid = blip.get(qn("r:embed"))
        if not rid:
            errors.append(f"第 {n} 张图片是链接的外部文件，不是嵌入的图片，请用仪器软件重新导出")
            continue
        part = doc.part.related_parts.get(rid)
        if part is None or not part.content_type.startswith("image/"):
            errors.append(f"第 {n} 张图片无法读取")
            continue
        block = _block_of(blip, body)
        if id(block) in owner:
            errors.append(f"第 {n} 张图片与前一张在同一个格子里，无法按顺序与桩一一对应")
            continue
        owner[id(block)] = len(blocks)
        blocks.append(WaveformBlock(block, [rid], part.content_type, _pile_label(block)))
    if errors:
        raise FileFormatError(errors)
    if not blocks:
        raise FileFormatError(["波形图文件中没有图片"])
    return Waveforms(blocks, doc)


def _block_of(blip: etree._Element, body: etree._Element) -> etree._Element:
    """图片所在的顶层表格单元格；不在表格里时为图片所在的顶层段落。"""
    block = None
    for anc in blip.iterancestors():
        if anc.tag == qn("w:tc"):
            tbl = anc.getparent().getparent()
            if tbl.getparent() is body:
                return anc
        if anc.tag == qn("w:p") and anc.getparent() is body:
            block = anc
    if block is None:
        raise FileFormatError(["波形图中有无法识别位置的图片"])
    return block
