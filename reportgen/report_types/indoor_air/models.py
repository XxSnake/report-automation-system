"""室内空气检测的录入数据结构。

只包含"人录入的东西"（design.md §7）：项目信息、房间（含各测点读数）、温度气压、
空白与室外样品读数、仪器与分析参数。计算结果不保存，每次由 `calc.calculate` 从录入数据重新算出。

数值一律为 Decimal；转成 JSON 时保存为字符串（如 "0.0200"），读回不丢精度、不丢末尾 0。
日期保存为 ISO 格式字符串（YYYY-MM-DD）。
"""

from __future__ import annotations

import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from reportgen.common.rounding import to_decimal
from reportgen.common.settings import Settings
from reportgen.common.storage import DEFAULT_DATA_DIR, ProjectStore

from .sampling import AREA_BAND_KEYS, DEFAULT_SAMPLING_BANDS, Room, SamplePoint, area_band, expand_points
from .standards import POLLUTANTS, POLLUTANTS_BY_KEY, BuildingClass, Method, Pollutant

REPORT_TYPE = "indoor_air"
SIMULATED_REPORT_PREFIX = "MN-"  # 模拟项目的报告编号前缀（design.md §8）


# ---------------------------------------------------------------- 项目信息


# 参建单位固定为 4 个角色，按此顺序在报告中列出（indoor-air.md §9，已确认）
PARTICIPANT_ROLES: tuple[tuple[str, str], ...] = (
    ("owner", "建设单位"),
    ("designer", "设计单位"),
    ("supervisor", "监理单位"),
    ("contractor", "施工单位"),
)


@dataclass
class Participants:
    """参建单位名称。字段顺序即报告中的列出顺序。"""

    owner: str = ""  # 建设单位
    designer: str = ""  # 设计单位
    supervisor: str = ""  # 监理单位
    contractor: str = ""  # 施工单位

    def items(self) -> list[tuple[str, str]]:
        """[(角色, 名称), ...]，按 PARTICIPANT_ROLES 的顺序。"""
        return [(role, getattr(self, attr)) for attr, role in PARTICIPANT_ROLES]


@dataclass
class ProjectInfo:
    report_no: str = ""  # 报告编号（不含模拟前缀）
    project_name: str = ""  # 工程名称
    project_address: str = ""  # 工程地址
    client: str = ""  # 委托单位
    participants: Participants = field(default_factory=Participants)  # 参建单位
    inspectors: list[str] = field(default_factory=list)  # 检测人员
    test_date: date | None = None  # 检测日期
    analysis_date: date | None = None  # 分析日期
    report_date: date | None = None  # 报告日期
    # 工程类别：没有默认值，必须选择，否则校验不通过（防止忘选时悄悄按Ⅰ类出报告）
    building_class: BuildingClass | None = None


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
    instrument: Instrument = field(default_factory=Instrument)  # 测氡仪


@dataclass
class SpectroParams:
    """甲醛、氨（分光光度法）的参数。"""

    factor: Decimal  # 计算因子 B（μg/吸光度），随标准曲线变化
    volume_l: Decimal  # 采样体积 V
    curve_date: date | None = None  # 标准曲线日期
    instrument: Instrument = field(default_factory=Instrument)  # 可见分光光度计


@dataclass
class GCParams:
    """苯、甲苯、二甲苯、TVOC（气相色谱法）的参数。"""

    volume_l: Decimal = Decimal(10)  # 实际采样体积 V
    curve_date: date | None = None
    instrument: Instrument = field(default_factory=Instrument)  # 气相色谱仪
    desorber: Instrument = field(default_factory=Instrument)  # 全自动热解析仪


Params = RadonParams | SpectroParams | GCParams


# 代码中的默认值：计算因子 B、采样体积 V（L），取自示例原始记录（tests/indoor_air/sample_data.py）。
# 采样体积：甲醛 20 L、氨 5 L（indoor-air.md §3.2）
_SPECTRO_DEFAULTS = {"formaldehyde": ("2.75", "20"), "ammonia": ("12.01", "5")}


def _code_default_params() -> dict[str, Params]:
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


