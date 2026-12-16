"""浅层平板载荷试验：每个试验点的判定与报告文字（plate-load.md §3、§4）。

纯函数，不读写文件（design.md §7）。输入为仪器文件读出的各点数据和录入的 fak、是否破坏等，
输出每个点的结果和报告中各段落的文字；`report.py` 只把这些填进模板。

- 计算全程 Decimal；荷载、沉降照文件写法输出，不重新修约；
- 设计地基极限荷载 = 2fak（GB 50007-2011 第 C.0.4 条：最大加载量不应小于设计要求的两倍）；
- 未破坏：极限值写“≥最大荷载”，特征值写“≥fak”，相应沉降量 = 最大沉降量（原报告写法）；
- 破坏：极限荷载取破坏的前一级荷载（GB 50007-2011 第 C.0.7 条），可手动填写；特征值取极限荷载的一半
  （第 C.0.8 条第 2 款，用户 2026-12-08 确认）；
- 表1“最大加载值(kN)”= 最大荷载(kPa) × 压板面积(㎡)，不修约，去掉末尾多余的 0（用户 2026-12-08）；
- 七节“第N级”：N = 最大荷载 ÷ 分级荷载（第一级是两级一起加的，用户 2026-12-08）；
- 荷载单位：仪器文件有的是 kPa、有的是 kN（看汇总表表头）。kN 的文件，报告中“每级加载值”“最大加载荷载”“极限值”
  直接写 kN（用户 2026-12-16）；与 fak（kPa）比较时换算成 kPa = kN ÷ 压板面积。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from reportgen.common.rounding import round_to
from reportgen.report_types.pile_low_strain.calc import (  # 写法与低应变、静载相同
    date_header_text,
    date_sentence_text,
    distinct,
)
from reportgen.report_types.pile_static_load.calc import (
    instrument_lines,  # 首页“仪器设备”写法同静载（用户 2026-12-08）
)

from .readers import PlateTest
from .standards import (
    FAILURE_S_OVER_B,
    FAILURE_SETTLEMENT_MM,
    FAILURE_STEP_RATIO,
    LOAD_STEPS,
    ULTIMATE_FACTOR,
)

__all__ = ["date_header_text", "date_sentence_text", "instrument_lines"]


def num(value: Decimal) -> str:
    """数字的写法：不用科学计数法，保留原有小数位（“17.05”“360”）。"""
    return format(value, "f")


def plain(value: Decimal) -> str:
    """计算出来的数（乘积、一半）：去掉末尾多余的 0，不修约（“180.0” → “180”，“112.50” → “112.5”）。"""
    s = format(value, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s


KN = "kN"


def to_kpa(load: Decimal, unit: str, area: Decimal) -> Decimal:
    """荷载换算成 kPa：文件单位为 kN 时除以压板面积，kPa 时不变。"""
    return load / area if unit == KN else load


def plate_width_mm(area: Decimal) -> Decimal:
    """方形承压板的边长 b (mm) = √面积 × 1000（用户 2026-12-07：方形）。"""
    return area.sqrt() * 1000


@dataclass(frozen=True)
class PointInput:
    """一个试验点：仪器文件 + 录入的内容。"""

    test: PlateTest
    fak: Decimal  # 设计地基承载力特征值 (kPa)
    failed: bool = False  # 检测人员确认破坏
    ultimate: Decimal | None = None  # 破坏点手动填写的极限荷载（单位同仪器文件）
    settlement: Decimal | None = None  # 破坏点手动填写的相应沉降量 (mm)


@dataclass(frozen=True)
class PointResult:
    point_no: str
    area: Decimal  # 压板面积 (㎡)
    fak: Decimal
    design_ultimate: Decimal  # 设计地基极限荷载 = 2fak
    step_load: Decimal  # 分级荷载（单位见 unit）
    max_load: Decimal  # 最大荷载（单位见 unit）
    max_settlement: Decimal  # 最大荷载下的累计沉降 (mm)
    failed: bool
    ultimate: Decimal  # 地基承载力极限值（未破坏时为最大荷载，写作“≥”）
    settlement: Decimal  # 相应沉降量
    satisfied: bool  # 满足设计要求
    unit: str = "kPa"  # 荷载单位（仪器文件汇总表表头）：“kPa”或“kN”

    def kpa(self, load: Decimal) -> Decimal:
        return to_kpa(load, self.unit, self.area)

    @property
    def design_load(self) -> Decimal:
        """设计地基极限荷载，单位同仪器文件：kPa 时为 2fak，kN 时为 2fak × 压板面积。"""
        return self.design_ultimate * self.area if self.unit == KN else self.design_ultimate

    @property
    def level(self) -> Decimal:
        """七节“当加压至第N级”：N = 最大荷载 ÷ 分级荷载（360 ÷ 36 = 10）。"""
        return self.max_load / self.step_load

    @property
    def max_force_kn(self) -> Decimal:
        """表1“最大加载值(kN)”：kPa 的文件为最大荷载 × 压板面积（360 × 0.5 = 180）；kN 的文件就是最大荷载。"""
        return self.max_load if self.unit == KN else self.max_load * self.area

    @property
    def characteristic(self) -> Decimal:
        """地基承载力特征值：未破坏为 fak（写作“≥”）；破坏为极限荷载（破坏前一级荷载）的一半
        （用户 2026-12-08 确认；GB 50007-2011 第 C.0.8 条第 2 款）。"""
        if not self.failed:
            return self.fak
        half = self.kpa(self.ultimate) / 2
        return round_to(half, 0) if self.unit == KN else half  # kN 换算后可能除不尽：GB/T 8170 修约到整数（待确认）

    @property
    def ultimate_text(self) -> str:
        """表1“实测极限承载力”：未破坏“≥360”，破坏“324”。"""
        return num(self.ultimate) if self.failed else f"≥{num(self.ultimate)}"

    @property
    def characteristic_text(self) -> str:
        """表1“承载力特征值”：未破坏“≥180”，破坏“162”。"""
        return plain(self.characteristic) if self.failed else f"≥{num(self.fak)}"


def point_result(p: PointInput) -> PointResult:
    t = p.test
    loading = t.loading
    if p.failed:
        if p.ultimate is not None and p.settlement is not None:
            ultimate, settlement = p.ultimate, p.settlement
        else:  # 破坏的前一级荷载及其累计沉降（GB 50007-2011 第 C.0.7 条）
            ultimate, settlement = loading[-2].load, loading[-2].settle_total
    else:
        ultimate, settlement = t.max_load, t.max_settlement
    design = p.fak * ULTIMATE_FACTOR
    return PointResult(
        point_no=t.point_no,
        area=t.area,
        fak=p.fak,
        design_ultimate=design,
        step_load=t.step_load,
        max_load=t.max_load,
        max_settlement=t.max_settlement,
        failed=p.failed,
        ultimate=ultimate,
        settlement=settlement,
        satisfied=(not p.failed) or to_kpa(ultimate, t.load_unit, t.area) >= design,
        unit=t.load_unit,
    )


# ---------------------------------------------------------------- 提示（只提示，不改数）


def possible_failure(test: PlateTest, fak: Decimal | None) -> list[str]:
    """“可能破坏”的理由，为空表示没有迹象。由检测人员逐点确认（同静载）。
    依据原报告五节第（7）条终止加载条件（JGJ 340-2015）。"""
    reasons = []
    loading = test.loading
    if len(loading) >= 3:
        last, prev = loading[-1], loading[-2]
        if prev.settle_step > 0 and last.settle_step > prev.settle_step * FAILURE_STEP_RATIO:
            reasons.append(f"最后一级本级沉降 {num(last.settle_step)}mm 大于前一级 {num(prev.settle_step)}mm 的 5 倍")
    if test.area > 0:
        b = plate_width_mm(test.area)
        if test.max_settlement >= b * FAILURE_S_OVER_B:
            reasons.append(f"累计沉降 {num(test.max_settlement)}mm 已达到承压板边宽 {plain(b.quantize(Decimal(1)))}mm 的 6%")
    if test.max_settlement >= FAILURE_SETTLEMENT_MM:
        reasons.append(f"累计沉降 {num(test.max_settlement)}mm 已达到 150mm")
    if fak is not None and to_kpa(test.max_load, test.load_unit, test.area) < fak * ULTIMATE_FACTOR:
        reasons.append(f"最大荷载 {_load_text(test.max_load, test.load_unit, test.area)} 小于 2fak = "
                       f"{plain(fak * ULTIMATE_FACTOR)}kPa（没有加载到设计要求）")
    return reasons


def _load_text(load: Decimal, unit: str, area: Decimal) -> str:
    """提示中的荷载：“360kPa”；kN 时附换算值“200kN（÷1.000㎡ = 200kPa）”。"""
    if unit != KN:
        return f"{num(load)}kPa"
    return f"{num(load)}kN（÷{num(area)}㎡ = {plain(round_to(load / area, 2))}kPa）"


def point_warnings(r: PointResult) -> list[str]:
    """录入的 fak 与试验荷载的核对（换算成 kPa 比较），以及需要人工确认的情况。"""
    warnings = []
    if not r.failed:
        if r.kpa(r.max_load) != r.design_ultimate:
            warnings.append(
                f"{r.point_no}：最大荷载 {_load_text(r.max_load, r.unit, r.area)}，与录入的 fak {num(r.fak)}kPa 的 2 倍 "
                f"{plain(r.design_ultimate)}kPa 不一致，请核对"
            )
        if r.kpa(r.step_load) * LOAD_STEPS != r.design_ultimate:
            warnings.append(
                f"{r.point_no}：分级荷载 {_load_text(r.step_load, r.unit, r.area)}，不是 2fak = {plain(r.design_ultimate)}kPa 的 1/10"
                f"（{plain(r.design_ultimate / LOAD_STEPS)}kPa），请核对（原报告五节：试验荷载分10级加载）"
            )
    elif r.satisfied:
        warnings.append(
            f"{r.point_no}：已标为破坏，但极限荷载 {_load_text(r.ultimate, r.unit, r.area)} 不小于 2fak = "
            f"{plain(r.design_ultimate)}kPa，报告暂写“满足设计要求”，请核对"
        )
    return warnings


# ---------------------------------------------------------------- 六、检测仪器表


@dataclass(frozen=True)
class InstrumentRow:
    name: str
    spec: str
    serial: str


def instrument_rows(dial_gauges: Iterable, jack_sets: Iterable) -> list[InstrumentRow]:
    """六节检测仪器表：千斤顶及压力表每套一行，规格写两项（用户 2026-12-08）；同规格的大量程百分表合并一行，
    编号用“、”连接（按勾选顺序）。"""
    rows = []
    for j in jack_sets:
        spec = "、".join(s for s in (j.jack_spec and f"千斤顶{j.jack_spec}", j.gauge_spec and f"压力表{j.gauge_spec}") if s)
        rows.append(InstrumentRow("千斤顶及压力表", spec or "/", j.serial))
    by_spec: dict[str, list[str]] = {}
    for g in dial_gauges:
        by_spec.setdefault(g.spec, []).append(g.serial)
    for spec, serials in by_spec.items():
        rows.append(InstrumentRow("大量程百分表", spec or "/", "、".join(serials)))
    return rows


# ---------------------------------------------------------------- 段落


def point_list(results: Iterable[PointResult]) -> str:
    """“2-F轴、11-12-A轴”。"""
    return "、".join(r.point_no for r in results)


def _values(values: Iterable[Decimal], unit: str) -> str:
    """所有点相同时写一个值；不同时按点的顺序去重，用“、”连接。"""
    return "、".join(f"{num(v)}{unit}" for v in distinct(values))


@dataclass(frozen=True)
class FakGroup:
    fak: Decimal
    points: list[PointResult]


def fak_groups(results: list[PointResult]) -> list[FakGroup]:
    """按 fak 分组，组的顺序按点的顺序第一次出现（同静载按 Ra 分组）。"""
    groups: list[FakGroup] = []
    for r in results:
        for g in groups:
            if g.fak == r.fak:
                g.points.append(r)
                break
        else:
            groups.append(FakGroup(r.fak, [r]))
    return groups


@dataclass(frozen=True)
class Paragraphs:
    conclusion_summary: str  # 首页检验检测结论第 1 段
    conclusion_result: str  # 第 2 段
    overview_parties: str  # 一、工程概况第 1 段
    overview_commission: str  # 第 2 段
    process_intro: str  # 七、检测过程第 1 段
    process: list[str] = field(default_factory=list)  # 七节逐点一段


def _design_text(groups: list[FakGroup], total: int) -> str:
    """结论第 1 段中的设计值：一组“设计地基承载力特征值≥180kPa”；多组“设计地基承载力特征值：a、b试验点≥180kPa，c试验点≥200kPa”。"""
    if len(groups) == 1:
        return f"设计地基承载力特征值≥{num(groups[0].fak)}kPa"
    return "设计地基承载力特征值：" + "，".join(f"{point_list(g.points)}试验点≥{num(g.fak)}kPa" for g in groups)


def _conclusion_result(groups: list[FakGroup], total: int) -> str:
    """每组未破坏（满足）的点一句；破坏的点各自一句；句间分号，最后“见表1。”（用户 2026-12-08 同意按静载的做法）。"""
    sentences = []
    for g in groups:
        ok = [r for r in g.points if not r.failed]
        if ok:
            who = f"{len(ok)}个试验点" if len(ok) == total else f"{point_list(ok)}试验点"
            limit = "、".join(f"{plain(v)}{ok[0].unit}" for v in distinct(r.design_load for r in ok))
            sentences.append(f"{who}的地基承载力极限值≥{limit}，"
                             f"地基承载力特征值≥{num(g.fak)}kPa，满足设计要求")
    for g in groups:
        for r in g.points:
            if r.failed:
                verdict = "满足设计要求" if r.satisfied else "不满足设计要求"
                sentences.append(f"{r.point_no}试验点的地基承载力极限值为{num(r.ultimate)}{r.unit}，"
                                 f"地基承载力特征值为{plain(r.characteristic)}kPa，{verdict}")
    return "经试验分析后得出" + "；".join(sentences) + "，见表1。"


def process_sentence(r: PointResult, last: bool) -> str:
    """七、检测过程逐点一段，按原报告写法（用户 2026-12-08）；最后一段句号，其余分号。
    破坏点没有加载到设计要求、沉降也没有稳定，去掉“已加载至设计要求最大试验荷载，且承压板沉降量达到相对稳定标准，”一句，其余相同。"""
    end = "。" if last else "；"
    u = r.unit
    head = (f"{r.point_no}试验点：设计地基极限荷载为{plain(r.design_load)}{u}；当加压至第{plain(r.level)}级"
            f"{num(r.max_load)}{u}荷载时，累计沉降量为{num(r.max_settlement)}mm，")
    if not r.failed:
        return head + f"已加载至设计要求最大试验荷载，且承压板沉降量达到相对稳定标准，达到规范终止试验条件终止试验{end}"
    return head + f"达到规范终止试验条件终止试验{end}"


def paragraphs(
    *,
    results: list[PointResult],
    project_name: str,
    project_address: str,
    client: str,
    participants: dict[str, str],  # {"owner": …, "designer": …, "supervisor": …, "contractor": …}，未填写的为“/”
    dates: list[date],
) -> Paragraphs:
    if not results:
        raise ValueError("没有试验点数据")
    n = len(results)
    groups = fak_groups(results)
    points = point_list(results)
    areas = "、".join(f"{num(a)}㎡" for a in distinct(r.area for r in results))
    unit = results[0].unit  # 同一份报告各点的单位相同（models.validate 检查）
    summary = (f"本次对{project_name}的{n}个试验点（{points}），{_design_text(groups, n)}，"
               f"进行了浅层平板载荷试验，承压板采用面积为{areas}的刚性压板。")
    parties = (f"本项目为{project_name}，位于{project_address}。建设单位为{participants['owner']}，"
               f"设计单位为{participants['designer']}，施工单位为{participants['contractor']}，"
               f"监理单位为{participants['supervisor']}。")
    commission = (f"受{client}的委托，依据相关检测试验规范以及设计图纸要求，跟随工程进度，我公司于{date_sentence_text(dates)}"
                  f"对该项目的{n}个试验点（{points}）进行浅层平板载荷试验。")
    intro = (f"根据设计、规范及甲方要求：拟定本次{project_name}共测试{n}个试验点（{points}），承压板采用面积为{areas}的刚性压板，"
             f"按现行技术规范、规程对地基载荷试验加载分级的规定，每点、每级加载值为{_values((r.step_load for r in results), unit)}，"
             f"最大加载荷载为{_values((r.max_load for r in results), unit)}。")
    return Paragraphs(
        conclusion_summary=summary,
        conclusion_result=_conclusion_result(groups, n),
        overview_parties=parties,
        overview_commission=commission,
        process_intro=intro,
        process=[process_sentence(r, i == n - 1) for i, r in enumerate(results)],
    )
