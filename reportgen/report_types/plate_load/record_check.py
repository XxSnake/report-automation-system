"""手写原始记录表识别结果的整理与核对（plate-load.md §10）。纯函数，不读写文件，不依赖识别软件。

输入是 `record_ocr.py` 逐格识别出的文字（每页若干行 × 13 列），每格有几个候选（同一格用不同的图像处理各识别一次），
输出每一行读数的取值和可靠程度：

- 列（记录表从左到右）：加载分级、千斤顶读数、校正荷载、单位压力、经过时间、间隔时间、1～4 号表、平均值、级差、备注；
- 有百分表读数或平均值的行是“读数行”；只有加载分级、千斤顶读数、荷载的行是“级行”（每级开头一行）；
- 读数都是两位小数（mm）。识别结果只取数字，末两位为小数；小数点前的整数位常被认错（0 认成 9、1 认成 4），
  用参照值纠正：同一级内用同一列上一行的读数（读数是连续的），每级第一行用本行识别得完整的格；
- 行内自检：四块表读数的平均（修约到 0.01）应等于手写的平均值。恰好为 5 时，GB/T 8170 和四舍五入两种修约结果都认可
  （记录员手算时用哪种待确认，plate-load.md §7）。在各格的候选中找能满足这一条、
  且与上一行连续的组合，找到了就认为这一行“一致”（可靠）；
- 找不到时，看平均值和四表平均哪个与上一行连续、在四块表之间，取那个，记“推断”；都不行记“存疑”，要人工核对；
- 与 .JY 比对：.JY 每级开头有一条 0 分钟读数（= 上一级最后读数），记录表上没有这一行；去掉后按顺序一一对应。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from itertools import product
from statistics import median

from reportgen.common.rounding import RoundingMode, round_to
from reportgen.common.rsjyc_jy import JyReading

COLUMNS = ("加载分级", "千斤顶读数", "校正荷载", "单位压力", "经过时间", "间隔时间", "1号表", "2号表", "3号表", "4号表", "平均值", "级差", "备注")
COL_STAGE, COL_JACK, COL_LOAD, COL_PRESSURE, COL_MINUTES, COL_INTERVAL = range(6)
COL_GAUGES = (6, 7, 8, 9)
COL_AVERAGE = 10

INT_FIX = Decimal("0.5")  # 换一个整数位后与参照值的差距能缩小这么多，才认为整数位认错了
ROW_SPREAD = Decimal("0.20")  # 同一行四块表与它们的中位数相差不超过它
STEP_CHANGE = Decimal("0.30")  # 同一级内相邻两次读数相差不超过它；每级第一次读数不受限制
CENT = Decimal("0.01")
CLEAN = re.compile(r"^\d{1,2}\.\d\d$")  # 识别得完整的读数

RELIABLE = "一致"  # 四块表的平均 = 手写平均值
INFERRED = "推断"  # 两者对不上，取与上一行连续的那个
UNSURE = "存疑"  # 无法判断，需要人工核对


@dataclass(frozen=True)
class SheetRow:
    """记录表的一行：13 格，每格是识别出的候选文字（第一个为主要结果，可为空）。page、row 从 1 起。"""

    page: int
    row: int
    cells: tuple[tuple[str, ...], ...]

    def text(self, col: int) -> str:
        return self.cells[col][0] if self.cells[col] else ""

    def filled(self, col: int) -> bool:
        return any(t.strip() for t in self.cells[col])

    def has_readings(self) -> bool:
        return any(self.filled(c) for c in (*COL_GAUGES, COL_AVERAGE))


@dataclass(frozen=True)
class ReadingRow:
    page: int
    row: int
    stage_start: bool  # 每级的第一行读数（前面是级行）
    minutes_text: str
    gauge_texts: tuple[str, ...]  # 主要识别结果
    average_text: str
    gauges: tuple[Decimal | None, ...]  # 取用的四块表读数
    average: Decimal | None  # 取用的手写平均值
    gauge_mean: Decimal | None  # 四块表的平均（修约到 0.01）
    value: Decimal | None  # 这一行平均值的取值
    status: str  # RELIABLE / INFERRED / UNSURE


def parse_reading(text: str, hint: Decimal | None = None) -> Decimal | None:
    """识别文字 → 两位小数的读数（Decimal）。末两位数字为小数；换成 hint 附近的整数位能明显更接近 hint 时，改用那个整数位。"""
    d = re.sub(r"\D", "", text)
    if len(d) < 3:
        return None
    frac = Decimal(int(d[-2:])) / 100
    value = int(d[:-2]) + frac
    if hint is not None:
        base = int(hint)
        candidates = [Decimal(b) + frac for b in (base - 1, base, base + 1) if b >= 0]
        nearest = min(candidates, key=lambda v: abs(v - hint))
        if abs(value - hint) - abs(nearest - hint) > INT_FIX:
            value = nearest
    return value.quantize(CENT)


def _candidates(texts: tuple[str, ...], hint: Decimal | None) -> list[tuple[Decimal, int]]:
    """候选值及票数（几种图像处理认出同一个值），票多的在前，同票按识别顺序。"""
    votes: Counter[Decimal] = Counter()
    order: list[Decimal] = []
    for t in texts:
        v = parse_reading(t, hint)
        if v is None:
            continue
        if v not in votes:
            order.append(v)
        votes[v] += 1
    return sorted(((v, votes[v]) for v in order), key=lambda x: -x[1])


def _clean_median(row: SheetRow) -> Decimal | None:
    clean = [Decimal(t.strip()) for c in (*COL_GAUGES, COL_AVERAGE) for t in row.cells[c] if CLEAN.match(t.strip())]
    return Decimal(median(clean)) if clean else None


def _continuous(v: Decimal | None, previous: Decimal | None, stage_start: bool) -> bool:
    if v is None:
        return False
    return stage_start or previous is None or abs(v - previous) <= STEP_CHANGE


def _mean(values) -> Decimal:
    return round_to(sum(values) / len(values), 2)


def _mean_options(values) -> set[Decimal]:
    """四表平均的两种修约结果（GB/T 8170、四舍五入），不是恰好为 5 时两者相同。"""
    m = sum(values) / len(values)
    return {round_to(m, 2), round_to(m, 2, RoundingMode.HALF_UP)}


def _gauges_fit(gauges, prev_gauges, stage_start: bool) -> bool:
    mid = Decimal(median(gauges))
    return all(_continuous(g, p, stage_start) and abs(g - mid) <= ROW_SPREAD for g, p in zip(gauges, prev_gauges))


def _decide(gauge_cands, avg_cands, prev_gauges, previous, stage_start):
    """返回 (gauges, average, mean, value, status)。"""
    # 1) 候选组合中找“四表平均 = 平均值”且连续的，票数最多的组合
    best = None
    for combo in product(*[c or [(None, 0)] for c in gauge_cands]):
        gauges = [v for v, _ in combo]
        if any(g is None for g in gauges) or not _gauges_fit(gauges, prev_gauges, stage_start):
            continue
        means = _mean_options(gauges)
        for avg, n in avg_cands:
            if avg in means and _continuous(avg, previous, stage_start):
                score = sum(k for _, k in combo) + n
                if best is None or score > best[0]:
                    best = (score, tuple(gauges), avg)
    if best:
        _, gauges, avg = best
        return gauges, avg, avg, avg, RELIABLE

    # 2) 对不上：各格取票数最多且与同一列上一行连续的值
    gauges = []
    for cands, p in zip(gauge_cands, prev_gauges):
        ok = [v for v, _ in cands if _continuous(v, p, stage_start)]
        gauges.append(ok[0] if ok else None)
    known = [g for g in gauges if g is not None]
    if len(known) >= 3:  # 去掉与其他表相差太大的
        mid = Decimal(median(known))
        gauges = [g if g is not None and abs(g - mid) <= ROW_SPREAD else None for g in gauges]
        known = [g for g in gauges if g is not None]
    mean = _mean(known) if len(known) == len(COL_GAUGES) else None
    in_range = [
        v for v, _ in avg_cands
        if _continuous(v, previous, stage_start) and (len(known) < 2 or min(known) <= v <= max(known))
    ]
    avg = in_range[0] if in_range else None
    mean_ok = _continuous(mean, previous, stage_start)
    if avg is not None and not mean_ok:
        return tuple(gauges), avg, mean, avg, INFERRED
    if mean_ok and avg is None:
        return tuple(gauges), avg, mean, mean, INFERRED
    fallback = avg if avg is not None else (avg_cands[0][0] if avg_cands else mean)
    return tuple(gauges), avg, mean, fallback, UNSURE


def reading_rows(rows: list[SheetRow]) -> list[ReadingRow]:
    out: list[ReadingRow] = []
    previous: Decimal | None = None
    prev_gauges: list[Decimal | None] = [None] * len(COL_GAUGES)
    stage_start = True
    for r in rows:
        if any(r.filled(c) for c in (COL_STAGE, COL_JACK, COL_LOAD)):
            stage_start = True  # 新的一级：分级、荷载可以单独一行，也可以与本级第一次读数写在同一行
        if not r.has_readings():
            continue
        row_hint = previous
        if stage_start or previous is None:
            row_hint = _clean_median(r) or previous
        gauge_cands = [
            _candidates(r.cells[c], p if (p is not None and not stage_start) else row_hint)
            for c, p in zip(COL_GAUGES, prev_gauges)
        ]
        avg_cands = _candidates(r.cells[COL_AVERAGE], row_hint)
        gauges, avg, mean, value, status = _decide(gauge_cands, avg_cands, prev_gauges, previous, stage_start)
        out.append(
            ReadingRow(
                r.page, r.row, stage_start, r.text(COL_MINUTES), tuple(r.text(c) for c in COL_GAUGES),
                r.text(COL_AVERAGE), gauges, avg, mean, value, status,
            )
        )
        # 后面几行的参照只用可靠的结果：存疑的平均值、对不上的那一行的各表读数不作参照
        if value is not None and status != UNSURE:
            previous = value
        if status == RELIABLE:
            prev_gauges = list(gauges)
        stage_start = False
    return out


@dataclass(frozen=True)
class Comparison:
    sheet: ReadingRow
    jy: JyReading | None

    @property
    def matches(self) -> bool:
        return self.jy is not None and self.sheet.value == self.jy.average


def jy_sheet_readings(readings: list[JyReading]) -> list[JyReading]:
    """记录表上有的读数：去掉每级开头的 0 分钟读数。"""
    return [r for r in readings if r.minutes > 0]


def compare(sheet: list[ReadingRow], readings: list[JyReading]) -> list[Comparison]:
    """按顺序一一对应。记录表行数多于 .JY 时，多出的行 jy 为 None；行数是否相同由调用方提示。"""
    jy = jy_sheet_readings(readings)
    return [Comparison(s, jy[i] if i < len(jy) else None) for i, s in enumerate(sheet)]
