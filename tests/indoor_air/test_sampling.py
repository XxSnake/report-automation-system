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
    rooms = [Room("一层餐厅", "500-1000"), Room("一层包间1", "lt50"), Room("二层餐厅", "50-100", points_override=3)]
    points = expand_points(rooms)
    assert [p.number for p in points] == list(range(1, 10))
    assert [p.room_index for p in points] == [0, 0, 0, 0, 0, 1, 2, 2, 2]
    assert points[0].label == "一层餐厅1号点"
    assert points[4].label == "一层餐厅5号点"
    assert points[5].label == "一层包间1"  # 单点房间不加“号点”
    assert points[8].label == "二层餐厅3号点"


@pytest.mark.parametrize(
    ("band", "points"), [("lt50", 1), ("50-100", 2), ("100-500", 3), ("500-1000", 5)]
)
def test_band_points(band, points):
    assert Room("房间", band).point_count == points


def test_large_band_needs_manual_points():
    with pytest.raises(ValueError, match="请手动设置点数"):
        Room("大厅", "ge1000").point_count
    assert Room("大厅", "ge1000", points_override=7).point_count == 7
    with pytest.raises(ValueError, match="未选择面积档"):
        Room("房间", None).point_count


@pytest.mark.parametrize(
    ("text", "band"),
    [
        ("500-1000", "500-1000"), ("500～1000㎡", "500-1000"), ("＜50", "lt50"), ("<50㎡", "lt50"),
        ("≥1000", "ge1000"), ("50~100", "50-100"), ("620.5", "500-1000"), ("38", "lt50"), ("2500", "ge1000"), ("", None),
    ],
)
def test_parse_area_band(text, band):
    from reportgen.report_types.indoor_air.sampling import parse_area_band

    assert parse_area_band(text) == band


@pytest.mark.parametrize("text", ["abc", "-5", "0"])
def test_parse_area_band_rejects(text):
    from reportgen.report_types.indoor_air.sampling import parse_area_band

    with pytest.raises(ValueError, match="认不出面积档"):
        parse_area_band(text)
