from decimal import Decimal as D

import pytest

from reportgen.report_types.indoor_air.sampling import Room, expand_points, points_for_area


@pytest.mark.parametrize(
    ("area", "points"),
    [
        ("0.5", 1), ("49.9", 1),
        ("50", 2), ("99.99", 2),
        ("100", 3), ("499", 3),
        ("500", 5), ("999.9", 5),
        ("1000", 5), ("1000.1", 6), ("2000", 6), ("2000.5", 7), ("3500", 8),
    ],
)
def test_points_for_area(area, points):
    assert points_for_area(area) == points


def test_area_must_be_positive():
    with pytest.raises(ValueError):
        points_for_area(0)


def test_expand_points_numbering_and_labels():
    rooms = [Room("一层餐厅", D(600)), Room("一层包间1", D(30)), Room("二层餐厅", D(60), points_override=3)]
    points = expand_points(rooms)
    assert [p.number for p in points] == list(range(1, 10))
    assert [p.room_index for p in points] == [0, 0, 0, 0, 0, 1, 2, 2, 2]
    assert points[0].label == "一层餐厅1号点"
    assert points[4].label == "一层餐厅5号点"
    assert points[5].label == "一层包间1"  # 单点房间不加“号点”
    assert points[8].label == "二层餐厅3号点"
