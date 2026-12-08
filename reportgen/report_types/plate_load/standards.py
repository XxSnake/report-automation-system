"""浅层平板载荷试验：规范常量（plate-load.md §3）。

依据《建筑地基基础设计规范》GB 50007-2011 附录 C（浅层平板载荷试验要点）和
《建筑地基检测技术规范》JGJ 340-2015 第 4 章（土（岩）地基载荷试验），报告只引用 JGJ 340-2015（用户 2026-12-08），GB 50007-2011 作参考：
- GB 50007-2011 第 C.0.4 条：最大加载量不应小于设计要求的两倍（ULTIMATE_FACTOR）；
- JGJ 340-2015 第 4.3.2 条（用户 2026-12-07 给出条文号）：分级加载，第一级为分级荷载的 2 倍（FIRST_STEP_FACTOR），
  每级卸载为分级荷载的 2 倍（UNLOAD_STEP_FACTOR）；
- 终止加载条件（原报告五节第（7）条，JGJ 340-2015；用于提示“可能破坏”，由检测人员确认）：
  本级沉降大于前级的 5 倍（FAILURE_STEP_RATIO）；累计沉降 ≥ 承压板边宽的 6%（FAILURE_S_OVER_B，
  同 GB 50007-2011 第 C.0.6 条第 4 款）或 ≥ 150mm（FAILURE_SETTLEMENT_MM）；
- 原报告五节第（2）条：试验荷载分 10 级加载（LOAD_STEPS，用于核对分级荷载 = 2fak ÷ 10）。
"""

from __future__ import annotations

from decimal import Decimal

STANDARD = "JGJ 340-2015"  # 报告只引用这一本（用户 2026-12-08）
STANDARD_TITLE = "《建筑地基检测技术规范》"

ULTIMATE_FACTOR = Decimal(2)  # 最大加载量 = 2fak（GB 50007-2011 第 C.0.4 条）
FIRST_STEP_FACTOR = Decimal(2)  # 第一级荷载 = 分级荷载 × 2（JGJ 340-2015 第 4.3.2 条）
UNLOAD_STEP_FACTOR = Decimal(2)  # 每级卸载量 = 分级荷载 × 2（JGJ 340-2015 第 4.3.2 条）
FAILURE_S_OVER_B = Decimal("0.06")  # s/b ≥ 0.06（JGJ 340-2015，GB 50007-2011 第 C.0.6 条第 4 款）
FAILURE_STEP_RATIO = Decimal(5)  # 本级沉降 > 前级本级沉降 × 5
FAILURE_SETTLEMENT_MM = Decimal(150)  # 累计沉降 ≥ 150mm
LOAD_STEPS = Decimal(10)  # 试验荷载分 10 级加载：分级荷载 = 最大加载量 / 10

REBOUND_RATE_DECIMALS = 2  # 回弹率修约到 2 位小数（GB/T 8170），与仪器文件末行一致
