"""浅层平板载荷试验：规范常量（plate-load.md §3）。

依据《建筑地基基础设计规范》GB 50007-2011 附录 C（浅层平板载荷试验要点）和
《建筑地基检测技术规范》JGJ 340-2015 第 4 章（土（岩）地基载荷试验），报告两者都引用（用户 2026-12-07）：
- GB 50007-2011 第 C.0.4 条：最大加载量不应小于设计要求的两倍（ULTIMATE_FACTOR）；
- 加卸载分级：仪器文件中第一级为分级荷载的 2 倍（FIRST_STEP_FACTOR），每级卸载为分级荷载的 2 倍（UNLOAD_STEP_FACTOR），
  与静载（JGJ 106-2014 第 4.3.3 条）相同；JGJ 340-2015 中对应的条文号待对照规范原文核对（plate-load.md §7）；
- GB 50007-2011 第 C.0.6 条第 4 款：沉降量与承压板宽度之比 s/b ≥ 0.06 可终止加载（FAILURE_S_OVER_B，用于提示“可能破坏”）。
"""

from __future__ import annotations

from decimal import Decimal

STANDARD = "GB 50007-2011"
STANDARD_TITLE = "《建筑地基基础设计规范》"
TEST_STANDARD = "JGJ 340-2015"
TEST_STANDARD_TITLE = "《建筑地基检测技术规范》"

ULTIMATE_FACTOR = Decimal(2)  # 最大加载量 = 2fak（GB 50007-2011 第 C.0.4 条）
FIRST_STEP_FACTOR = Decimal(2)  # 第一级荷载 = 分级荷载 × 2
UNLOAD_STEP_FACTOR = Decimal(2)  # 每级卸载量 = 分级荷载 × 2
FAILURE_S_OVER_B = Decimal("0.06")  # s/b ≥ 0.06（GB 50007-2011 第 C.0.6 条第 4 款）

REBOUND_RATE_DECIMALS = 2  # 回弹率修约到 2 位小数（GB/T 8170），与仪器文件末行一致
