"""录入数据结构：保存 → 读取 → 计算，结果应与直接调用 calc 的测试一致。"""

import json
from datetime import date
from decimal import Decimal as D

import pytest

from reportgen.common.rounding import round_to
from reportgen.report_types.indoor_air import calc
from reportgen.report_types.indoor_air.models import (
    GCParams,
    GCReadings,
    IndoorAirProject,
    Instrument,
    Participant,
    ProjectInfo,
    RadonReadings,
    SpectroParams,
    SpectroReadings,
    ValidationError,
    default_params,
    from_dict,
    project_store,
    to_dict,
    validate,
)
from reportgen.report_types.indoor_air.sampling import Room
from reportgen.report_types.indoor_air.standards import POLLUTANTS, BuildingClass

from . import sample_data as s

# 房间面积、氡值为编造的示意值（样例记录中没有）；面积只需与样例的布点（5、1、5 点）一致
ROOMS = [Room("房间A", D("620.5")), Room("房间B", D("38")), Room("房间C", D("812"))]
RADON = [D(x) for x in "52.3 48.1 60.0 45.7 50.2 39.8 41.5 47.0 55.6 44.4 49.9".split()]


def make_project(**kwargs) -> IndoorAirProject:
    params = default_params()
    for key in ("formaldehyde", "ammonia"):
        data = getattr(s, key.upper())
        params[key] = SpectroParams(factor=data["factor"], volume_l=data["volume_l"], curve_date=date(2026, 11, 1))
    readings = {
        "radon": RadonReadings(list(RADON)),
        **{
            key: SpectroReadings(data["blank_abs"], data["outdoor_abs"], list(data["sample_abs"]))
            for key, data in (("formaldehyde", s.FORMALDEHYDE), ("ammonia", s.AMMONIA))
        },
        **{
            key: GCReadings(D(blank), D(outdoor), [D(x) for x in samples.split()])
            for key, (blank, outdoor, samples) in s.GC.items()
        },
    }
    project = IndoorAirProject(
        info=ProjectInfo(
            report_no="SN2026-001",
            project_name="示例工程",
            project_address="示例地址",
            client="示例委托单位",
            participants=[Participant("施工单位", "示例施工单位")],
            inspectors=["检测员甲", "检测员乙"],
            test_date=date(2026, 11, 20),
            analysis_date=date(2026, 11, 21),
            report_date=date(2026, 11, 25),
            building_class=BuildingClass.CLASS_II,
        ),
        rooms=[Room(r.name, r.area_m2) for r in ROOMS],
        params=params,
        readings=readings,
        **kwargs,
    )
    project.environment.temp_c = s.TEMP_C
    project.environment.pressure_kpa = s.PRESSURE_KPA
    return project


@pytest.fixture
def saved_and_loaded(tmp_path):
    project = make_project()
    store = project_store(tmp_path)
    store.save(project)
    return project, store.load(project.id), tmp_path


def test_round_trip_is_equal(saved_and_loaded):
    original, loaded, _ = saved_and_loaded
    assert loaded == original


def test_numbers_saved_as_strings_without_losing_precision(saved_and_loaded):
    original, loaded, root = saved_and_loaded
    doc = json.loads((root / f"{original.id}.json").read_text(encoding="utf-8"))
    assert doc["report_type"] == "indoor_air"
    data = doc["data"]
    assert data["environment"] == {"temp_c": "23.6", "pressure_kpa": "80"}
    assert data["readings"]["formaldehyde"]["sample_abs"][5] == "0.12"
    assert data["readings"]["radon"]["values"][2] == "60.0"  # 末尾 0 保留
    assert data["info"]["building_class"] == "CLASS_II"
    assert data["info"]["test_date"] == "2026-11-20"
    assert loaded.readings["radon"].values[2].as_tuple() == D("60.0").as_tuple()
    assert all(isinstance(v, D) for v in loaded.readings["benzene"].samples)


def test_float_in_json_is_rejected():
    d = to_dict(make_project())
    d["environment"]["temp_c"] = 23.6
    with pytest.raises(ValueError, match="字符串"):
        from_dict(d)


@pytest.mark.parametrize(
    ("key", "decimals", "rooms", "outdoor"),
    [
        ("formaldehyde", 4, ("0.0191", "0.0182", "0.0185"), "0.0019"),
        ("ammonia", 4, ("0.0813", "0.0529", "0.0720"), "0.0330"),
    ],
)
def test_loaded_project_spectro_matches_report(saved_and_loaded, key, decimals, rooms, outdoor):
    result = calc.calculate(saved_and_loaded[1]).pollutants[key]
    assert tuple(str(round_to(v, decimals)) for v in result.room_values) == rooms
    assert str(round_to(result.outdoor_value, decimals)) == outdoor


