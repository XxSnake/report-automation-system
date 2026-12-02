"""基桩静载试验（单桩竖向抗压，工程桩验收）：规范常量。

依据《建筑基桩检测技术规范》JGJ 106-2014 第 4 章：
- 第 4.1.3 条：工程桩验收检测的加载量不应小于设计要求的单桩承载力特征值的 2.0 倍（ULTIMATE_FACTOR）；
- 第 4.3.3 条：分级荷载宜为最大加载值或预估极限承载力的 1/10（LOAD_STEPS），第一级加载量可取分级荷载的 2 倍
  （FIRST_STEP_FACTOR）；每级卸载量宜取加载时分级荷载的 2 倍（UNLOAD_STEP_FACTOR）；
- 第 4.3.7 条第 1 款：某级荷载作用下桩顶沉降量大于前一级的 5 倍，且桩顶总沉降量超过 40mm，可终止加载
  （FAILURE_STEP_RATIO、FAILURE_SETTLEMENT_MM，用于提示“可能破坏”）；
- 第 4.4.2 条：单桩竖向抗压极限承载力的确定（第 5 款：不满足第 1～4 款时取最大加载值）。
"""

from __future__ import annotations

from decimal import Decimal

STANDARD = "JGJ 106-2014"  # 统一写法（pile-static-load.md §6 第 2 条）
STANDARD_TITLE = "《建筑基桩检测技术规范》"
DESIGN_STANDARD = "GB 50007-2011"

ULTIMATE_FACTOR = Decimal(2)  # 设计单桩竖向抗压极限承载力 = 2Ra（第 4.1.3 条）
LOAD_STEPS = Decimal(10)  # 分级荷载 = 最大加载值 / 10（第 4.3.3 条）
FIRST_STEP_FACTOR = Decimal(2)  # 第一级荷载 = 分级荷载 × 2（第 4.3.3 条）
UNLOAD_STEP_FACTOR = Decimal(2)  # 每级卸载量 = 分级荷载 × 2（第 4.3.3 条）

FAILURE_STEP_RATIO = Decimal(5)  # 本级沉降 > 前一级本级沉降 × 5（第 4.3.7 条第 1 款）
FAILURE_SETTLEMENT_MM = Decimal(40)  # 且累计沉降 > 40mm（第 4.3.7 条第 1 款）

REBOUND_RATE_DECIMALS = 2  # 回弹率修约到 2 位小数（GB/T 8170），与仪器文件末行一致
PERCENT_DECIMALS = 2  # 抽检比例修约到 2 位小数（同低应变）