def default_params(settings: Settings | None = None) -> dict[str, Params]:
    """新建项目时的参数：代码默认值 + 本机设置中的全局默认值（design.md §9）。

    仪器与分析参数长期固定（indoor-air.md §9），由本机设置 data/settings.json 统一维护；
    设置里只需写出要改的字段，其余沿用代码默认值。仪器型号与编号是公司信息，只能放在本机设置里。
    每个项目创建后可单独修改，不影响全局默认值。
    """
    params = _code_default_params()
    if settings is None:
        return params
    overrides = settings.report_types.get(REPORT_TYPE, {}).get("params", {})
    for key, override in overrides.items():
        pollutant = _pollutant(key)
        params[key] = _params_from_dict(pollutant, _params_to_dict(params[key]) | override)
    return params


def report_no_prefix(settings: Settings) -> str:
    """报告编号的固定前缀（本机设置，如“XX-KQHJ-”）。前缀含公司代号，只能放在本机设置里。"""
    return str(settings.report_types.get(REPORT_TYPE, {}).get("report_no_prefix", "")).strip()


def set_report_no_prefix(settings: Settings, prefix: str) -> None:
    settings.section(REPORT_TYPE)["report_no_prefix"] = prefix.strip()


def join_report_no(prefix: str, suffix: str) -> str:
    """录入的“年份-编号”（如 2026-022）加上固定前缀得到完整报告编号。
    已经带前缀的（录入了完整编号）不重复加；没填写时为空。"""
    suffix = suffix.strip()
    if not suffix or not prefix or suffix.startswith(prefix):
        return suffix
    return prefix + suffix


def split_report_no(prefix: str, report_no: str) -> str:
    """完整报告编号 → 录入框里显示的部分（去掉固定前缀）；不以前缀开头的原样显示。"""
    if prefix and report_no.startswith(prefix):
        return report_no[len(prefix):]
    return report_no


def fill_from_settings(project: IndoorAirProject, settings: Settings) -> bool:
    """项目中没填的仪器型号、编号（含热解析仪）和标准曲线日期，用本机设置的默认值补上（就地修改）。

    仪器信息长期固定，只需在设置里填一次：设置之前建的项目、或新建后才补全设置的项目，
    打开时自动补上，不用逐个项目重填。已经填写的值不覆盖（保留该项目当时的仪器）。返回是否有补充。
    """
    defaults = default_params(settings)
    changed = False
    for key, default in defaults.items():
        params = project.params.get(key)
        if params is None:
            project.params[key] = default
            changed = True
            continue
        pairs = [(params.instrument, default.instrument)]
        if isinstance(params, GCParams) and isinstance(default, GCParams):
            pairs.append((params.desorber, default.desorber))
        for mine, theirs in pairs:
            for attr in ("model", "serial"):
                if not getattr(mine, attr).strip() and getattr(theirs, attr).strip():
                    setattr(mine, attr, getattr(theirs, attr))
                    changed = True
        if (
            isinstance(params, (SpectroParams, GCParams))
            and params.curve_date is None
            and getattr(default, "curve_date", None) is not None
        ):
            params.curve_date = default.curve_date
            changed = True
    return changed


def set_default_params(settings: Settings, params: dict[str, Params]) -> None:
    """把参数保存为全局默认值（之后用 `save_settings` 写入文件）。已有项目不受影响。"""
    settings.section(REPORT_TYPE)["params"] = {key: _params_to_dict(v) for key, v in params.items()}


# ---------------------------------------------------------------- 空白、室外样品读数
# 各测点读数保存在房间里（Room.readings），这里只有每个检测项目各一个的空白、室外样品读数。氡没有。


@dataclass
class SpectroBlankOutdoor:
    """甲醛、氨：空白、室外样品吸光度。只录入了其中一个时，另一个为 None（项目可保存，校验不通过）。"""

    blank_abs: Decimal | None  # 空白吸光度 Ak
    outdoor_abs: Decimal | None  # 室外吸光度 Aw

    @property
    def values(self) -> tuple[Decimal | None, Decimal | None]:
        return self.blank_abs, self.outdoor_abs


@dataclass
class GCBlankOutdoor:
    """苯系物、TVOC：空白、室外样品的组分量（μg，色谱工作站给出）。未录入的为 None。"""

    blank: Decimal | None  # 空白（未采样管）组分量 m0
    outdoor: Decimal | None  # 室外样品组分量 mw

    @property
    def values(self) -> tuple[Decimal | None, Decimal | None]:
        return self.blank, self.outdoor


BlankOutdoor = SpectroBlankOutdoor | GCBlankOutdoor


