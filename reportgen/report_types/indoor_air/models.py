"""室内空气检测的录入数据结构。

只包含"人录入的东西"（design.md §7）：项目信息、房间、温度气压、各项目原始读数、
仪器与分析参数。计算结果不保存，每次由 `calc.calculate` 从录入数据重新算出。

数值一律为 Decimal；转成 JSON 时保存为字符串（如 "0.0200"），读回不丢精度、不丢末尾 0。
日期保存为 ISO 格式字符串（YYYY-MM-DD）。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from reportgen.common.rounding import to_decimal
from reportgen.common.storage import DEFAULT_DATA_DIR, ProjectStore

from .sampling import Room, SamplePoint, expand_points
from .standards import POLLUTANTS, BuildingClass, Method, Pollutant

REPORT_TYPE = "indoor_air"
SIMULATED_REPORT_PREFIX = "MN-"  # 模拟项目的报告编号前缀（design.md §8）


# ---------------------------------------------------------------- 项目信息


@dataclass
class Participant:
    """参建单位：如 角色="施工单位"，名称="××建设有限公司"。"""

    role: str = ""
    name: str = ""


@dataclass
class ProjectInfo:
    report_no: str = ""  # 报告编号（不含模拟前缀）
    project_name: str = ""  # 工程名称
    project_address: str = ""  # 工程地址
    client: str = ""  # 委托单位
    participants: list[Participant] = field(default_factory=list)  # 参建单位
    inspectors: list[str] = field(default_factory=list)  # 检测人员
    test_date: date | None = None  # 检测日期
    analysis_date: date | None = None  # 分析日期
    report_date: date | None = None  # 报告日期
    building_class: BuildingClass = BuildingClass.CLASS_I  # 工程类别


@dataclass
class Environment:
    """温度、大气压，每次检测录入一次（indoor-air.md §3.1）。"""

    temp_c: Decimal | None = None  # 温度 t，℃
    pressure_kpa: Decimal | None = None  # 大气压 P，kPa


# ---------------------------------------------------------------- 仪器与分析参数


@dataclass
class Instrument:
    model: str = ""  # 仪器型号
    serial: str = ""  # 仪器编号


@dataclass
class RadonParams:
    instrument: Instrument = field(default_factory=Instrument)


@dataclass
class SpectroParams:
    """甲醛、氨（分光光度法）的参数。"""

    factor: Decimal  # 计算因子 B（μg/吸光度），随标准曲线变化
    volume_l: Decimal  # 采样体积 V
    curve_date: date | None = None  # 标准曲线日期
    instrument: Instrument = field(default_factory=Instrument)


@dataclass
class GCParams:
    """苯、甲苯、二甲苯、TVOC（气相色谱法）的参数。"""

    volume_l: Decimal = Decimal(10)  # 实际采样体积 V
    # 色谱工作站计算"报告含量"所用的名义体积（含义待确认，见 indoor-air.md §9）
    nominal_volume_l: Decimal = Decimal(10)
    curve_date: date | None = None
    instrument: Instrument = field(default_factory=Instrument)


Params = RadonParams | SpectroParams | GCParams


def default_params() -> dict[str, Params]:
    """新建项目时的参数默认值，每个项目可修改。

    计算因子、采样体积取自示例原始记录（tests/indoor_air/sample_data.py）。
    这些参数已确认长期固定（indoor-air.md §9），后续改为全局默认值统一维护。
    """
    params: dict[str, Params] = {}
    for p in POLLUTANTS:
        if p.method is Method.RADON:
            params[p.key] = RadonParams()
        elif p.method is Method.SPECTRO:
            factor, volume = _SPECTRO_DEFAULTS[p.key]
            params[p.key] = SpectroParams(factor=Decimal(factor), volume_l=Decimal(volume))
        else:
            params[p.key] = GCParams()
    return params


# 计算因子 B、采样体积 V（L）。采样体积：甲醛 20 L、氨 5 L（indoor-air.md §3.2）
_SPECTRO_DEFAULTS = {"formaldehyde": ("2.75", "20"), "ammonia": ("12.01", "5")}


# ---------------------------------------------------------------- 原始读数


@dataclass
class RadonReadings:
    values: list[Decimal] = field(default_factory=list)  # 各测点实测浓度，Bq/m³


@dataclass
class SpectroReadings:
    blank_abs: Decimal  # 空白吸光度 Ak
    outdoor_abs: Decimal  # 室外吸光度 Aw
    sample_abs: list[Decimal] = field(default_factory=list)  # 各测点吸光度 A


@dataclass
class GCReadings:
    """色谱工作站"报告含量"（mg/m³）；TVOC 录入工作站给出的总量。"""

    blank: Decimal  # 空白
    outdoor: Decimal  # 室外
    samples: list[Decimal] = field(default_factory=list)  # 各测点


Readings = RadonReadings | SpectroReadings | GCReadings


def point_values(readings: Readings) -> list[Decimal]:
    """各测点的原始读数。"""
    if isinstance(readings, RadonReadings):
        return readings.values
    if isinstance(readings, SpectroReadings):
        return readings.sample_abs
    return readings.samples


# ---------------------------------------------------------------- 项目


@dataclass
class IndoorAirProject:
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    info: ProjectInfo = field(default_factory=ProjectInfo)
    simulated: bool = False  # 含模拟数据：输出带水印、报告编号加 MN- 前缀（design.md §8）
    environment: Environment = field(default_factory=Environment)
    rooms: list[Room] = field(default_factory=list)
    params: dict[str, Params] = field(default_factory=default_params)  # 键为检测项目 key
    readings: dict[str, Readings] = field(default_factory=dict)  # 未录入的项目不出现

    @property
    def output_report_no(self) -> str:
        """输出到记录表/报告上的报告编号：模拟项目加 MN- 前缀。"""
        if self.simulated:
            return SIMULATED_REPORT_PREFIX + self.info.report_no
        return self.info.report_no

    def sample_points(self) -> list[SamplePoint]:
        return expand_points(self.rooms)


# ---------------------------------------------------------------- 校验


class ValidationError(ValueError):
    """录入数据不完整或不一致，`errors` 为逐条的中文提示。"""

    def __init__(self, errors: list[str]):
        super().__init__("；".join(errors))
        self.errors = errors


def validate(project: IndoorAirProject) -> list[str]:
    """检查录入数据能否用于计算，返回中文错误提示列表（为空表示通过）。"""
    errors: list[str] = []

    env = project.environment
    if env.temp_c is None:
        errors.append("未录入温度")
    if env.pressure_kpa is None:
        errors.append("未录入大气压")
    elif env.pressure_kpa <= 0:
        errors.append(f"大气压必须大于 0，当前为 {env.pressure_kpa} kPa")

    total_points: int | None = 0
    if not project.rooms:
        errors.append("未录入房间")
        total_points = None
    for room in project.rooms:
        if room.area_m2 is None and room.points_override is None:
            errors.append(f"房间“{room.name}”：未录入使用面积")
            total_points = None
            continue
        try:
            if total_points is not None:
                total_points += room.point_count
            else:
                room.point_count  # 仍检查该房间本身的错误
        except ValueError as e:
            msg = str(e)  # Room 自身的提示已含房间名，面积规则的提示不含
            errors.append(msg if msg.startswith(room.name) else f"房间“{room.name}”：{msg}")
            total_points = None

    for p in POLLUTANTS:
        params = project.params.get(p.key)
        if params is None:
            errors.append(f"{p.name}：未设置仪器与分析参数")
        elif isinstance(params, (SpectroParams, GCParams)) and params.volume_l <= 0:
            errors.append(f"{p.name}：采样体积必须大于 0")

        readings = project.readings.get(p.key)
        if readings is None:
            errors.append(f"{p.name}：未录入检测数据")
        elif total_points is not None:
            count = len(point_values(readings))
            if count != total_points:
                errors.append(
                    f"{p.name}：录入了 {count} 个测点读数，但房间布点后共有 {total_points} 个测点，请核对"
                )
    return errors


def check(project: IndoorAirProject) -> None:
    """校验不通过时抛出 ValidationError。"""
    errors = validate(project)
    if errors:
        raise ValidationError(errors)


# ---------------------------------------------------------------- JSON 互转


def _dec(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


def _to_dec(value: Any) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, float):
        raise ValueError(f"数值应以字符串保存，读到了浮点数 {value!r}")
    return to_decimal(value)


def _decs(values: list[Any]) -> list[Decimal]:
    return [_to_dec(v) for v in values]


def _date(value: date | None) -> str | None:
    return None if value is None else value.isoformat()


def _to_date(value: str | None) -> date | None:
    return None if value is None else date.fromisoformat(value)


def _instrument_to_dict(i: Instrument) -> dict:
    return {"model": i.model, "serial": i.serial}


def _instrument_from_dict(d: dict) -> Instrument:
    return Instrument(model=d.get("model", ""), serial=d.get("serial", ""))


def _params_to_dict(params: Params) -> dict:
    d: dict[str, Any] = {"instrument": _instrument_to_dict(params.instrument)}
    if isinstance(params, SpectroParams):
        d |= {"factor": _dec(params.factor), "volume_l": _dec(params.volume_l), "curve_date": _date(params.curve_date)}
    elif isinstance(params, GCParams):
        d |= {
            "volume_l": _dec(params.volume_l),
            "nominal_volume_l": _dec(params.nominal_volume_l),
            "curve_date": _date(params.curve_date),
        }
    return d


def _params_from_dict(pollutant: Pollutant, d: dict) -> Params:
    instrument = _instrument_from_dict(d.get("instrument", {}))
    if pollutant.method is Method.RADON:
        return RadonParams(instrument)
    if pollutant.method is Method.SPECTRO:
        return SpectroParams(
            factor=_to_dec(d["factor"]),
            volume_l=_to_dec(d["volume_l"]),
            curve_date=_to_date(d.get("curve_date")),
            instrument=instrument,
        )
    return GCParams(
        volume_l=_to_dec(d["volume_l"]),
        nominal_volume_l=_to_dec(d["nominal_volume_l"]),
        curve_date=_to_date(d.get("curve_date")),
        instrument=instrument,
    )


def _readings_to_dict(readings: Readings) -> dict:
    if isinstance(readings, RadonReadings):
        return {"values": [_dec(v) for v in readings.values]}
    if isinstance(readings, SpectroReadings):
        return {
            "blank_abs": _dec(readings.blank_abs),
            "outdoor_abs": _dec(readings.outdoor_abs),
            "sample_abs": [_dec(v) for v in readings.sample_abs],
        }
    return {
        "blank": _dec(readings.blank),
        "outdoor": _dec(readings.outdoor),
        "samples": [_dec(v) for v in readings.samples],
    }


def _readings_from_dict(pollutant: Pollutant, d: dict) -> Readings:
    if pollutant.method is Method.RADON:
        return RadonReadings(_decs(d["values"]))
    if pollutant.method is Method.SPECTRO:
        return SpectroReadings(_to_dec(d["blank_abs"]), _to_dec(d["outdoor_abs"]), _decs(d["sample_abs"]))
    return GCReadings(_to_dec(d["blank"]), _to_dec(d["outdoor"]), _decs(d["samples"]))


def _pollutant(key: str) -> Pollutant:
    for p in POLLUTANTS:
        if p.key == key:
            return p
    raise ValueError(f"未知的检测项目：{key}")


def to_dict(project: IndoorAirProject) -> dict:
    """转成可直接 json.dump 的字典。"""
    info = project.info
    return {
        "id": project.id,
        "simulated": project.simulated,
        "info": {
            "report_no": info.report_no,
            "project_name": info.project_name,
            "project_address": info.project_address,
            "client": info.client,
            "participants": [{"role": x.role, "name": x.name} for x in info.participants],
            "inspectors": list(info.inspectors),
            "test_date": _date(info.test_date),
            "analysis_date": _date(info.analysis_date),
            "report_date": _date(info.report_date),
            "building_class": info.building_class.name,
        },
        "environment": {
            "temp_c": _dec(project.environment.temp_c),
            "pressure_kpa": _dec(project.environment.pressure_kpa),
        },
        "rooms": [
            {"name": r.name, "area_m2": _dec(r.area_m2), "points_override": r.points_override} for r in project.rooms
        ],
        "params": {key: _params_to_dict(v) for key, v in project.params.items()},
        "readings": {key: _readings_to_dict(v) for key, v in project.readings.items()},
    }


def from_dict(d: dict) -> IndoorAirProject:
    info = d.get("info", {})
    env = d.get("environment", {})
    return IndoorAirProject(
        id=d["id"],
        simulated=bool(d.get("simulated", False)),
        info=ProjectInfo(
            report_no=info.get("report_no", ""),
            project_name=info.get("project_name", ""),
            project_address=info.get("project_address", ""),
            client=info.get("client", ""),
            participants=[Participant(x.get("role", ""), x.get("name", "")) for x in info.get("participants", [])],
            inspectors=list(info.get("inspectors", [])),
            test_date=_to_date(info.get("test_date")),
            analysis_date=_to_date(info.get("analysis_date")),
            report_date=_to_date(info.get("report_date")),
            building_class=BuildingClass[info.get("building_class", BuildingClass.CLASS_I.name)],
        ),
        environment=Environment(_to_dec(env.get("temp_c")), _to_dec(env.get("pressure_kpa"))),
        rooms=[Room(r["name"], _to_dec(r["area_m2"]), r.get("points_override")) for r in d.get("rooms", [])],
        params={key: _params_from_dict(_pollutant(key), v) for key, v in d.get("params", {}).items()},
        readings={key: _readings_from_dict(_pollutant(key), v) for key, v in d.get("readings", {}).items()},
    )


def project_store(root: Path | str = DEFAULT_DATA_DIR) -> ProjectStore[IndoorAirProject]:
    """室内空气检测项目的存储，默认存放在 data/ 目录。"""
    return ProjectStore(REPORT_TYPE, to_dict, from_dict, root)
