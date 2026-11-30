"""数值修约。

计算全程使用 Decimal，避免浮点误差让"恰好为 5"的情况修约错误。
默认按 GB/T 8170 "四舍六入五成双"（等价于 ROUND_HALF_EVEN）；
也可以切换为常见的"四舍五入"（ROUND_HALF_UP，与 Excel 的 ROUND 一致）。
"""

from __future__ import annotations

from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal
from enum import Enum


class RoundingMode(Enum):
    GBT8170 = ROUND_HALF_EVEN  # 四舍六入五成双
    HALF_UP = ROUND_HALF_UP  # 四舍五入


def to_decimal(value: Decimal | int | float | str) -> Decimal:
    """把录入值转成 Decimal。float 先转成字符串，保留录入时的写法（0.1 -> Decimal('0.1')）。"""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, float):
        return Decimal(repr(value))
    return Decimal(value)


def round_to(value: Decimal, decimals: int, mode: RoundingMode = RoundingMode.GBT8170) -> Decimal:
    """修约到指定小数位，返回的 Decimal 保留末尾 0（0.0200 显示为 0.0200）。"""
    quantum = Decimal(1).scaleb(-decimals)
    return to_decimal(value).quantize(quantum, rounding=mode.value)
