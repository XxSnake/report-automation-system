"""录入数据结构：保存 → 读取 → 计算，结果应与直接调用 calc 的测试一致。"""

import json
from decimal import Decimal as D

import pytest

from reportgen.common.rounding import round_to
from reportgen.common.settings import Settings, load_settings, save_settings
from reportgen.report_types.indoor_air import calc
from reportgen.report_types.indoor_air.models import (
    Chromatogram,
    GCBlankOutdoor,
    GCParams,
    IndoorAirProject,
    Instrument,
    Participants,
    SpectroBlankOutdoor,
    ValidationError,
    default_params,
    from_dict,
    new_project,
    project_store,
    set_default_params,
    to_dict,
    validate,
)
from reportgen.report_types.indoor_air.sampling import Room
from reportgen.report_types.indoor_air.standards import POLLUTANTS

from . import sample_data as s
from .factory import RADON, make_project, point_readings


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
    assert data["rooms"][1]["readings"]["formaldehyde"] == ["0.12"]  # 房间B 只有 1 个点
    assert data["rooms"][0]["readings"]["radon"][2] == "60.0"  # 末尾 0 保留
    assert data["blank_outdoor"]["benzene"]["blank"] == "0.08"  # μg
    assert data["info"]["building_class"] == "CLASS_II"
    assert data["info"]["test_date"] == "2026-11-20"
    assert data["info"]["participants"] == {
        "owner": "示例建设单位",
        "designer": "",
        "supervisor": "",
        "contractor": "示例施工单位",
    }
    assert doc["schema_version"] == 4
    assert [r["area_band"] for r in data["rooms"]] == ["500-1000", "lt50", "500-1000"]
    assert loaded.rooms[0].readings["radon"][2].as_tuple() == D("60.0").as_tuple()
    assert all(isinstance(v, D) for v in loaded.point_readings("benzene"))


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
    assert tuple(str(round_to(v, 3)) for v in result.room_values) == s.GC_ROOM_VALUES[key]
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


def test_chromatograms_shared_by_btex(saved_and_loaded):
    original, loaded, _ = saved_and_loaded
    assert loaded.chromatograms == original.chromatograms
    assert loaded.chromatogram_for("toluene") == loaded.chromatogram_for("xylene") == Chromatogram("PT-B-0", "PT-B-W")
    assert loaded.chromatogram_for("tvoc") == Chromatogram("PT-T-0", "PT-T-W")
    assert IndoorAirProject().chromatogram_for("benzene") == Chromatogram()  # 默认留空


def test_participants_fixed_roles_in_order():
    p = Participants(owner="甲", designer="乙", supervisor="丙", contractor="丁")
    assert p.items() == [("建设单位", "甲"), ("设计单位", "乙"), ("监理单位", "丙"), ("施工单位", "丁")]


def test_default_params_from_sample_record():
    params = default_params()
    assert params["formaldehyde"].factor == D("2.75") and params["formaldehyde"].volume_l == D(20)
    assert params["ammonia"].factor == D("12.01") and params["ammonia"].volume_l == D(5)
    assert params["tvoc"] == GCParams(volume_l=D(10))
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


def test_global_default_params_from_settings(tmp_path):
    settings = Settings(company="示例公司")
    params = default_params()
    params["ammonia"].factor = D("12.50")
    params["benzene"].instrument = Instrument("GC-型号", "YQ-01")
    params["benzene"].desorber = Instrument("TD-型号", "YQ-02")
    set_default_params(settings, params)
    save_settings(settings, tmp_path)

    loaded = load_settings(tmp_path)
    assert loaded.company == "示例公司"
    project = new_project(loaded)
    assert project.params["ammonia"].factor == D("12.50")
    assert project.params["benzene"].desorber == Instrument("TD-型号", "YQ-02")
    assert project.params["formaldehyde"].factor == D("2.75")  # 未改的沿用代码默认值
    # 项目里单独修改，不影响全局默认值
    project.params["ammonia"].factor = D("13")
    assert new_project(loaded).params["ammonia"].factor == D("12.50")


def test_settings_may_override_only_some_fields():
    settings = Settings(report_types={"indoor_air": {"params": {"formaldehyde": {"factor": "2.80"}}}})
    params = default_params(settings)
    assert params["formaldehyde"].factor == D("2.80")
    assert params["formaldehyde"].volume_l == D(20)