# ---------------------------------------------------------------- 色谱谱图编号
# 苯、甲苯、二甲苯共用一张谱图，TVOC 单独一张（用户确认，indoor-air.md §9），
# 所以谱图编号按谱图录入，而不是按检测项目录入。可以留空，由检测人员手写。

CHROMATOGRAM_GROUPS: dict[str, str] = {"benzene": "btex", "toluene": "btex", "xylene": "btex", "tvoc": "tvoc"}
CHROMATOGRAM_NAMES: dict[str, str] = {"btex": "苯系物", "tvoc": "TVOC"}


@dataclass
class Chromatogram:
    """一张谱图上空白、室外样品的谱图编号。"""

    blank: str = ""
    outdoor: str = ""


def _default_chromatograms() -> dict[str, Chromatogram]:
    return {group: Chromatogram() for group in CHROMATOGRAM_NAMES}


# ---------------------------------------------------------------- 项目


@dataclass
class IndoorAirProject:
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    info: ProjectInfo = field(default_factory=ProjectInfo)
    simulated: bool = False  # 含模拟数据：输出带水印、报告编号加 MN- 前缀（design.md §8）
    environment: Environment = field(default_factory=Environment)
    rooms: list[Room] = field(default_factory=list)  # 各测点读数在 Room.readings 中
    params: dict[str, Params] = field(default_factory=default_params)  # 键为检测项目 key
    blank_outdoor: dict[str, BlankOutdoor] = field(default_factory=dict)  # 键为检测项目 key；未录入的不出现
    # 谱图编号，键为 CHROMATOGRAM_NAMES 中的谱图（"btex" 苯系物、"tvoc"）
    chromatograms: dict[str, Chromatogram] = field(default_factory=_default_chromatograms)
    # 报告抽样数量表勾选的面积档（sampling.AREA_BANDS 的键），默认＜50、50～100、100～500㎡
    sampling_bands: list[str] = field(default_factory=lambda: list(DEFAULT_SAMPLING_BANDS))

    @property
    def output_report_no(self) -> str:
        """输出到记录表/报告上的报告编号：模拟项目加 MN- 前缀。"""
        if self.simulated:
            return SIMULATED_REPORT_PREFIX + self.info.report_no
        return self.info.report_no

    def sample_points(self) -> list[SamplePoint]:
        return expand_points(self.rooms)

    def chromatogram_for(self, key: str) -> Chromatogram:
        """某色谱检测项目所在谱图的编号（苯、甲苯、二甲苯共用一张）。"""
        return self.chromatograms.get(CHROMATOGRAM_GROUPS[key], Chromatogram())

    def point_readings(self, key: str) -> list[Decimal | None]:
        """某检测项目全部测点的读数，按房间顺序、房间内测点顺序排列（与 sample_points 对应）。"""
        return [v for room in self.rooms for v in room.readings.get(key, [])]


def new_project(settings: Settings | None = None) -> IndoorAirProject:
    """新建项目：参数套用全局默认值。"""
    return IndoorAirProject(params=default_params(settings))


# ---------------------------------------------------------------- 校验


class ValidationError(ValueError):
    """录入数据不完整或不一致，`errors` 为逐条的中文提示。"""

    def __init__(self, errors: list[str]):
        super().__init__("；".join(errors))
        self.errors = errors


def _room_point_count(room: Room, errors: list[str]) -> int | None:
    """房间布点数；未选择面积档或点数不合理时记录错误并返回 None。"""
    try:
        return room.point_count
    except ValueError as e:
        msg = str(e)  # Room 自身的提示已含房间名，面积规则的提示不含
        errors.append(msg if msg.startswith(room.name) else f"房间“{room.name}”：{msg}")
        return None


