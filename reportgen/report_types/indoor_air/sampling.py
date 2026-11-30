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