@pytest.mark.parametrize("key", list(s.GC))
def test_loaded_project_gc_matches_calc(saved_and_loaded, key):
    result = calc.calculate(saved_and_loaded[1]).pollutants[key]
    # 旧算法两栏仍与原报告一致
    legacy = calc.room_values([p.net for p in result.detail.points], s.ROOM_OF_POINT, 3)
    assert tuple(str(round_to(v, 3)) for v in legacy) == s.GC_LEGACY_ROOM_VALUES[key]
    # 报告取值与直接调用 calc_gc 完全相同
    blank, outdoor, samples = s.GC[key]
    direct = calc.calc_gc(
        calc.GCInput(D(blank), D(outdoor), [D(x) for x in samples.split()], s.TEMP_C, s.PRESSURE_KPA)
    )
    assert result.point_values == [p.final for p in direct.points]
    assert result.outdoor_value == direct.outdoor_std_conc
    assert result.room_values == calc.room_values([p.final for p in direct.points], s.ROOM_OF_POINT, 3)


def test_calculate_radon_and_points(saved_and_loaded):
    result = calc.calculate(saved_and_loaded[1])
    assert [p.room_index for p in result.points] == s.ROOM_OF_POINT
    radon = result.pollutants["radon"]
    assert radon.point_values == RADON
    assert radon.outdoor_value is None
    assert radon.room_values[1] == D("39.8")
    assert radon.room_values[0] == sum(RADON[:5]) / 5
    assert list(result.pollutants) == [p.key for p in POLLUTANTS]


def test_default_params_from_sample_record():
    params = default_params()
    assert params["formaldehyde"].factor == D("2.75") and params["formaldehyde"].volume_l == D(20)
    assert params["ammonia"].factor == D("12.01") and params["ammonia"].volume_l == D(5)
    assert params["tvoc"] == GCParams(volume_l=D(10), nominal_volume_l=D(10))
    assert set(params) == {p.key for p in POLLUTANTS}


def test_params_can_be_changed_per_project(tmp_path):
    project = make_project()
    project.params["benzene"] = GCParams(volume_l=D("9.5"), instrument=Instrument("GC-型号", "YQ-01"))
    store = project_store(tmp_path)
    store.save(project)
    loaded = store.load(project.id)
    assert loaded.params["benzene"].volume_l == D("9.5")
    assert loaded.params["benzene"].instrument == Instrument("GC-型号", "YQ-01")
    assert default_params()["benzene"].volume_l == D(10)  # 不影响默认值


def test_simulated_flag_and_report_no(tmp_path):
    project = make_project(simulated=True)
    assert project.output_report_no == "MN-SN2026-001"
    store = project_store(tmp_path)
    store.save(project)
    assert store.load(project.id).simulated is True
    assert make_project().output_report_no == "SN2026-001"


def test_valid_project_has_no_errors():
    assert validate(make_project()) == []


def test_reading_count_must_match_points():
    project = make_project()
    project.readings["ammonia"].sample_abs.pop()
    errors = validate(project)
    assert errors == ["氨：录入了 10 个测点读数，但房间布点后共有 11 个测点，请核对"]
    with pytest.raises(ValidationError) as e:
        calc.calculate(project)
    assert e.value.errors == errors


def test_points_override_changes_expected_count():
    project = make_project()
    project.rooms[1].points_override = 2
    errors = validate(project)
    assert len(errors) == len(POLLUTANTS)
    assert errors[0] == "氡：录入了 11 个测点读数，但房间布点后共有 12 个测点，请核对"


def test_missing_data_errors():
    project = IndoorAirProject()
    errors = validate(project)
    assert "未录入温度" in errors and "未录入大气压" in errors and "未录入房间" in errors
    assert "甲醛：未录入检测数据" in errors


def test_bad_room_reported_in_chinese():
    project = make_project()
    project.rooms[0].points_override = 0
    project.rooms[1].area_m2 = D(0)
    errors = validate(project)
    assert "房间A：点数至少为 1" in errors
    assert "房间“房间B”：房间面积必须大于 0，当前为 0" in errors


def test_new_project_is_saveable_while_incomplete(tmp_path):
    store = project_store(tmp_path)
    project = IndoorAirProject()
    store.save(project)
    assert store.load(project.id) == project
    assert store.list_ids() == [project.id]
