"""读取 RS-JYC 静载荷测试仪软件导出的 .docx（静载、浅层平板载荷共用）。

两种试验的导出文件结构相同（pile-static-load.md §1、plate-load.md §1），只有标签、尺寸字段和荷载单位不同，
这些差别写在 `Layout` 里：
- 标题“××汇总表”，段落“工程名称：”“<编号标签>：…测试日期：…”和尺寸字段（静载“桩长”“桩径”，平板载荷“压板面积”）；
- 汇总表：两行表头 + 每级一行 + 末行“最大沉降量…最大回弹量…回弹率…”；可选的详测表（忽略）；
- 曲线表：荷载、本级沉降、累计沉降三行 + 三张 EMF 曲线。

- 上传的文件只当数据读取，安全检查与低应变相同（`pile_low_strain.readers.open_docx`）；
- 按表头文字找表和列，不按位置；有“读数”“表 1”的是详测表，跳过；
- 数值用 Decimal 读取，保留原写法（“0.00”“-0.10”不变），不经过 float；
- 自动核对的结果作为提示（warnings）返回，以文件为准，不改数。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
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

W_P, W_T, W_TAB, W_TBL, W_TR, W_TC = (qn(f"w:{t}") for t in ("p", "t", "tab", "tbl", "tr", "tc"))
CURVE_COUNT = 3  # 曲线表中的三张图


@dataclass(frozen=True)
class Layout:
    """一种试验的导出文件的写法。"""

    what: str  # 没有文件名时对文件的称呼，如“静载试验文件”
    number_label: str  # 编号的标签，如“试验桩号”“试验点号”
    number_word: str  # 提示中对编号的称呼，如“桩号”“点号”
    fields: tuple[tuple[str, str], ...]  # 尺寸字段 (键, 标签)，值为数字，可带单位
    load_unit: str  # 默认的荷载单位，如“kN”“kPa”；汇总表表头写了单位时以表头为准（LoadFile.load_unit）
    curve_names: tuple[str, ...]  # 三张曲线按位置的名称
    first_step_factor: Decimal  # 第一级荷载 = 分级荷载 × 此倍数
    unload_step_factor: Decimal  # 每级卸载量 = 分级荷载 × 此倍数
    rebound_rate_decimals: int  # 回弹率修约位数（GB/T 8170），与仪器文件末行一致


@dataclass(frozen=True)
class LoadRow:
    """汇总表的一行（一级荷载）。数值为 Decimal，保留文件里的写法。"""

    seq: str
    load: Decimal  # 荷载（单位见 LoadFile.load_unit）
    time_step: Decimal  # 历时本级 (min)
    time_total: Decimal  # 历时累计 (min)
    settle_step: Decimal  # 沉降本级 (mm)
    settle_total: Decimal  # 沉降累计 (mm)


class LoadSeries:
    """有 `rows`、`loading_count` 的试验结果共用的量（加载段、卸载段、分级荷载、最大荷载、最大沉降）。"""

    rows: list[LoadRow]
    loading_count: int

    @property
    def loading(self) -> list[LoadRow]:
        return self.rows[: self.loading_count]

    @property
    def unloading(self) -> list[LoadRow]:
        return self.rows[self.loading_count :]

    @property
    def step_load(self) -> Decimal:
        """分级荷载 = 第 2 级荷载 − 第 1 级荷载。"""
        return self.rows[2].load - self.rows[1].load

    @property
    def max_load(self) -> Decimal:
        """最大试验荷载 = 加载段最大荷载。"""
        return self.loading[-1].load

    @property
    def max_settlement(self) -> Decimal:
        """最大沉降量 = 最大试验荷载对应的累计沉降。"""
        return self.loading[-1].settle_total


@dataclass
class LoadFile(LoadSeries):
    """读出的一个文件（还没有按报告类型整理）。"""

    number: str
    test_date: date
    test_date_text: str
    values: dict[str, Decimal]  # 尺寸字段（Layout.fields）
    rows: list[LoadRow]
    loading_count: int
    summary_max_settlement: Decimal | None
    summary_max_rebound: Decimal | None
    summary_rebound_rate: Decimal | None
    project_name: str
    document: Document
    summary_table: etree._Element
    summary_heading: list[etree._Element]  # 汇总表上方的段落（标题、工程名称、编号、尺寸）
    curve_table: etree._Element
    curve_rids: list[str]  # 曲线表中三张图的关系编号（按位置）
    curve_values: dict[str, list[str]]  # 曲线表“荷载”“本级沉降”“累计沉降”三行的文字
    curve_number: str | None  # 曲线表上写的编号
    load_unit: str = ""  # 汇总表“荷载”列表头中的单位（“kN”“kPa”）；表头没写时为 Layout.load_unit


# ---------------------------------------------------------------- 文字工具


def norm(s: str) -> str:
    """全角转半角、去掉空白（含不间断空格）。"""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s or ""))


def norm_keep_space(s: str) -> str:
    """全角转半角，保留空格（制表符已换成空格），去掉首尾空白。"""
    return unicodedata.normalize("NFKC", s or "").replace("\xa0", " ").strip()


def text_of(el: etree._Element) -> str:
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


def number(text: str) -> Decimal:
    s = norm(text)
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
    head = norm("".join(text_of(tc) for tc in top + sub))
    if "读数" in head or "表1" in head:  # 详测表
        return None
    columns: dict[str, int] = {}
    for i, tc in enumerate(top):
        name = re.sub(r"\(.*?\)", "", norm(text_of(tc)))
        sub_name = re.sub(r"\(.*?\)", "", norm(text_of(sub[i]))) if i < len(sub) else ""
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
        first = re.sub(r"\(.*?\)", "", norm(text_of(tcs[0])))
        key = {"荷载": "load", "本级沉降": "step", "累计沉降": "total"}.get(first)
        if key and key not in found:
            found[key] = tr
    return found


# ---------------------------------------------------------------- 读取


_UNIT = re.compile(r"\((kN|kPa)\)", re.IGNORECASE)


def _header_unit(tbl: etree._Element, col: int) -> str:
    """汇总表“荷载”列表头中的单位：“荷载(kN)”→“kN”，“荷载(kPa)”→“kPa”；没写时为空。
    平板载荷的文件有的用 kPa、有的用 kN（用户 2026-12-16 上传的样例），要按表头区分。"""
    rows = tbl.findall(W_TR)
    for tr in rows[:2]:
        tcs = _cells(tr)
        if col < len(tcs):
            m = _UNIT.search(norm(text_of(tcs[col])))
            if m:
                return {"kn": "kN", "kpa": "kPa"}[m.group(1).lower()]
    return ""


_FOOTER = {
    "max_settlement": re.compile(r"最大沉降量[:：]\s*(-?\d+(?:\.\d+)?)"),
    "max_rebound": re.compile(r"最大回弹量[:：]\s*(-?\d+(?:\.\d+)?)"),
    "rebound_rate": re.compile(r"回弹率[:：]\s*(-?\d+(?:\.\d+)?)\s*%"),
}
_TEST_DATE = re.compile(r"测试日期[:：]\s*(.+?)\s*$")


def _number_pattern(layout: Layout) -> re.Pattern:
    return re.compile(rf"{layout.number_label}[:：]\s*(.+?)\s*(?=测试日期|$)")


def read_load_file(content: bytes, filename: str, layout: Layout) -> LoadFile:
    """读取一个仪器文件。缺少必要内容时抛出 FileFormatError（逐条中文提示）。"""
    what = f"“{filename}”" if filename else layout.what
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
        if "汇总表" in norm(text_of(el)):
            break
        el = el.getprevious()
    lines = [norm_keep_space(text_of(p)) for p in heading]
    patterns = {"number": _number_pattern(layout), "test_date": _TEST_DATE}
    patterns.update({key: re.compile(rf"{label}[:：]\s*(-?\d+(?:\.\d+)?)") for key, label in layout.fields})
    found: dict[str, str] = {}
    for key, pattern in patterns.items():
        for line in lines:
            m = pattern.search(line)
            if m:
                found[key] = m.group(1).strip()
                break
    labels = {"number": layout.number_label, "test_date": "测试日期", **dict(layout.fields)}
    for key, label in labels.items():
        if not found.get(key):
            errors.append(f"{what}中没有读到“{label}”")
    test_date = None
    if found.get("test_date"):
        try:
            test_date = parse_date(found["test_date"])
        except ValueError:
            errors.append(f"{what}的测试日期“{found['test_date']}”无法识别（应为 2023-09-12 这样的写法）")
    values = {key: Decimal(found[key]) for key, _ in layout.fields if found.get(key)}
    project_name = ""
    m = re.search(r"工程名称[:：]\s*(.*)", "\n".join(lines))
    if m:
        project_name = m.group(1).strip()

    # 汇总表各级
    rows: list[LoadRow] = []
    footer = ""
    for n, tr in enumerate(summary.findall(W_TR)[2:], start=1):
        tcs = _cells(tr)
        texts = {key: text_of(tcs[i]).strip() if i < len(tcs) else "" for key, i in columns.items()}
        if not any(texts.values()):
            continue
        line = norm("".join(text_of(tc) for tc in tr.findall(W_TC)))
        if "最大沉降量" in line or "回弹" in line:
            footer = line
            continue
        try:
            parsed = {k: number(texts[k]) for k in ("load", "time_step", "time_total", "settle_step", "settle_total")}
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
        u = layout.load_unit
        errors.append(f"{what}中没有找到曲线表（有“荷载({u})”“本级沉降(mm)”“累计沉降(mm)”三行和曲线图的表格）")
    else:
        for blip in curve.iter(qn("a:blip")):
            rid = blip.get(qn("r:embed"))
            part = doc.part.related_parts.get(rid) if rid else None
            if part is None or not part.content_type.startswith("image/"):
                errors.append(f"{what}曲线表中有无法读取的图片（可能是链接的外部文件），请用仪器软件重新导出")
            else:
                rids.append(rid)
        if not errors and len(rids) != CURVE_COUNT:
            names = "、".join(layout.curve_names)
            errors.append(f"{what}曲线表中应有 {CURVE_COUNT} 张曲线图（{names}），实际 {len(rids)} 张")
    if errors:
        raise FileFormatError(errors)

    loading_count = 1
    while loading_count < len(rows) and rows[loading_count].load > rows[loading_count - 1].load:
        loading_count += 1
    m = _number_pattern(layout).search(norm_keep_space(text_of(curve)).split("测试日期")[0])
    return LoadFile(
        number=found["number"],
        test_date=test_date,
        test_date_text=found["test_date"],
        values=values,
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
        curve_values={key: [text_of(tc).strip() for tc in tr.findall(W_TC)[1:]] for key, tr in _curve_rows(curve).items()},
        curve_number=m.group(1).strip() if m else None,
        load_unit=_header_unit(summary, columns["load"]) or layout.load_unit,
    )


# ---------------------------------------------------------------- 自动核对


def rebound_rate(max_settlement: Decimal, rebound: Decimal) -> Decimal:
    """回弹率 = 最大回弹量 ÷ 最大沉降量 × 100%（全精度）。"""
    return rebound / max_settlement * 100


def check_load_file(f: LoadFile, layout: Layout) -> list[str]:
    """核对累计值、回弹、分级荷载、曲线表与汇总表是否一致，返回提示（以文件为准）。"""
    no = f.number
    u = f.load_unit or layout.load_unit
    warnings: list[str] = []
    rows = f.rows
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
    if f.summary_max_settlement is not None and f.summary_max_settlement != max_settle:
        warnings.append(f"{no}：汇总表写的最大沉降量 {f.summary_max_settlement}mm 与累计沉降的最大值 {max_settle}mm 不一致")
    if f.summary_max_rebound is not None and f.summary_max_rebound != rebound:
        warnings.append(f"{no}：汇总表写的最大回弹量 {f.summary_max_rebound}mm 与计算值 {max_settle} − {final} = "
                        f"{rebound}mm 不一致")
    if f.summary_rebound_rate is not None and max_settle > 0:
        rate = round_to(rebound_rate(max_settle, rebound), layout.rebound_rate_decimals)
        if rate != f.summary_rebound_rate:
            warnings.append(f"{no}：汇总表写的回弹率 {f.summary_rebound_rate}% 与计算值 {rate}% 不一致")
    if None in (f.summary_max_settlement, f.summary_max_rebound, f.summary_rebound_rate):
        warnings.append(f"{no}：汇总表末行没有读到最大沉降量、最大回弹量或回弹率，请核对")

    # 分级
    loading = f.loading
    step = f.step_load
    if loading[0].load != 0:
        warnings.append(f"{no}：汇总表第一行荷载应为 0，实际 {loading[0].load}{u}")
    if loading[1].load != step * layout.first_step_factor:
        warnings.append(f"{no}：第一级荷载 {loading[1].load}{u} 不是分级荷载 {step}{u} 的 "
                        f"{layout.first_step_factor} 倍，请核对")
    for prev, row in zip(loading[1:], loading[2:]):
        if row.load - prev.load != step:
            warnings.append(f"{no}：第 {row.seq} 级荷载 {row.load}{u} 与上一级相差 {row.load - prev.load}{u}，"
                            f"不是分级荷载 {step}{u}（应逐级等量加载）")
    previous = loading[-1]
    for row in f.unloading:
        if previous.load - row.load != step * layout.unload_step_factor:
            warnings.append(f"{no}：第 {row.seq} 级卸载 {previous.load - row.load}{u}，"
                            f"不是分级荷载 {step}{u} 的 {layout.unload_step_factor} 倍")
        previous = row
    if not f.unloading:
        warnings.append(f"{no}：汇总表没有卸载段")
    elif f.unloading[-1].load != 0:
        warnings.append(f"{no}：卸载段最后一级荷载应为 0，实际 {f.unloading[-1].load}{u}")

    # 曲线表与汇总表加载段
    expected = {
        "load": [r.load for r in loading],
        "step": [r.settle_step for r in loading],
        "total": [r.settle_total for r in loading],
    }
    names = {"load": "荷载", "step": "本级沉降", "total": "累计沉降"}
    for key, values in expected.items():
        try:
            got = [number(t) for t in f.curve_values.get(key, []) if t]
        except ValueError:
            got = None
        if got != values:
            warnings.append(f"{no}：曲线表中的“{names[key]}”一行与汇总表加载段不一致，请核对")
    if f.curve_number is not None and f.curve_number != no:
        warnings.append(f"{no}：曲线表上写的{layout.number_word}是“{f.curve_number}”，"
                        f"与汇总表上方的“{no}”不一致")
    return warnings
