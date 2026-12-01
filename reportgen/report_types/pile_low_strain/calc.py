"""基桩低应变检测：统计与报告文字（pile-low-strain.md §3）。

纯函数，不读写文件（design.md §7）。输入为汇总表读出的各桩数据和项目录入的信息，
输出统计结果和报告中各段落的文字；`report.py` 只把这些文字填进模板。

- 百分比 = 根数 ÷ 基数 × 100，按 GB/T 8170 修约到 2 位小数（用户 2026-12-01 确定）；修约后是整数的不写小数（“100%”）；
- 只列出实际出现的类别，按Ⅰ→Ⅳ的顺序；修约后各类别之和可能不是 100%，不调整；
- 计算全程 Decimal，修约只在输出文字时进行（`round_to`）。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from reportgen.common.docx_report import fmt_date
from reportgen.common.rounding import round_to

from .readers import PileRecord
from .standards import CATEGORY_ORDER, PERCENT_DECIMALS, STANDARD, STANDARD_TITLE, Category


@dataclass(frozen=True)
class CategoryCount:
    category: Category
    count: int
    percent: Decimal  # 占检测根数的百分比（全精度）


@dataclass(frozen=True)
class Statistics:
    tested: int  # 检测根数 n
    total: int  # 施工总根数 N
    ratio: Decimal  # 抽检比例 n ÷ N × 100（全精度）
    categories: list[CategoryCount]  # 只含实际出现的类别，按Ⅰ→Ⅳ

    @property
    def has_severe(self) -> bool:
        """出现Ⅲ、Ⅳ类桩（需要补充结论）。"""
        return any(c.category.severe for c in self.categories)


def percent(count: int, base: int) -> Decimal:
    return Decimal(count) * 100 / Decimal(base)


def percent_text(value: Decimal) -> str:
    """“83.33%”“12.50%”：GB/T 8170 修约到 2 位小数，保留末尾 0；修约后是整数的不写小数，如“100%”“20%”
    （用户 2026-12-01 确定）。"""
    rounded = round_to(value, PERCENT_DECIMALS)
    if rounded == rounded.to_integral_value():
        return f"{rounded.to_integral_value()}%"
    return f"{rounded}%"


def statistics(piles: list[PileRecord], total: int) -> Statistics:
    n = len(piles)
    if n == 0 or total <= 0:
        raise ValueError("没有桩数据或施工总根数不对，无法统计")
    counts = [CategoryCount(c, k, percent(k, n)) for c in CATEGORY_ORDER
              if (k := sum(1 for p in piles if p.category is c))]
    return Statistics(n, total, percent(n, total), counts)


def distinct(values: Iterable) -> list:
    """按出现顺序去重（Decimal 按数值比较，保留第一次出现的写法：37.0 与 37 算同一个，写作 37.0）。"""
    result: list = []
    for v in values:
        if v not in result:
            result.append(v)
    return result


def design_values(piles: list[PileRecord]) -> dict[str, str]:
    """设计参数（pile-low-strain.md §3.2）：所有桩相同时写一个值；不同时按出现顺序去重，用“、”连接。"""
    return {
        "diameter": "、".join(f"{v}mm" for v in distinct(p.diameter for p in piles)),
        "length": "、".join(f"{v}m" for v in distinct(p.length for p in piles)),
        "strength": "、".join(distinct(p.strength for p in piles)),
    }


# ---------------------------------------------------------------- 检测日期（§3.4，用户 2026-12-01 确定）


def _consecutive(dates: list[date]) -> bool:
    return all(b - a == timedelta(days=1) for a, b in zip(dates, dates[1:]))


def date_header_text(dates: list[date]) -> str:
    """首页“检测日期”：2026.10.13；连续多天 2026.10.13～2026.10.15；不连续 2026.10.13、2026.10.15。"""
    dates = sorted(set(dates))
    if not dates:
        return ""

    def dot(d: date) -> str:
        return f"{d.year}.{d.month:02d}.{d.day:02d}"

    if len(dates) > 1 and _consecutive(dates):
        return f"{dot(dates[0])}～{dot(dates[-1])}"
    return "、".join(dot(d) for d in dates)


def _short(d: date, prev: date) -> str:
    """接在前一个日期后面的写法：同年同月只写日，同年写月日，跨年写全。"""
    if d.year != prev.year:
        return fmt_date(d)
    if d.month != prev.month:
        return f"{d.month}月{d.day}日"
    return f"{d.day}日"


def date_sentence_text(dates: list[date]) -> str:
    """工程概况中的写法：2026年10月13日；连续 2026年10月13日至15日（跨月“2026年10月30日至11月2日”）；
    不连续 2026年10月13日、15日、18日（跨月“2026年10月30日、11月2日”）。"""
    dates = sorted(set(dates))
    if not dates:
        return ""
    if len(dates) > 1 and _consecutive(dates):
        return f"{fmt_date(dates[0])}至{_short(dates[-1], dates[0])}"
    parts = [fmt_date(dates[0])]
    for prev, d in zip(dates, dates[1:]):
        parts.append(_short(d, prev))
    return "、".join(parts)


# ---------------------------------------------------------------- 段落文字（§3.3）


def _categories_text(stats: Statistics, phrase: str, spaced: bool = False) -> str:
    """“Ⅰ类桩5根，占抽检比例83.33%，Ⅱ类桩1根，占抽检比例16.67%”。

    spaced=True 时罗马数字前后各加一个空格（“ Ⅰ 类桩”）：首页检测结论的字体中罗马数字与前后的字挤在一起
    （用户 2026-12-01 要求）。"""
    def label(c: CategoryCount) -> str:
        return f" {c.category.value} 类桩" if spaced else c.category.label

    return "，".join(f"{label(c)}{c.count}根，{phrase}{percent_text(c.percent)}" for c in stats.categories)


def _with_supplement(text: str, stats: Statistics, supplement: str) -> str:
    """出现Ⅲ、Ⅳ类桩且填写了补充结论时，接在结论后面。没有Ⅲ、Ⅳ类桩时不输出（避免留下过时的文字）。"""
    supplement = supplement.strip()
    if stats.has_severe and supplement:
        return text + supplement
    return text


@dataclass(frozen=True)
class Paragraphs:
    overview_parties: str  # 一、工程概况第 1 段
    overview_piles: str  # 第 2 段
    overview_commission: str  # 第 3 段
    conclusion_summary: str  # 首页“检测结论”
    conclusion_final: str  # 八、结论


def paragraphs(
    *,
    piles: list[PileRecord],
    total: int,
    project_name: str,
    project_address: str,
    client: str,
    company: str,
    participants: dict[str, str],  # {"owner": …, "designer": …, "supervisor": …, "contractor": …}，未填写的为“/”
    pile_types: list[str],
    strength_percent: Decimal,
    dates: list[date],
    supplement: str = "",
) -> Paragraphs:
    stats = statistics(piles, total)
    design = design_values(piles)
    n = stats.tested
    parties = (
        f"该工程位于{project_address}，由{participants['owner']}建设；{participants['designer']}设计；"
        f"{participants['supervisor']}监理；{participants['contractor']}施工。"
    )
    pile_text = (
        f"本工程受检桩基桩型为{'、'.join(t.strip() for t in pile_types if t.strip())}，"
        f"设计桩径为{design['diameter']}，设计桩长为{design['length']}，桩身混凝土设计强度等级为{design['strength']}。"
        f"检测时受检桩混凝土强度已达到设计强度的{strength_percent}%，满足低应变法检测的强度要求。"
    )
    commission = (
        f"受{client}委托，{company}检测鉴定中心于{date_sentence_text(dates)}对{project_name}的{n}根工程桩"
        f"进行桩身完整性检测（低应变法）。"
    )
    summary = (
        f"依据{STANDARD_TITLE}（{STANDARD}）对{project_name}{n}根工程桩进行了桩身完整性检测（低应变法），"
        f"该项目工程桩共施工{stats.total}根，抽检比例为{percent_text(stats.ratio)}。"
        f"其中{_categories_text(stats, '占抽检比例', spaced=True)}。"
    )
    final = f"本次低应变试验共检测{n}根工程桩，其中{_categories_text(stats, '占所测桩数的')}。"
    return Paragraphs(
        overview_parties=parties,
        overview_piles=pile_text,
        overview_commission=commission,
        conclusion_summary=_with_supplement(summary, stats, supplement),
        conclusion_final=_with_supplement(final, stats, supplement),
    )
