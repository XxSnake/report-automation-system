"""基桩静载试验：每根桩的判定、统计与报告文字（pile-static-load.md §3、§4）。

纯函数，不读写文件（design.md §7）。输入为仪器文件读出的各桩数据和录入的 Ra、是否破坏等，
输出每根桩的结果和报告中各段落的文字；`report.py` 只把这些填进模板。

- 计算全程 Decimal；荷载、沉降照文件写法输出，不重新修约；抽检比例按 GB/T 8170 修约（同低应变）；
- 设计单桩竖向抗压极限承载力 = 2Ra（JGJ 106-2014 第 4.1.3 条）；
- 未破坏：极限承载力写“≥最大试验荷载”，相应沉降量 = 最大沉降量（第 4.4.2 条第 5 款）；
- 破坏：极限承载力取破坏的前一级荷载，相应沉降量取前一级的累计沉降（用户 2026-12-01 确定），
  缓变型等情况可手动填写（§3.3）。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from reportgen.report_types.pile_low_strain.calc import (  # 写法与低应变相同（§3.4、§3.5）
    date_header_text,
    date_sentence_text,
    distinct,
    percent,
    percent_text,
)

from .readers import PileTest
from .standards import FAILURE_SETTLEMENT_MM, FAILURE_STEP_RATIO, LOAD_STEPS, ULTIMATE_FACTOR

__all__ = ["date_header_text", "date_sentence_text", "percent_text"]


def num(value: Decimal) -> str:
    """数字的写法：不用科学计数法，保留原有小数位（“24.55”“5000”）。"""
    return format(value, "f")


@dataclass(frozen=True)
class PileInput:
    """一根桩：仪器文件 + 录入的内容。"""

    test: PileTest
    ra: Decimal  # 设计单桩竖向抗压承载力特征值 (kN)
    pile_type: str
    failed: bool = False  # 检测人员确认破坏
    ultimate: Decimal | None = None  # 破坏桩手动填写的极限承载力
    settlement: Decimal | None = None  # 破坏桩手动填写的相应沉降量


@dataclass(frozen=True)
class PileResult:
    pile_no: str
    length: Decimal
    diameter: Decimal
    pile_type: str
    ra: Decimal
    design_ultimate: Decimal  # 设计单桩竖向抗压极限承载力 = 2Ra
    step_load: Decimal  # 分级荷载
    max_load: Decimal  # 最大试验荷载
    max_settlement: Decimal  # 最大沉降量
    failed: bool
    ultimate: Decimal  # 单桩竖向抗压极限承载力（未破坏时为最大试验荷载，写作“≥”）
    settlement: Decimal  # 相应沉降量
    satisfied: bool  # 满足设计要求

    @property
    def ultimate_text(self) -> str:
        """结果表“单桩竖向抗压极限承载力”：未破坏“≥5000”，破坏“4500”。"""
        return num(self.ultimate) if self.failed else f"≥{num(self.ultimate)}"

    @property
    def design_text(self) -> str:
        """结果表“设计单桩竖向抗压极限承载力”：“≥5000”（沿用原报告写法）。"""
        return f"≥{num(self.design_ultimate)}"

    @property
    def remark(self) -> str:
        return "破坏" if self.failed else "未破坏"


def pile_result(p: PileInput) -> PileResult:
    t = p.test
    loading = t.loading
    if p.failed:
        if p.ultimate is not None and p.settlement is not None:
            ultimate, settlement = p.ultimate, p.settlement
        else:  # 破坏的前一级荷载及其累计沉降
            ultimate, settlement = loading[-2].load, loading[-2].settle_total
    else:
        ultimate, settlement = t.max_load, t.max_settlement
    design = p.ra * ULTIMATE_FACTOR
    return PileResult(
        pile_no=t.pile_no,
        length=t.length,
        diameter=t.diameter,
        pile_type=p.pile_type,
        ra=p.ra,
        design_ultimate=design,
        step_load=t.step_load,
        max_load=t.max_load,
        max_settlement=t.max_settlement,
        failed=p.failed,
        ultimate=ultimate,
        settlement=settlement,
        satisfied=(not p.failed) or ultimate >= design,
    )


# ---------------------------------------------------------------- 提示（只提示，不改数）


def possible_failure(test: PileTest, ra: Decimal | None) -> list[str]:
    """“可能破坏”的理由（§3.3），为空表示没有迹象。由检测人员逐根确认。"""
    reasons = []
    loading = test.loading
    if len(loading) >= 3:
        last, prev = loading[-1], loading[-2]
        if last.settle_step > prev.settle_step * FAILURE_STEP_RATIO and last.settle_total > FAILURE_SETTLEMENT_MM:
            reasons.append(
                f"最后一级本级沉降 {num(last.settle_step)}mm 大于前一级 {num(prev.settle_step)}mm 的 5 倍，"
                f"且累计沉降 {num(last.settle_total)}mm 超过 40mm（JGJ 106-2014 第 4.3.7 条第 1 款）"
            )
    if ra is not None and test.max_load < ra * ULTIMATE_FACTOR:
        reasons.append(f"最大试验荷载 {num(test.max_load)}kN 小于 2Ra = {num(ra * ULTIMATE_FACTOR)}kN（没有加载到设计要求）")
    return reasons


def pile_warnings(r: PileResult) -> list[str]:
    """录入的 Ra 与试验荷载的核对（§3.2），以及需要人工确认的情况。"""
    warnings = []
    if not r.failed:
        if r.max_load != r.design_ultimate:
            warnings.append(
                f"{r.pile_no}：最大试验荷载 {num(r.max_load)}kN，与录入的 Ra {num(r.ra)}kN 的 2 倍 "
                f"{num(r.design_ultimate)}kN 不一致，请核对"
            )
        if r.step_load * LOAD_STEPS != r.design_ultimate:
            warnings.append(
                f"{r.pile_no}：分级荷载 {num(r.step_load)}kN，不是 2Ra = {num(r.design_ultimate)}kN 的 1/10"
                f"（{num(r.design_ultimate / LOAD_STEPS)}kN），请核对（JGJ 106-2014 第 4.3.3 条）"
            )
    elif r.satisfied:
        warnings.append(
            f"{r.pile_no}：已标为破坏，但极限承载力 {num(r.ultimate)}kN 不小于 2Ra = {num(r.design_ultimate)}kN，"
            "报告暂写“满足设计要求”。这种情况的写法待确认，请核对"
        )
    return warnings


# ---------------------------------------------------------------- 检测仪器（用户 2026-12-03 确定）


def _with_spec(name: str, spec: str) -> str:
    return f"{name}（{spec}）" if spec else name


def instrument_lines(dial_gauges: Iterable, jack_sets: Iterable, fixed: str) -> list[str]:
    """首页“检测仪器”各行：同规格的百分表合并为一行，编号用“、”连接（按勾选顺序）；
    千斤顶及压力表每套一行；最后是固定文字（多行时每行一行）。

    dial_gauges 的元素有 spec、serial；jack_sets 的元素有 jack_spec、jack_serial、gauge_spec、gauge_serial。
    """
    lines = []
    by_spec: dict[str, list[str]] = {}
    for g in dial_gauges:
        by_spec.setdefault(g.spec, []).append(g.serial)
    for spec, serials in by_spec.items():
        lines.append(f"{_with_spec('百分表', spec)}：{'、'.join(serials)}")
    for j in jack_sets:
        serials = "、".join(s for s in (j.jack_serial, j.gauge_serial) if s)
        lines.append(f"{_with_spec('千斤顶', j.jack_spec)}及{_with_spec('压力表', j.gauge_spec)}：{serials}")
    lines += [line.strip() for line in (fixed or "").splitlines() if line.strip()]
    return lines


# ---------------------------------------------------------------- 统计与段落


@dataclass(frozen=True)
class Statistics:
    tested: int  # 检测根数 n
    total: int  # 施工总根数 N
    ratio: Decimal  # 抽检比例（全精度）


def statistics(results: list[PileResult], total: int) -> Statistics:
    if not results or total <= 0:
        raise ValueError("没有桩数据或施工总根数不对，无法统计")
    return Statistics(len(results), total, percent(len(results), total))


def pile_list(results: Iterable[PileResult]) -> str:
    """“76#、115#、255#”。"""
    return "、".join(r.pile_no for r in results)


