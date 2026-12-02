"""读取 RS-JYC 静载荷测试仪软件导出的 .docx（每根桩一个文件，pile-static-load.md §1）。

文件结构：标题“单桩竖向静载试验汇总表”，段落“工程名称：”“试验桩号：…测试日期：…”“桩长：…桩径：…”，
汇总表（两行表头 + 每级一行 + 末行“最大沉降量…最大回弹量…回弹率…”），可选的详测表（忽略），
曲线表（荷载、本级沉降、累计沉降三行 + 三张 EMF：Q-s、s-lgt、s-lgQ）。

- 上传的文件只当数据读取，安全检查与低应变相同（`pile_low_strain.readers.open_docx`）；
- 按表头文字找表和列，不按位置；有“读数”“表 1”的是详测表，跳过；
- 数值用 Decimal 读取，保留原写法（“0.00”“-0.10”不变），不经过 float；
- 自动核对（§1.3）的结果作为提示（warnings）返回，以文件为准，不改数。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from docx.document import Document
from docx.oxml.ns import qn
from lxml import etree

from reportgen.common.rounding import round_to
from reportgen.report_types.pile_low_strain.readers import (  # noqa: F401  MAX_UPLOAD_BYTES 供界面使用
    MAX_UPLOAD_BYTES,
    FileFormatError,
    open_docx,
    parse_date,
)

from .standards import FIRST_STEP_FACTOR, REBOUND_RATE_DECIMALS, UNLOAD_STEP_FACTOR

W_P, W_T, W_TAB, W_TBL, W_TR, W_TC = (qn(f"w:{t}") for t in ("p", "t", "tab", "tbl", "tr", "tc"))
CURVE_COUNT = 3  # 曲线表中的三张图：Q-s、s-lgt、s-lgQ
CURVE_NAMES = ("Q-s", "s-lgt", "s-lgQ")


@dataclass(frozen=True)
class LoadRow:
    """汇总表的一行（一级荷载）。数值为 Decimal，保留文件里的写法。"""

    seq: str
    load: Decimal  # 荷载 (kN)
    time_step: Decimal  # 历时本级 (min)
    time_total: Decimal  # 历时累计 (min)
    settle_step: Decimal  # 沉降本级 (mm)
    settle_total: Decimal  # 沉降累计 (mm)


@dataclass
class PileTest:
    """一根桩的仪器文件。"""

    pile_no: str
    test_date: date
    test_date_text: str
    length: Decimal  # 桩长 (m)，文件中没有单位
    diameter: Decimal  # 桩径 (mm)
    rows: list[LoadRow]  # 汇总表各级（加载段 + 卸载段）
    loading_count: int  # 加载段的行数（从荷载 0 的第 0 级到最大荷载）
    summary_max_settlement: Decimal | None  # 汇总表末行写的最大沉降量
    summary_max_rebound: Decimal | None  # 最大回弹量
    summary_rebound_rate: Decimal | None  # 回弹率 (%)
    project_name: str  # 文件中“工程名称：”后面的文字（只用来预填）
    document: Document  # 生成报告时从这里复制汇总表、曲线表和图片
    summary_table: etree._Element
    summary_heading: list[etree._Element]  # 汇总表上方的段落（标题、工程名称、桩号、桩长）
    curve_table: etree._Element
    curve_rids: list[str]  # 曲线表中三张图的关系编号（按位置：Q-s、s-lgt、s-lgQ）
    warnings: list[str] = field(default_factory=list)  # §1.3 核对不一致等，不影响输出

    @property
    def loading(self) -> list[LoadRow]:
        return self.rows[: self.loading_count]

    @property
    def unloading(self) -> list[LoadRow]:
        return self.rows[self.loading_count :]

    @property
    def step_load(self) -> Decimal:
        """分级荷载 = 第 2 级荷载 − 第 1 级荷载（§3.1）。"""
        return self.rows[2].load - self.rows[1].load

    @property
    def max_load(self) -> Decimal:
        """最大试验荷载 = 加载段最大荷载。"""
        return self.loading[-1].load

    @property
    def max_settlement(self) -> Decimal:
        """最大沉降量 = 最大试验荷载对应的累计沉降。"""
        return self.loading[-1].settle_total


# ---------------------------------------------------------------- 文字工具


def _norm(s: str) -> str:
    """全角转半角、去掉空白（含不间断空格）。"""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s or ""))


def _text(el: etree._Element) -> str:
    """元素中的文字，制表符算一个空格。"""
    parts = []
    for node in el.iter(W_T, W_TAB):
        parts.append(" " if node.tag == W_TAB else (node.text or ""))
    return "".join(parts)


def _cells(tr: etree._Element) -> list[etree._Element]:
    """一行的单元格，横向合并的格子按所占列数重复（与表格的列对齐）。"""
    result = []
    for tc in tr.findall(W_TC):
        span = tc.find(f"{qn('w:tcPr')}/{qn('w:gridSpan')}")
        result += [tc] * (int(span.get(qn("w:val"))) if span is not None else 1)
    return result


_NUMBER = re.compile(r"^-?\d+(\.\d+)?$")


def _number(text: str) -> Decimal:
    s = _norm(text)
    if not _NUMBER.match(s):
        raise ValueError
    return Decimal(s)


# ---------------------------------------------------------------- 找表格


SUMMARY_COLUMNS = (  # (字段, 表头, 是否必需)
    ("seq", "序号", False),
    ("load", "荷载", True),
    ("time_step", "历时本级", True),
    ("time_total", "历时累计", True),
    ("settle_step", "沉降本级", True),
    ("settle_total", "沉降累计", True),
)
_SUMMARY_LOOKUP = {header: key for key, header, _ in SUMMARY_COLUMNS}


def _summary_columns(tbl: etree._Element) -> dict[str, int] | None:
    """汇总表的列位置 {字段: 列号}；不是汇总表（详测表、曲线表等）时为 None。"""
    rows = tbl.findall(W_TR)
    if len(rows) < 3:
        return None
    top, sub = _cells(rows[0]), _cells(rows[1])
    head = _norm("".join(_text(tc) for tc in top + sub))
    if "读数" in head or "表1" in head:  # 详测表（§1.2）
        return None
    columns: dict[str, int] = {}
    for i, tc in enumerate(top):
        name = re.sub(r"\(.*?\)", "", _norm(_text(tc)))
        sub_name = re.sub(r"\(.*?\)", "", _norm(_text(sub[i]))) if i < len(sub) else ""
        key = _SUMMARY_LOOKUP.get(name + sub_name) or _SUMMARY_LOOKUP.get(name)
        if key and key not in columns:
            columns[key] = i
    if any(required and key not in columns for key, _, required in SUMMARY_COLUMNS):
        return None
    return columns


def _curve_rows(tbl: etree._Element) -> dict[str, etree._Element]:
    """曲线表中“荷载”“本级沉降”“累计沉降”三行。"""
    found = {}
    for tr in tbl.findall(W_TR):
        tcs = tr.findall(W_TC)
        if not tcs:
            continue
        first = re.sub(r"\(.*?\)", "", _norm(_text(tcs[0])))
        key = {"荷载": "load", "本级沉降": "step", "累计沉降": "total"}.get(first)
        if key and key not in found:
            found[key] = tr
    return found


# ---------------------------------------------------------------- 读取


_FIELDS = {
    "pile_no": re.compile(r"试验桩号[:：]\s*(.+?)\s*(?=测试日期|$)"),
    "test_date": re.compile(r"测试日期[:：]\s*(.+?)\s*$"),
    "length": re.compile(r"桩长[:：]\s*(-?\d+(?:\.\d+)?)\s*(?:m|米)?"),
    "diameter": re.compile(r"桩径[:：]\s*(-?\d+(?:\.\d+)?)\s*(?:mm|毫米)?"),
}
_FOOTER = {
    "max_settlement": re.compile(r"最大沉降量[:：]\s*(-?\d+(?:\.\d+)?)"),
    "max_rebound": re.compile(r"最大回弹量[:：]\s*(-?\d+(?:\.\d+)?)"),
    "rebound_rate": re.compile(r"回弹率[:：]\s*(-?\d+(?:\.\d+)?)\s*%"),
}


def read_pile(content: bytes, filename: str = "") -> PileTest:
    """读取一根桩的仪器文件。缺少必要内容时抛出 FileFormatError（逐条中文提示）。"""
    what = f"“{filename}”" if filename else "静载试验文件"
    doc = open_docx(content, what)
    body = doc.element.body
    if next(body.iter("{urn:schemas-microsoft-com:vml}imagedata"), None) is not None:
        raise FileFormatError([f"{what}中有旧格式（VML）的图片，无法读取，请用仪器软件重新导出"])
    errors: list[str] = []

    # 汇总表：第一个表头符合的顶层表格（详测表、曲线表的表头不同）
    summary = columns = None
    for tbl in body.findall(W_TBL):
        columns = _summary_columns(tbl)
        if columns is not None:
            summary = tbl
            break
    if summary is None:
        raise FileFormatError([f"{what}中没有找到汇总表（表头应有“荷载”“历时 本级/累计”“沉降 本级/累计”）"])

    # 汇总表上方的段落：从汇总表往前到标题（含“汇总表”的段落）为止
    heading: list[etree._Element] = []
    el = summary.getprevious()
    while el is not None and el.tag == W_P:
        heading.insert(0, el)
        if "汇总表" in _norm(_text(el)):
            break
        el = el.getprevious()
    head_text = "\n".join(_norm_keep_space(_text(p)) for p in heading)
    values: dict[str, str] = {}
    for key, pattern in _FIELDS.items():
        for line in head_text.split("\n"):
            m = pattern.search(line)
            if m:
                values[key] = m.group(1).strip()
                break
    labels = {"pile_no": "试验桩号", "test_date": "测试日期", "length": "桩长", "diameter": "桩径"}
    for key, label in labels.items():
        if not values.get(key):
            errors.append(f"{what}中没有读到“{label}”")
    test_date = length = diameter = None
    if values.get("test_date"):
        try:
            test_date = parse_date(values["test_date"])
        except ValueError:
            errors.append(f"{what}的测试日期“{values['test_date']}”无法识别（应为 2023-09-12 这样的写法）")
    if values.get("length"):
        length = Decimal(values["length"])
    if values.get("diameter"):
        diameter = Decimal(values["diameter"])
    project_name = ""
    m = re.search(r"工程名称[:：]\s*(.*)", head_text)
    if m:
        project_name = m.group(1).strip()

    # 汇总表各级
    rows: list[LoadRow] = []
    footer = ""
    for n, tr in enumerate(summary.findall(W_TR)[2:], start=1):
        tcs = _cells(tr)
        texts = {key: _text(tcs[i]).strip() if i < len(tcs) else "" for key, i in columns.items()}
        if not any(texts.values()):
            continue
        line = _norm("".join(_text(tc) for tc in tr.findall(W_TC)))
        if "最大沉降量" in line or "回弹" in line:
            footer = line
            continue
        try:
            parsed = {k: _number(texts[k]) for k in ("load", "time_step", "time_total", "settle_step", "settle_total")}
        except ValueError:
            errors.append(f"{what}汇总表第 {n} 行有不是数字的内容：{'、'.join(t for t in texts.values() if t)}")
            continue
        rows.append(LoadRow(seq=texts.get("seq", "") or str(len(rows)), **parsed))
    if len(rows) < 3:
        errors.append(f"{what}汇总表的加载级数太少（至少要有第 0、1、2 级，才能确定分级荷载）")
    footer_values: dict[str, Decimal | None] = {}
    for key, pattern in _FOOTER.items():
        m = pattern.search(footer)
        footer_values[key] = Decimal(m.group(1)) if m else None

    # 曲线表与三张图
    curve = None
    for tbl in body.findall(W_TBL):
        if tbl is not summary and len(_curve_rows(tbl)) == 3:
            curve = tbl
            break
    rids: list[str] = []
    if curve is None:
        errors.append(f"{what}中没有找到曲线表（有“荷载(kN)”“本级沉降(mm)”“累计沉降(mm)”三行和曲线图的表格）")
    else:
        blips = list(curve.iter(qn("a:blip")))
        for blip in blips:
            rid = blip.get(qn("r:embed"))
            part = doc.part.related_parts.get(rid) if rid else None
            if part is None or not part.content_type.startswith("image/"):
                errors.append(f"{what}曲线表中有无法读取的图片（可能是链接的外部文件），请用仪器软件重新导出")
            else:
                rids.append(rid)
        if not errors and len(rids) != CURVE_COUNT:
            errors.append(f"{what}曲线表中应有 {CURVE_COUNT} 张曲线图（Q-s、s-lgt、s-lgQ），实际 {len(rids)} 张")
    if errors:
        raise FileFormatError(errors)

    loading_count = 1
    while loading_count < len(rows) and rows[loading_count].load > rows[loading_count - 1].load:
        loading_count += 1
    pile = PileTest(
        pile_no=values["pile_no"],
        test_date=test_date,
        test_date_text=values["test_date"],
        length=length,
        diameter=diameter,
        rows=rows,
        loading_count=loading_count,
        summary_max_settlement=footer_values["max_settlement"],
        summary_max_rebound=footer_values["max_rebound"],
        summary_rebound_rate=footer_values["rebound_rate"],
        project_name=project_name,
        document=doc,
        summary_table=summary,
        summary_heading=heading,
        curve_table=curve,
        curve_rids=rids,
    )
    pile.warnings = check_pile(pile, _curve_values(curve), _curve_pile_no(curve))
    return pile


def _norm_keep_space(s: str) -> str:
    """全角转半角，保留空格（制表符已换成空格），去掉首尾空白。"""
    return unicodedata.normalize("NFKC", s or "").replace("\xa0", " ").strip()


def _curve_values(curve: etree._Element) -> dict[str, list[str]]:
    """曲线表三行（去掉第一格的行名）的文字。"""
    return {key: [_text(tc).strip() for tc in tr.findall(W_TC)[1:]] for key, tr in _curve_rows(curve).items()}


def _curve_pile_no(curve: etree._Element) -> str | None:
    m = _FIELDS["pile_no"].search(_norm_keep_space(_text(curve)).split("测试日期")[0])
    return m.group(1).strip() if m else None


# ---------------------------------------------------------------- 自动核对（§1.3）


def rebound_rate(max_settlement: Decimal, rebound: Decimal) -> Decimal:
    """回弹率 = 最大回弹量 ÷ 最大沉降量 × 100%（全精度）。"""
    return rebound / max_settlement * 100


def check_pile(pile: PileTest, curve: dict[str, list[str]], curve_pile_no: str | None) -> list[str]:
    """核对累计值、回弹、分级荷载、曲线表与汇总表是否一致（pile-static-load.md §1.3），返回提示（以文件为准）。"""
    no = pile.pile_no
    warnings: list[str] = []
    rows = pile.rows
    for prev, row in zip(rows, rows[1:]):
        if prev.time_total + row.time_step != row.time_total:
            warnings.append(f"{no}：第 {row.seq} 级累计历时 {row.time_total} 不等于上一级累计 {prev.time_total} "
                            f"加本级 {row.time_step}，请核对")
        if prev.settle_total + row.settle_step != row.settle_total:
            warnings.append(f"{no}：第 {row.seq} 级累计沉降 {row.settle_total} 不等于上一级累计 {prev.settle_total} "
                            f"加本级 {row.settle_step}，请核对")

    max_settle = max(r.settle_total for r in rows)
    final = rows[-1].settle_total
    rebound = max_settle - final
    if pile.summary_max_settlement is not None and pile.summary_max_settlement != max_settle:
        warnings.append(f"{no}：汇总表写的最大沉降量 {pile.summary_max_settlement}mm 与累计沉降的最大值 {max_settle}mm 不一致")
    if pile.summary_max_rebound is not None and pile.summary_max_rebound != rebound:
        warnings.append(f"{no}：汇总表写的最大回弹量 {pile.summary_max_rebound}mm 与计算值 {max_settle} − {final} = "
                        f"{rebound}mm 不一致")
    if pile.summary_rebound_rate is not None and max_settle > 0:
        rate = round_to(rebound_rate(max_settle, rebound), REBOUND_RATE_DECIMALS)
        if rate != pile.summary_rebound_rate:
            warnings.append(f"{no}：汇总表写的回弹率 {pile.summary_rebound_rate}% 与计算值 {rate}% 不一致")
    if None in (pile.summary_max_settlement, pile.summary_max_rebound, pile.summary_rebound_rate):
        warnings.append(f"{no}：汇总表末行没有读到最大沉降量、最大回弹量或回弹率，请核对")

    # 分级（JGJ 106-2014 第 4.3.3 条）
    loading = pile.loading
    step = pile.step_load
    if loading[0].load != 0:
        warnings.append(f"{no}：汇总表第一行荷载应为 0，实际 {loading[0].load}kN")
    if loading[1].load != step * FIRST_STEP_FACTOR:
        warnings.append(f"{no}：第一级荷载 {loading[1].load}kN 不是分级荷载 {step}kN 的 2 倍，请核对")
    for prev, row in zip(loading[1:], loading[2:]):
        if row.load - prev.load != step:
            warnings.append(f"{no}：第 {row.seq} 级荷载 {row.load}kN 与上一级相差 {row.load - prev.load}kN，"
                            f"不是分级荷载 {step}kN（应逐级等量加载）")
    previous = loading[-1]
    for row in pile.unloading:
        if previous.load - row.load != step * UNLOAD_STEP_FACTOR:
            warnings.append(f"{no}：第 {row.seq} 级卸载 {previous.load - row.load}kN，不是分级荷载 {step}kN 的 2 倍")
        previous = row
    if not pile.unloading:
        warnings.append(f"{no}：汇总表没有卸载段")
    elif pile.unloading[-1].load != 0:
        warnings.append(f"{no}：卸载段最后一级荷载应为 0，实际 {pile.unloading[-1].load}kN")

    # 曲线表与汇总表加载段
    expected = {
        "load": [r.load for r in loading],
        "step": [r.settle_step for r in loading],
        "total": [r.settle_total for r in loading],
    }
    names = {"load": "荷载", "step": "本级沉降", "total": "累计沉降"}
    for key, values in expected.items():
        try:
            got = [_number(t) for t in curve.get(key, []) if t]
        except ValueError:
            got = None
        if got != values:
            warnings.append(f"{no}：曲线表中的“{names[key]}”一行与汇总表加载段不一致，请核对")
    if curve_pile_no is not None and curve_pile_no != no:
        warnings.append(f"{no}：曲线表上写的桩号是“{curve_pile_no}”，与汇总表上方的“{no}”不一致")
    return warnings


# ---------------------------------------------------------------- 排序


def pile_sort_key(pile_no: str) -> tuple:
    """按桩号中的数字排序：76# < 115# < 255#（§1.2）；没有数字的排在后面，按文字排。"""
    numbers = re.findall(r"\d+", pile_no)
    return (0, [int(n) for n in numbers], pile_no) if numbers else (1, [], pile_no)