def validate(project: IndoorAirProject) -> list[str]:
    """检查录入数据能否用于计算，返回中文错误提示列表（为空表示通过）。"""
    errors: list[str] = []

    if project.info.building_class is None:
        errors.append("未选择工程类别（Ⅰ类/Ⅱ类）")

    env = project.environment
    if env.temp_c is None:
        errors.append("未录入温度")
    if env.pressure_kpa is None:
        errors.append("未录入大气压")
    elif env.pressure_kpa <= 0:
        errors.append(f"大气压必须大于 0，当前为 {env.pressure_kpa} kPa")

    if not project.rooms:
        errors.append("未录入房间")
    for i, room in enumerate(project.rooms, start=1):
        if not room.name.strip():
            errors.append(f"第 {i} 个房间未填写名称")
    for name, n in Counter(r.name for r in project.rooms if r.name.strip()).items():
        if n > 1:
            errors.append(f"房间名称重复：“{name}”出现了 {n} 次")
    point_counts = [_room_point_count(room, errors) for room in project.rooms]
    if not project.sampling_bands:
        errors.append("抽样数量表未勾选面积档")
    unknown = [b for b in project.sampling_bands if b not in AREA_BAND_KEYS]
    if unknown:
        errors.append(f"抽样数量表勾选了未知的面积档：{'、'.join(unknown)}")

    for p in POLLUTANTS:
        params = project.params.get(p.key)
        if params is None:
            errors.append(f"{p.name}：未设置仪器与分析参数")
        elif isinstance(params, (SpectroParams, GCParams)) and params.volume_l <= 0:
            errors.append(f"{p.name}：采样体积必须大于 0")

        if p.method is not Method.RADON:
            bo = project.blank_outdoor.get(p.key)
            if bo is None:
                errors.append(f"{p.name}：未录入空白、室外样品读数")
            else:
                for label, value in zip(("空白", "室外"), bo.values):
                    if value is None:
                        errors.append(f"{p.name}：未录入{label}样品读数")

        if project.rooms and not any(p.key in room.readings for room in project.rooms):
            errors.append(f"{p.name}：未录入测点读数")
            continue
        for room, expected in zip(project.rooms, point_counts):
            values = room.readings.get(p.key)
            if values is None:
                errors.append(f"{p.name}：房间“{room.name}”未录入测点读数")
            elif expected is not None and len(values) != expected:
                errors.append(
                    f"{p.name}：房间“{room.name}”录入了 {len(values)} 个测点读数，"
                    f"但该房间布点为 {expected} 个测点，请核对"
                )
            if values is not None and None in values:
                # 界面上可以只录入一部分就保存（indoor-air.md §8），空着的测点为 None
                errors.append(f"{p.name}：房间“{room.name}”有 {values.count(None)} 个测点读数未录入")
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
            "curve_date": _date(params.curve_date),
            "desorber": _instrument_to_dict(params.desorber),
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
        volume_l=_to_dec(d["volume_l"]),  # 旧设置文件中的 nominal_volume_l 已不再使用，忽略
        curve_date=_to_date(d.get("curve_date")),
        instrument=instrument,
        desorber=_instrument_from_dict(d.get("desorber", {})),
    )


def _blank_outdoor_to_dict(b: BlankOutdoor) -> dict:
    if isinstance(b, SpectroBlankOutdoor):
        return {"blank_abs": _dec(b.blank_abs), "outdoor_abs": _dec(b.outdoor_abs)}
    return {"blank": _dec(b.blank), "outdoor": _dec(b.outdoor)}


def _blank_outdoor_from_dict(pollutant: Pollutant, d: dict) -> BlankOutdoor:
    if pollutant.method is Method.SPECTRO:
        return SpectroBlankOutdoor(_to_dec(d["blank_abs"]), _to_dec(d["outdoor_abs"]))
    if pollutant.method is Method.GC:
        return GCBlankOutdoor(_to_dec(d["blank"]), _to_dec(d["outdoor"]))
    raise ValueError(f"{pollutant.name}没有空白、室外样品读数")


def _pollutant(key: str) -> Pollutant:
    try:
        return POLLUTANTS_BY_KEY[key]
    except KeyError:
        raise ValueError(f"未知的检测项目：{key}") from None


def _room_to_dict(r: Room) -> dict:
    return {
        "name": r.name,
        "area_band": r.area_band,
        "points_override": r.points_override,
        "readings": {key: [_dec(v) for v in values] for key, values in r.readings.items()},
    }


def _room_from_dict(d: dict) -> Room:
    readings = {}
    for key, values in d.get("readings", {}).items():
        _pollutant(key)  # 检查项目 key
        readings[key] = [_to_dec(v) for v in values]
    return Room(d["name"], d.get("area_band"), d.get("points_override"), readings)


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
            "participants": {attr: getattr(info.participants, attr) for attr, _ in PARTICIPANT_ROLES},
            "inspectors": list(info.inspectors),
            "test_date": _date(info.test_date),
            "analysis_date": _date(info.analysis_date),
            "report_date": _date(info.report_date),
            "building_class": None if info.building_class is None else info.building_class.name,
        },
        "environment": {
            "temp_c": _dec(project.environment.temp_c),
            "pressure_kpa": _dec(project.environment.pressure_kpa),
        },
        "rooms": [_room_to_dict(r) for r in project.rooms],
        "params": {key: _params_to_dict(v) for key, v in project.params.items()},
        "blank_outdoor": {key: _blank_outdoor_to_dict(v) for key, v in project.blank_outdoor.items()},
        "chromatograms": {g: {"blank": c.blank, "outdoor": c.outdoor} for g, c in project.chromatograms.items()},
        "sampling_bands": list(project.sampling_bands),
    }