def test_missing_settings_file_gives_code_defaults(tmp_path):
    settings = load_settings(tmp_path)
    assert settings.company == ""
    assert new_project(settings).params == default_params()


def test_valid_project_has_no_errors():
    assert validate(make_project()) == []


def test_building_class_has_no_default():
    project = make_project()
    project.info.building_class = None
    assert validate(project) == ["未选择工程类别（Ⅰ类/Ⅱ类）"]
    assert IndoorAirProject().info.building_class is None


def test_building_class_none_round_trip():
    project = IndoorAirProject()
    assert from_dict(to_dict(project)).info.building_class is None


def test_reading_count_checked_per_room():
    project = make_project()
    project.rooms[0].readings["ammonia"].pop()
    errors = validate(project)
    assert errors == ["氨：房间“房间A”录入了 4 个测点读数，但该房间布点为 5 个测点，请核对"]
    with pytest.raises(ValidationError) as e:
        calc.calculate(project)
    assert e.value.errors == errors


def test_readings_follow_room_when_reordered():
    """调整房间顺序后，读数跟着房间走，房间取值不变。"""
    original = calc.calculate(make_project())
    project = make_project()
    project.rooms.reverse()
    assert validate(project) == []
    result = calc.calculate(project)
    for key in result.pollutants:
        assert result.pollutants[key].room_values == original.pollutants[key].room_values[::-1]
    assert [p.label for p in result.points][:5] == [f"房间C{i}号点" for i in range(1, 6)]


def test_replacing_room_with_same_point_count_is_caught():
    """删掉一个房间再加一个点数相同的房间：总点数不变，但新房间没有读数，必须报错。"""
    project = make_project()
    del project.rooms[1]
    project.rooms.append(Room("房间D", "lt50"))
    assert sum(r.point_count for r in project.rooms) == 11
    errors = validate(project)
    assert len(errors) == len(POLLUTANTS)
    assert errors[0] == "氡：房间“房间D”未录入测点读数"


def test_points_override_changes_expected_count():
    project = make_project()
    project.rooms[1].points_override = 2
    errors = validate(project)
    assert len(errors) == len(POLLUTANTS)
    assert errors[0] == "氡：房间“房间B”录入了 1 个测点读数，但该房间布点为 2 个测点，请核对"


def test_missing_data_errors():
    project = IndoorAirProject()
    errors = validate(project)
    assert "未录入温度" in errors and "未录入大气压" in errors and "未录入房间" in errors
    assert "未选择工程类别（Ⅰ类/Ⅱ类）" in errors
    assert "甲醛：未录入空白、室外样品读数" in errors
    assert not any(e.startswith("氡：") for e in errors)  # 氡没有空白、室外样品


def test_pollutant_without_any_point_readings_reported_once():
    project = make_project()
    for room in project.rooms:
        del room.readings["tvoc"]
    assert validate(project) == ["TVOC：未录入测点读数"]


def test_room_names_must_be_filled_and_unique():
    project = make_project()
    project.rooms[2].name = "房间A"
    project.rooms[1].name = " "
    errors = validate(project)
    assert "第 2 个房间未填写名称" in errors
    assert "房间名称重复：“房间A”出现了 2 次" in errors


def test_bad_room_reported_in_chinese():
    project = make_project()
    project.rooms[0].points_override = 0
    project.rooms[1].area_band = None
    project.rooms[2].area_band = "bad"
    errors = validate(project)
    assert "房间A：点数至少为 1" in errors
    assert "房间B：未选择面积档" in errors
    assert "房间C：未知的面积档“bad”" in errors


def test_new_project_is_saveable_while_incomplete(tmp_path):
    store = project_store(tmp_path)
    project = IndoorAirProject()
    store.save(project)
    assert store.load(project.id) == project
    assert store.list_ids() == [project.id]


def test_point_readings_in_point_order():
    project = make_project()
    assert project.point_readings("ammonia") == point_readings()["ammonia"]


