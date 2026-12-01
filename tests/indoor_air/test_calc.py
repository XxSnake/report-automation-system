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
            blank_ug=D(blank),
            outdoor_ug=D(outdoor),
            sample_ug=[D(x) for x in samples.split()],
            temp_c=s.TEMP_C,
            pressure_kpa=s.PRESSURE_KPA,
        )
    )


@pytest.mark.parametrize("key", list(s.GC))
def test_gc_room_and_outdoor_values(key):
    result = _gc(key)
    room_vals = calc.room_values([p.final for p in result.points], s.ROOM_OF_POINT, 3)
    assert tuple(str(round_to(v, 3)) for v in room_vals) == s.GC_ROOM_VALUES[key]
    assert str(round_to(result.outdoor_std_conc, 3)) == s.GC_OUTDOOR[key]


def test_gc_formula_by_hand():
    """GB 50325-2020 附录 D：Cc = (m − m0)/V0，再扣除室外 Cw = (mw − m0)/V0。苯 1 号点手算核对。"""
    result = _gc("benzene")
    v0 = calc.standard_volume(10, s.TEMP_C, s.PRESSURE_KPA)
    p = result.points[0]
    assert p.mass_ug == D("0.45")
    assert p.std_conc == (D("0.45") - D("0.08")) / v0
    assert result.outdoor_std_conc == (D("0.24") - D("0.08")) / v0
    assert p.final == p.std_conc - result.outdoor_std_conc
    assert str(round_to(p.final, 3)) == "0.029"


def test_gc_standard_conditions_volume_unchanged():
    """标准状态（0℃、101.3 kPa）下 V0 = V，浓度即 (m − m0)/V。"""
    inp = calc.GCInput(blank_ug=D("0.08"), outdoor_ug=D("0.24"), sample_ug=[D("0.45")], temp_c=0, pressure_kpa=D("101.3"))
    result = calc.calc_gc(inp)
    assert result.v0 == D(10)
    assert result.points[0].std_conc == D("0.037")
    assert result.points[0].final == D("0.021")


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