def _values(values: Iterable[Decimal], unit: str) -> str:
    """所有桩相同时写一个值；不同时按桩号顺序去重，用“、”连接（同低应变）。"""
    return "、".join(f"{num(v)}{unit}" for v in distinct(values))


@dataclass(frozen=True)
class RaGroup:
    ra: Decimal
    piles: list[PileResult]

    @property
    def pile_types(self) -> str:
        return "、".join(distinct(r.pile_type for r in self.piles))


def ra_groups(results: list[PileResult]) -> list[RaGroup]:
    """按 Ra 分组，组的顺序按桩号顺序第一次出现（§4）。"""
    groups: list[RaGroup] = []
    for r in results:
        for g in groups:
            if g.ra == r.ra:
                g.piles.append(r)
                break
        else:
            groups.append(RaGroup(r.ra, [r]))
    return groups


@dataclass(frozen=True)
class Paragraphs:
    overview_parties: str  # 一、工程概况第 1 段
    overview_piles: str  # 第 2 段
    overview_commission: str  # 第 3 段
    conclusion_summary: str  # 首页检测结论第 1 段
    conclusion_summary_result: str  # 首页检测结论第 2 段
    conclusion_final: str  # 十、试验结论第 1 段
    conclusion_final_result: str  # 十、试验结论第 2 段
    results: list[str] = field(default_factory=list)  # 九、检测结果，每根桩一段


