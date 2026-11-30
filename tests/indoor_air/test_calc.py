"""用一份真实原始记录核对计算结果：甲醛、氨、苯系物旧算法的房间取值都应与原报告一致。"""

from decimal import Decimal as D

import pytest

from reportgen.common.rounding import RoundingMode, round_to
from reportgen.report_types.indoor_air import calc
from reportgen.report_types.indoor_air.standards import (
    AMMONIA,
    FORMALDEHYDE,
    TVOC,
    BuildingClass,
    is_compliant,
)

from . import sample_data as s


def test_standard_volume():
    # 原记录表中苯系物的 V0（10 L，23.6℃，80 kPa）
    assert round_to(calc.standard_volume(10, "23.6", 80), 4) == D("7.2690")


def _spectro(data):
    return calc.calc_spectro(calc.SpectroInput(temp_c=s.TEMP_C, pressure_kpa=s.PRESSURE_KPA, **data))


@pytest.mark.parametrize(
    ("data", "decimals", "rooms", "outdoor"),
    [
        (s.FORMALDEHYDE, FORMALDEHYDE.decimals, ("0.0191", "0.0182", "0.0185"), "0.0019"),
        (s.AMMONIA, AMMONIA.decimals, ("0.0813", "0.0529", "0.0720"), "0.0330"),
    ],
)
def test_spectro_matches_report(data, decimals, rooms, outdoor):
    result = _spectro(data)
    room_vals = calc.room_values([p.actual for p in result.points], s.ROOM_OF_POINT, 3)
    assert [str(round_to(v, decimals)) for v in room_vals] == list(rooms)
    assert str(round_to(result.outdoor_conc, decimals)) == outdoor


def test_spectro_intermediate_values():
    result = _spectro(s.FORMALDEHYDE)
    first = result.points[0]
    assert first.mass_ug == (D("0.127") - D("0.014")) * D("2.75")
    assert first.conc == first.mass_ug / result.v0
    assert first.actual == first.conc - result.outdoor_conc


def _gc(key):
    blank, outdoor, samples = s.GC[key]
    return calc.calc_gc(
        calc.GCInput(
            blank_reported=D(blank),
            outdoor_reported=D(outdoor),
            sample_reported=[D(x) for x in samples.split()],
            temp_c=s.TEMP_C,
            pressure_kpa=s.PRESSURE_KPA,
        )
    )


@pytest.mark.parametrize("key", list(s.GC))
def test_gc_legacy_columns_match_report(key):
    """“样品实际含量”“扣除室外含量”两栏（名义体积下）的房间均值应与原报告一致。"""
    result = _gc(key)
    room_vals = calc.room_values([p.net for p in result.points], s.ROOM_OF_POINT, 3)
    assert tuple(str(round_to(v, 3)) for v in room_vals) == s.GC_LEGACY_ROOM_VALUES[key]
    assert str(round_to(result.outdoor_actual, 3)) == s.GC_LEGACY_OUTDOOR[key]


@pytest.mark.parametrize("key", list(s.GC))
def test_gc_final_applies_standard_volume(key):
    """报告取值 = (m − m0)/V0 − 室外，等于旧算法结果 × 名义体积 / V0。"""
    result = _gc(key)
    ratio = D(10) / result.v0
    for p in result.points:
        assert p.final == pytest.approx(p.net * ratio, abs=D("1e-20"))
    assert result.outdoor_std_conc == pytest.approx(result.outdoor_actual * ratio, abs=D("1e-20"))


def test_gc_v0_equals_nominal_means_no_change():
    inp = calc.GCInput(
        blank_reported=D("0.008"), outdoor_reported=D("0.024"), sample_reported=[D("0.045")],
        temp_c=0, pressure_kpa=D("101.3"),
    )
    p = calc.calc_gc(inp).points[0]
    assert p.final == p.net == D("0.021")


def test_room_values_single_point_room_takes_point_value():
    vals = calc.room_values([D(1), D(2), D(7)], [0, 0, 1], 2)
    assert vals == [D("1.5"), D(7)]


def test_room_values_length_mismatch():
    with pytest.raises(ValueError):
        calc.room_values([D(1)], [0, 0], 1)


def test_rounding_modes():
    assert round_to(D("0.0185"), 3) == D("0.018")  # 五成双
    assert round_to(D("0.0185"), 3, RoundingMode.HALF_UP) == D("0.019")
    assert str(round_to(D("0.02"), 4)) == "0.0200"


def test_compliance_limits():
    assert is_compliant(TVOC, BuildingClass.CLASS_II, D("0.50"))
    assert not is_compliant(TVOC, BuildingClass.CLASS_I, D("0.46"))
    assert not is_compliant(FORMALDEHYDE, BuildingClass.CLASS_I, D("0.0701"))
