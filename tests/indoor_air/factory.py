"""用 sample_data 的样例数值构造完整的测试项目（模型、计算、输出测试共用）。

房间面积、氡值为编造的示意值（样例记录中没有）；面积只需与样例的布点（5、1、5 点）一致。
"""

from datetime import date
from decimal import Decimal as D

from reportgen.report_types.indoor_air.models import (
    Chromatogram,
    GCBlankOutdoor,
    IndoorAirProject,
    Participants,
    ProjectInfo,
    SpectroBlankOutdoor,
    SpectroParams,
    default_params,
)
from reportgen.report_types.indoor_air.sampling import Room
from reportgen.report_types.indoor_air.standards import BuildingClass

from . import sample_data as s

ROOM_SPECS = [("房间A", "500-1000"), ("房间B", "lt50"), ("房间C", "500-1000")]  # 面积档：5、1、5 点
RADON = [D(x) for x in "52.3 48.1 60.0 45.7 50.2 39.8 41.5 47.0 55.6 44.4 49.9".split()]


def point_readings() -> dict[str, list[D]]:
    """各检测项目 11 个测点的读数（按测点顺序）。"""
    return {
        "radon": list(RADON),
        "formaldehyde": list(s.FORMALDEHYDE["sample_abs"]),
        "ammonia": list(s.AMMONIA["sample_abs"]),
        **{key: [D(x) for x in samples.split()] for key, (_, _, samples) in s.GC.items()},
    }


def make_rooms() -> list[Room]:
    """3 个房间，按 sample_data.ROOM_OF_POINT 把读数分给各房间。"""
    rooms = [Room(name, band) for name, band in ROOM_SPECS]
    for key, values in point_readings().items():
        for room in rooms:
            room.readings[key] = []
        for value, room_index in zip(values, s.ROOM_OF_POINT):
            rooms[room_index].readings[key].append(value)
    return rooms


def make_project(**kwargs) -> IndoorAirProject:
    params = default_params()
    for key in ("formaldehyde", "ammonia"):
        data = getattr(s, key.upper())
        params[key] = SpectroParams(factor=data["factor"], volume_l=data["volume_l"], curve_date=date(2026, 11, 1))
    blank_outdoor = {
        **{
            key: SpectroBlankOutdoor(data["blank_abs"], data["outdoor_abs"])
            for key, data in (("formaldehyde", s.FORMALDEHYDE), ("ammonia", s.AMMONIA))
        },
        **{
            key: GCBlankOutdoor(D(blank), D(outdoor))
            for key, (blank, outdoor, _) in s.GC.items()
        },
    }
    project = IndoorAirProject(
        info=ProjectInfo(
            report_no="SN2026-001",
            project_name="示例工程",
            project_address="示例地址",
            client="示例委托单位",
            participants=Participants(owner="示例建设单位", contractor="示例施工单位"),
            inspectors=["检测员甲", "检测员乙"],
            test_date=date(2026, 11, 20),
            analysis_date=date(2026, 11, 21),
            report_date=date(2026, 11, 25),
            building_class=BuildingClass.CLASS_II,
        ),
        rooms=make_rooms(),
        params=params,
        blank_outdoor=blank_outdoor,
        chromatograms={"btex": Chromatogram("PT-B-0", "PT-B-W"), "tvoc": Chromatogram("PT-T-0", "PT-T-W")},
        sampling_bands=["lt50", "50-100", "500-1000"],  # 与原报告相同的三档
        **kwargs,
    )
    project.environment.temp_c = s.TEMP_C
    project.environment.pressure_kpa = s.PRESSURE_KPA
    return project
