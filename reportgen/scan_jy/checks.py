"""核对识别结果（docs/scan-to-jy.md §3）：找出可能认错或记错的格子，由人对照扫描件确认。

只提示、不改数。规则：
1. 平均值：手写的平均值应等于四块表读数的平均修约到 2 位小数（GB/T 8170 或四舍五入，两种都算对）。
   不放宽到 ±0.01：把 9 认成 8 正好差 0.01（用户样例中 9 写得像 P）。记录人手算差了 0.01 的，人确认后标 confirmed；
2. 读数时间：加载各级为 10、20、30、45、60、90、120 min，以后每 30 min；卸载各级 10、30、60 min；
   卸载至零后 10、30、60、90、120、150、180 min（与模板 .JY 中的读数间隔一致，JGJ 340-2015 第 4.3 节）；
3. 沉降方向：加载时同一块表、平均值都不应减小，卸载时不应增大（含与上一级最后一次读数比较）；
4. 荷载分级：第一级 = 分级荷载 × 2，以后等量递增；卸载每级 = 分级荷载 × 2，最后为 0（JGJ 340-2015 第 4.3.2 条）；
5. 有看不清（null）的格子。

人对照扫描件确认过的行（"confirmed": true）不再提示平均值和沉降方向的问题。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from reportgen.common.rounding import round_to

from .transcript import Stage, Transcript

LOADING_TIMES = (10, 20, 30, 45, 60, 90, 120)  # 以后每 30 min
UNLOADING_TIMES = (10, 30, 60)
FINAL_TIMES = (10, 30, 60, 90, 120, 150, 180)


@dataclass(frozen=True)
class Issue:
    stage: int  # 第几级（1 起）
    load: int
    time: int | None
    message: str

    def __str__(self) -> str:
        where = f"第 {self.stage} 级 {self.load}kN" + (f" {self.time}min" if self.time is not None else "")
        return f"{where}：{self.message}"


def mean(values: list[Decimal]) -> Decimal:
    return round_to(sum(values) / len(values), 2)


def acceptable_averages(values: list[Decimal]) -> set[Decimal]:
    """手写平均值可以是 GB/T 8170 修约（四舍六入五成双）或四舍五入的结果。"""
    m = sum(values) / len(values)
    return {round_to(m, 2), m.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)}


def expected_times(stage: Stage, is_last: bool, count: int) -> list[int]:
    if stage.loading:
        times = list(LOADING_TIMES)
        while len(times) < count:
            times.append(times[-1] + 30)
        return times
    return list(FINAL_TIMES if is_last else UNLOADING_TIMES)


def check(t: Transcript) -> list[Issue]:
    issues: list[Issue] = []
    stages = t.stages
    previous_gauges: list[Decimal | None] | None = None
    previous_avg: Decimal | None = Decimal(0)
    for i, s in enumerate(stages, start=1):
        is_last = i == len(stages)
        times = [r.time for r in s.readings]
        want = expected_times(s, is_last, len(times))
        if times != want[:len(times)] or (not s.loading and len(times) != len(want)):
            issues.append(Issue(i, s.load, None, f"读数时间 {times} 与规定的 {want} 不一致"))
        for r in s.readings:
            here = lambda msg: Issue(i, s.load, r.time, msg)  # noqa: E731
            if r.avg is None or any(g is None for g in r.gauges):
                issues.append(here("有看不清的格子" + (f"（{r.note}）" if r.note else "")))
            gauges = [g for g in r.gauges if g is not None]
            if r.avg is not None and len(gauges) == len(r.gauges) and gauges and not r.confirmed:
                m = mean(gauges)
                if r.avg not in acceptable_averages(gauges):
                    issues.append(here(f"四块表 {', '.join(str(g) for g in gauges)} 的平均为 {m}，与手写的平均值 {r.avg} 不符"))
            # 沉降方向：加载不减、卸载不增
            sign = 1 if s.loading else -1
            if not r.confirmed and previous_avg is not None and r.avg is not None and (r.avg - previous_avg) * sign < 0:
                verb = "减小" if s.loading else "增大"
                issues.append(here(f"平均值 {r.avg} 比上一次 {previous_avg} {verb}了"))
            if not r.confirmed and previous_gauges is not None and len(previous_gauges) == len(r.gauges):
                for k, (a, b) in enumerate(zip(previous_gauges, r.gauges), start=1):
                    if a is not None and b is not None and (b - a) * sign < 0:
                        issues.append(here(f"{k}号表 {b} 比上一次 {a} {'减小' if s.loading else '增大'}了"))
            previous_gauges = r.gauges
            if r.avg is not None:
                previous_avg = r.avg
    issues += _check_loads(stages)
    return issues


def _check_loads(stages: list[Stage]) -> list[Issue]:
    issues = []
    loading = [s for s in stages if s.loading]
    if len(loading) >= 2:
        step = loading[1].load - loading[0].load
        if loading[0].load != step * 2:
            issues.append(Issue(1, loading[0].load, None, f"第一级荷载 {loading[0].load} 不是分级荷载 {step} 的 2 倍"))
        for k, (a, b) in enumerate(zip(loading, loading[1:]), start=2):
            if b.load - a.load != step:
                issues.append(Issue(k, b.load, None, f"与上一级相差 {b.load - a.load}，不是分级荷载 {step}"))
        previous = loading[-1].load
        for k, s in enumerate(stages[len(loading):], start=len(loading) + 1):
            if previous - s.load != step * 2:
                issues.append(Issue(k, s.load, None, f"卸载 {previous - s.load}，不是分级荷载 {step} 的 2 倍"))
            previous = s.load
    if stages[-1].load != 0:
        issues.append(Issue(len(stages), stages[-1].load, None, "最后一级荷载应为 0（卸载至零）"))
    return issues