def from_dict(d: dict) -> IndoorAirProject:
    info = d.get("info", {})
    env = d.get("environment", {})
    participants = info.get("participants", {})
    building_class = info.get("building_class")
    return IndoorAirProject(
        id=d["id"],
        simulated=bool(d.get("simulated", False)),
        info=ProjectInfo(
            report_no=info.get("report_no", ""),
            project_name=info.get("project_name", ""),
            project_address=info.get("project_address", ""),
            client=info.get("client", ""),
            participants=Participants(**{attr: participants.get(attr, "") for attr, _ in PARTICIPANT_ROLES}),
            inspectors=list(info.get("inspectors", [])),
            test_date=_to_date(info.get("test_date")),
            analysis_date=_to_date(info.get("analysis_date")),
            report_date=_to_date(info.get("report_date")),
            building_class=None if building_class is None else BuildingClass[building_class],
        ),
        environment=Environment(_to_dec(env.get("temp_c")), _to_dec(env.get("pressure_kpa"))),
        rooms=[_room_from_dict(r) for r in d.get("rooms", [])],
        params={key: _params_from_dict(_pollutant(key), v) for key, v in d.get("params", {}).items()},
        blank_outdoor={
            key: _blank_outdoor_from_dict(_pollutant(key), v) for key, v in d.get("blank_outdoor", {}).items()
        },
        chromatograms=_chromatograms_from_dict(d.get("chromatograms", {})),
        sampling_bands=list(d.get("sampling_bands", DEFAULT_SAMPLING_BANDS)),
    )


def _chromatograms_from_dict(d: dict) -> dict[str, Chromatogram]:
    result = _default_chromatograms()
    for group, c in d.items():
        if group not in CHROMATOGRAM_NAMES:
            raise ValueError(f"未知的谱图：{group}")
        result[group] = Chromatogram(c.get("blank", ""), c.get("outdoor", ""))
    return result


def _migrate_v2_to_v3(d: dict) -> dict:
    """版本 2 → 3：色谱读数由"报告含量"（mg/m³，按名义体积计）改为组分量（μg）。

    组分量 = 报告含量 × 名义体积（mg/m³ 即 μg/L），然后去掉名义体积参数。计算结果不变。
    """
    gc_keys = [p.key for p in POLLUTANTS if p.method is Method.GC]
    for key in gc_keys:
        params = d.get("params", {}).get(key, {})
        nominal = to_decimal(params.pop("nominal_volume_l", None) or "10")

        def to_ug(value: Any) -> Any:
            return None if value is None else str(to_decimal(value) * nominal)

        bo = d.get("blank_outdoor", {}).get(key)
        if bo:
            bo["blank"], bo["outdoor"] = to_ug(bo.get("blank")), to_ug(bo.get("outdoor"))
        for room in d.get("rooms", []):
            values = room.get("readings", {}).get(key)
            if values is not None:
                room["readings"][key] = [to_ug(v) for v in values]
    return d


def _migrate_v3_to_v4(d: dict) -> dict:
    """版本 3 → 4：房间由录入具体面积（area_m2）改为选择面积档（area_band），按面积换算，点数不变。"""
    for room in d.get("rooms", []):
        if "area_m2" not in room:
            continue
        area = room.pop("area_m2")
        band = None
        if area not in (None, ""):
            try:
                band = area_band(area)
            except (ArithmeticError, ValueError):
                band = None  # 面积不合理（如 0）：留空，打开后提示选择面积档
        room["area_band"] = band
    return d


def project_store(root: Path | str = DEFAULT_DATA_DIR) -> ProjectStore[IndoorAirProject]:
    """室内空气检测项目的存储，默认存放在 data/ 目录。"""
    return ProjectStore(REPORT_TYPE, to_dict, from_dict, root, migrations={2: _migrate_v2_to_v3, 3: _migrate_v3_to_v4})
