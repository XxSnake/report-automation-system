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
      （即 1000㎡ 为 5 点，1000.1～2000㎡ 为 6 点，以此类推）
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


@dataclass
class Room:
    name: str
    area_m2: Decimal | None
    points_override: int | None = None  # 需要时手动调整点数，平时为 None
    # 本房间各测点的原始读数：键为检测项目 key，值按本房间测点顺序排列，个数应等于 point_count。
    # 读数跟着房间走，调整房间顺序或删除房间时不会错位到别的房间（indoor-air.md §8）。
    # 氡为实测浓度，甲醛、氨为吸光度 A，苯系物、TVOC 为色谱工作站报告含量。
    readings: dict[str, list[Decimal]] = field(default_factory=dict)

    @property
    def point_count(self) -> int:
        if self.points_override is not None:
            if self.points_override < 1:
                raise ValueError(f"{self.name}：点数至少为 1")
            return self.points_override
        return points_for_area(self.area_m2)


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

# 房间面积档：(报告中的写法, 下限（含）, 上限（不含），None 表示无上限)，与 points_for_area 的分档一致
AREA_BANDS: tuple[tuple[str, int, int | None], ...] = (
    ("＜50㎡", 0, 50),
    ("50～100㎡", 50, 100),
    ("100～500㎡", 100, 500),
    ("500～1000㎡", 500, 1000),
    ("≥1000㎡", 1000, None),
)


@dataclass(frozen=True)
class BandCount:
    """一个面积档的抽样数量。"""

    label: str  # 面积档，如"＜50㎡"
    rooms: int  # 抽检自然间数
    points_per_room: tuple[int, ...]  # 该档房间的设置点数（去重、升序）；≥1000㎡ 或手动调整点数时可能有多个
    points: int  # 小计点数


def area_band(area_m2: Decimal | int | float | str) -> int:
    """房间面积所在的面积档（AREA_BANDS 的序号）。"""
    area = to_decimal(area_m2)
    for i, (_, low, high) in enumerate(AREA_BANDS):
        if area >= low and (high is None or area < high):
            return i
    raise ValueError(f"房间面积必须大于 0，当前为 {area}")


def sampling_summary(rooms: list[Room], all_bands: bool = False) -> list[BandCount]:
    """按面积档统计抽检自然间数、设置点数、小计点数。

    默认只列出本项目涉及的面积档；all_bands=True 时列出全部面积档（没有房间的档为 0 间）。
    列法尚待用户确认（indoor-air.md §9）。
    """
    grouped: list[list[Room]] = [[] for _ in AREA_BANDS]
    for room in rooms:
        if room.area_m2 is None:
            raise ValueError(f"房间“{room.name}”未录入使用面积，无法统计抽样数量")
        grouped[area_band(room.area_m2)].append(room)
    return [
        BandCount(
            label=AREA_BANDS[i][0],
            rooms=len(members),
            points_per_room=tuple(sorted({r.point_count for r in members})),
            points=sum(r.point_count for r in members),
        )
        for i, members in enumerate(grouped)
        if members or all_bands
    ]