def test_large_room_needs_manual_points():
    from reportgen.report_types.indoor_air.sampling import Room

    project = make_project()
    project.rooms.append(Room("大厅", "ge1000", readings={k: v[:6] for k, v in project.rooms[0].readings.items()}))
    errors = validate(project)
    assert "大厅：使用面积≥1000㎡，请手动设置点数（1000㎡ 为 5 点，超过部分每增加 1000㎡ 增设 1 点，不足 1000㎡ 按 1000㎡ 计）" in errors
    project.rooms[-1].points_override = 5
    assert all("大厅" not in e for e in validate(project))


def test_sampling_bands_default_and_validation():
    from reportgen.report_types.indoor_air.models import IndoorAirProject

    assert IndoorAirProject().sampling_bands == ["lt50", "50-100", "100-500"]
    project = make_project()
    project.sampling_bands = ["lt50", "bad"]
    assert "抽样数量表勾选了未知的面积档：bad" in validate(project)
    doc = to_dict(make_project())
    assert doc["sampling_bands"] == ["lt50", "50-100", "500-1000"]
    del doc["sampling_bands"]  # 旧文件没有这一项时用默认值
    assert from_dict(doc).sampling_bands == ["lt50", "50-100", "100-500"]


def test_partially_entered_readings_saved_and_reported():
    """界面上可以只录入一部分就保存：未录入的测点、空白或室外读数为 None，校验逐项提示。"""
    project = make_project()
    project.rooms[0].readings["radon"][1] = None
    project.blank_outdoor["benzene"] = GCBlankOutdoor(D("0.008"), None)
    project.blank_outdoor["ammonia"] = SpectroBlankOutdoor(None, D("0.022"))
    loaded = from_dict(to_dict(project))
    assert loaded.rooms[0].readings["radon"][1] is None
    assert loaded.blank_outdoor["benzene"].outdoor is None
    errors = validate(loaded)
    assert "氡：房间“房间A”有 1 个测点读数未录入" in errors
    assert "苯：未录入室外样品读数" in errors
    assert "氨：未录入空白样品读数" in errors
    with pytest.raises(ValidationError):
        calc.calculate(loaded)


def test_migrate_v2_gc_report_content_to_ug(tmp_path):
    """版本 2 的项目：色谱录入的是“报告含量”（mg/m³，按名义体积计），读取时换算为组分量 μg，结果不变。"""
    project = make_project()
    store = project_store(tmp_path)
    path = store.save(project)
    doc = json.loads(path.read_text(encoding="utf-8"))
    data = doc["data"]
    for key in s.GC:
        data["params"][key]["nominal_volume_l"] = "10"
        bo = data["blank_outdoor"][key]
        bo["blank"], bo["outdoor"] = (str(D(v) / 10) for v in (bo["blank"], bo["outdoor"]))
        for room in data["rooms"]:
            room["readings"][key] = [str(D(v) / 10) for v in room["readings"][key]]
    doc["schema_version"] = 2
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")

    loaded = store.load(project.id)
    assert loaded.blank_outdoor["benzene"].blank == D("0.080")
    assert loaded.rooms[0].readings["benzene"][0] == D("0.450")
    expected = calc.calculate(project)
    result = calc.calculate(loaded)
    for key in s.GC:
        assert result.pollutants[key].room_values == expected.pollutants[key].room_values


def test_old_settings_with_nominal_volume_still_load():
    """旧设置文件里的色谱名义体积 nominal_volume_l 已不再使用，读取时忽略。"""
    settings = Settings()
    settings.section("indoor_air")["params"] = {"tvoc": {"volume_l": "10", "nominal_volume_l": "10", "instrument": {}}}
    assert default_params(settings)["tvoc"] == GCParams(volume_l=D(10))


def test_migrate_v3_area_to_band(tmp_path):
    """版本 3 的项目录的是具体面积：读取时换算成面积档，点数不变；面积不合理的留空，打开后提示选择。"""
    project = make_project()
    store = project_store(tmp_path)
    path = store.save(project)
    doc = json.loads(path.read_text(encoding="utf-8"))
    for room, area in zip(doc["data"]["rooms"], ("620.5", "38", "0")):
        room.pop("area_band")
        room["area_m2"] = area
    doc["schema_version"] = 3
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")

    loaded = store.load(project.id)
    assert [r.area_band for r in loaded.rooms] == ["500-1000", "lt50", None]
    assert [r.point_count for r in loaded.rooms[:2]] == [5, 1]
    assert "房间C：未选择面积档" in validate(loaded)
