"""房间与布点：按房间使用面积确定检测点数，并展开为带编号的测点。"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from decimal import Decimal

from reportgen.common.rounding import to_decimal


def points_for_area(area_m2: Decimal | int | float | str) -> int:
    """按房间使用面积确定检测点数。

    - 面积 < 50㎡：1 点
    - 50㎡ ≤ 面积 < 100㎡：2 点
    - 100㎡ ≤ 面积 < 500㎡：3 点
    - 500㎡ ≤ 面积 < 1000㎡：5 点
    - 面积 ≥ 1000㎡：超过 1000㎡ 的部分每增加 1000㎡ 增设 1 点，不足 1000㎡ 按 1000㎡ 计
      （即 1000㎡ 为 5 点，1000.1～2000㎡ 为 6 点，以此类推）。
      ≥1000㎡ 的房间点数由检测人员手动设置（Room.points_override），这里的结果只作参考提示。
    """
    area = to_decimal(area_m2)
    if area <= 0:
        raise ValueError(f"房间面积必须大于 0，当前为 {area}")
    if area < 50:
        return 1
    if area < 100:
        return 2
    if area < 500:
        return 3
    if area < 1000:
        return 5
    return 5 + math.ceil((area - 1000) / 1000)


MANUAL_POINTS_AREA = 1000  # 面积达到该值（㎡）的房间，点数由检测人员手动设置
MANUAL_BAND = "ge1000"
MANUAL_POINTS_RULE = "1000㎡ 为 5 点，超过部分每增加 1000㎡ 增设 1 点，不足 1000㎡ 按 1000㎡ 计"
# 各面积档的点数（与 points_for_area 一致）；≥1000㎡ 档手动设置
BAND_POINTS = {"lt50": 1, "50-100": 2, "100-500": 3, "500-1000": 5}


@dataclass
class Room:
    name: str
    # 使用面积所在的面积档（AREA_BANDS 的键，如 "500-1000"）。只需选档，不录具体面积（用户 2026-12-01 要求）
    area_band: str | None = None
    points_override: int | None = None  # 需要时手动调整点数，平时为 None
    # 本房间各测点的原始读数：键为检测项目 key，值按本房间测点顺序排列，个数应等于 point_count。
    # 读数跟着房间走，调整房间顺序或删除房间时不会错位到别的房间（indoor-air.md §8）。
    # 氡为实测浓度，甲醛、氨为吸光度 A，苯系物、TVOC 为色谱工作站给出的组分量（μg）。
    # 只录入了一部分时，未录入的测点为 None（可以保存，校验不通过）。
    readings: dict[str, list[Decimal | None]] = field(default_factory=dict)

    @property
    def point_count(self) -> int:
        """点数：手动设置的优先；否则按面积档；≥1000㎡ 档必须手动设置（用户确认，indoor-air.md §2）。"""
        if self.points_override is not None:
            if self.points_override < 1:
                raise ValueError(f"{self.name}：点数至少为 1")
            return self.points_override
        if self.area_band is None:
            raise ValueError(f"{self.name}：未选择面积档")
        if self.area_band not in BAND_POINTS and self.area_band != MANUAL_BAND:
            raise ValueError(f"{self.name}：未知的面积档“{self.area_band}”")
        if self.area_band == MANUAL_BAND:
            raise ValueError(f"{self.name}：使用面积≥{MANUAL_POINTS_AREA}㎡，请手动设置点数（{MANUAL_POINTS_RULE}）")
        return BAND_POINTS[self.area_band]


@dataclass(frozen=True)
class SamplePoint:
    number: int  # 测点编号，从 1 开始连续编号
    room_index: int  # 所属房间在列表中的位置
    label: str  # 采样房间，如“一层教师餐厅1号点”；单点房间直接用房间名


def expand_points(rooms: list[Room]) -> list[SamplePoint]:
    points: list[SamplePoint] = []
    for room_index, room in enumerate(rooms):
        count = room.point_count
        for i in range(1, count + 1):
            label = room.name if count == 1 else f"{room.name}{i}号点"
            points.append(SamplePoint(len(points) + 1, room_index, label))
    return points


# ---------------------------------------------------------------- 抽样数量统计（报告"抽样数量"表）

# 房间面积档：(键, 报告中的写法, 下限（含）, 上限（不含），None 表示无上限)，与 points_for_area 的分档一致
AREA_BANDS: tuple[tuple[str, str, int, int | None], ...] = (
    ("lt50", "＜50㎡", 0, 50),
    ("50-100", "50～100㎡", 50, 100),
    ("100-500", "100～500㎡", 100, 500),
    ("500-1000", "500～1000㎡", 500, 1000),
    ("ge1000", "≥1000㎡", 1000, None),
)
AREA_BAND_KEYS: tuple[str, ...] = tuple(b[0] for b in AREA_BANDS)
# 抽样数量表默认勾选的面积档（用户确认）：每个项目勾选要列出的档位，没有房间的档填"/"
DEFAULT_SAMPLING_BANDS: tuple[str, ...] = ("lt50", "50-100", "100-500")


@dataclass(frozen=True)
class BandCount:
    """一个面积档的抽样数量。"""

    key: str  # 面积档的键，如 "lt50"
    label: str  # 报告中的写法，如"＜50㎡"
    rooms: int  # 抽检自然间数；为 0 时报告中填"/"
    points_per_room: tuple[int, ...]  # 该档房间的设置点数（去重、升序）；≥1000㎡ 或手动调整点数时可能有多个
    points: int  # 小计点数


def area_band(area_m2: Decimal | int | float | str) -> str:
    """房间面积所在的面积档（AREA_BANDS 的键）。"""
    area = to_decimal(area_m2)
    if area <= 0:
        raise ValueError(f"房间面积必须大于 0，当前为 {area}")
    for key, _, low, high in AREA_BANDS:
        if area >= low and (high is None or area < high):
            return key
    raise ValueError(f"房间面积必须大于 0，当前为 {area}")


_BAND_ALIASES = {
    "lt50": ("<50", "＜50", "小于50", "50以下"),
    "50-100": ("50-100", "50～100", "50~100", "50—100", "50至100"),
    "100-500": ("100-500", "100～500", "100~500", "100—500", "100至500"),
    "500-1000": ("500-1000", "500～1000", "500~1000", "500—1000", "500至1000"),
    "ge1000": ("≥1000", ">=1000", "＞1000", ">1000", "1000以上", "大于1000"),
}


def parse_area_band(text: str) -> str | None:
    """面积档的文字写法（如"500～1000㎡""＜50"、键名"500-1000"）或具体面积数字 → 面积档的键。
    空文字返回 None；认不出时抛出 ValueError。"""
    s = text.strip().replace(" ", "").replace("㎡", "").replace("m²", "").replace("m2", "").replace("平方米", "")
    if not s:
        return None
    if s in AREA_BAND_KEYS:
        return s
    for key, aliases in _BAND_ALIASES.items():
        if s in aliases:
            return key
    try:
        return area_band(s)
    except (ArithmeticError, ValueError):
        raise ValueError(f"认不出面积档“{text.strip()}”") from None


def sampling_summary(rooms: list[Room], bands: list[str] | tuple[str, ...] = DEFAULT_SAMPLING_BANDS) -> list[BandCount]:
    """按勾选的面积档统计抽检自然间数、设置点数、小计点数，按面积从小到大排列。

    勾选了但没有房间的档，自然间数为 0（报告中填"/"）。有房间却没有勾选的档，抛出 ValueError。
    """
    unknown = [b for b in bands if b not in AREA_BAND_KEYS]
    if unknown:
        raise ValueError(f"未知的面积档：{'、'.join(unknown)}")
    grouped: dict[str, list[Room]] = {key: [] for key in AREA_BAND_KEYS}
    for room in rooms:
        if room.area_band not in grouped:
            raise ValueError(f"房间“{room.name}”未选择面积档，无法统计抽样数量")
        grouped[room.area_band].append(room)
    missing = [
        f"{label}（房间“{'”“'.join(r.name for r in grouped[key])}”）"
        for key, label, _, _ in AREA_BANDS
        if grouped[key] and key not in bands
    ]
    if missing:
        raise ValueError(f"抽样数量表未勾选面积档：{'；'.join(missing)}")
    return [
        BandCount(
            key=key,
            label=label,
            rooms=len(grouped[key]),
            points_per_room=tuple(sorted({r.point_count for r in grouped[key]})),
            points=sum(r.point_count for r in grouped[key]),
        )
        for key, label, _, _ in AREA_BANDS
        if key in bands
    ]