def _conclusion_head(project_name: str, designer: str, groups: list[RaGroup]) -> str:
    parts = []
    for i, g in enumerate(groups):
        prefix = "设计单桩竖向抗压承载力特征值" if i == 0 else ""
        parts.append(f"{prefix}Ra≥{num(g.ra)}kN的{len(g.piles)}根工程桩（{g.pile_types}，桩号{pile_list(g.piles)}）")
    return f"{project_name}，{designer}" + "、".join(parts) + "经检测："


def _conclusion_result(groups: list[RaGroup], final: bool) -> str:
    """每组未破坏（满足）的桩一句，句间分号、最后一句句号；破坏不满足的桩各自单独一句（§4）。"""
    sentences = []
    for g in groups:
        ok = [r for r in g.piles if r.satisfied and not r.failed]
        if ok:
            each = "均" if len(ok) > 1 else ""
            s = f"{pile_list(ok)}工程桩单桩竖向抗压极限承载力{each}≥{num(g.ra * ULTIMATE_FACTOR)}kN"
            if final:
                s += f"，单桩竖向抗压承载力特征值Ra{each}≥{num(g.ra)}kN"
            sentences.append(s + "，满足设计要求")
    text = "；".join(sentences) + ("。" if sentences else "")
    for g in groups:
        for r in g.piles:
            if r.failed:
                verdict = "满足设计要求" if r.satisfied else "不满足设计要求"
                text += f"{r.pile_no}工程桩单桩竖向抗压极限承载力为{num(r.ultimate)}kN，{verdict}。"
    return text


def result_sentence(i: int, r: PileResult, last: bool) -> str:
    """九、检测结果每根桩一段（§4）；最后一段句号。"""
    end = "。" if last else "；"
    return (
        f"{i}、{r.pile_no}工程桩设计单桩竖向抗压极限承载力≥{num(r.design_ultimate)}kN，分级荷载取{num(r.step_load)}kN，"
        f"加载至{num(r.max_load)}kN，沉降量为{num(r.max_settlement)}mm，{r.remark}，停止加载{end}"
    )


def paragraphs(
    *,
    results: list[PileResult],
    total: int,
    project_name: str,
    project_address: str,
    client: str,
    company: str,
    participants: dict[str, str],  # {"owner": …, "designer": …, "supervisor": …, "contractor": …}，未填写的为“/”
    dates: list[date],
) -> Paragraphs:
    stats = statistics(results, total)
    groups = ra_groups(results)
    types = "、".join(distinct(r.pile_type for r in results))
    parties = (
        f"该工程位于{project_address}，由{participants['owner']}建设；{participants['designer']}设计；"
        f"{participants['supervisor']}监理；{participants['contractor']}施工。"
    )
    pile_text = (
        f"本工程受检桩桩型为{types}，设计桩径为{_values((r.diameter for r in results), 'mm')}，"
        f"设计桩长为{_values((r.length for r in results), 'm')}，"
        f"设计单桩竖向抗压承载力特征值Ra为{_values((r.ra for r in results), 'kN')}。"
    )
    commission = (
        f"受{client}委托，{company}于{date_sentence_text(dates)}对{project_name}{stats.tested}根工程桩"
        f"（{types}，桩号{pile_list(results)}）进行单桩竖向抗压静载试验。"
        f"该项目工程桩共施工{stats.total}根，抽检比例为{percent_text(stats.ratio)}。"
    )
    head = _conclusion_head(project_name, participants["designer"], groups)
    return Paragraphs(
        overview_parties=parties,
        overview_piles=pile_text,
        overview_commission=commission,
        conclusion_summary=head,
        conclusion_summary_result=_conclusion_result(groups, final=False),
        conclusion_final=head,
        conclusion_final_result=_conclusion_result(groups, final=True),
        results=[result_sentence(i, r, i == len(results)) for i, r in enumerate(results, start=1)],
    )
