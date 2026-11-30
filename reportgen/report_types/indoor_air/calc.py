"""室内空气检测的计算规则。

录入的只有仪器原始读数，其余全部在这里计算，并保留中间结果供原始记录表使用。
所有计算使用 Decimal，修约只在输出到表格/报告时进行。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from reportgen.common.rounding import round_to, to_decimal

from .models import IndoorAirProject, check
from .sampling import SamplePoint
from .standards import POLLUTANTS, Method, Pollutant, is_compliant

T0 = Decimal(273)  # 标准状态温度，K
P0 = Decimal("101.3")  # 标准状态大气压，kPa

Number = Decimal | int | float | str


def standard_volume(volume_l: Number, temp_c: Number, pressure_kpa: Number) -> Decimal:
    """换算为标准状态下的采样体积：V0 = V × 273/(273+t) × P/101.3。"""
    v, t, p = to_decimal(volume_l), to_decimal(temp_c), to_decimal(pressure_kpa)
    return v * T0 / (T0 + t) * p / P0


def mean(values: list[Decimal]) -> Decimal:
    if not values:
        raise ValueError("没有可求平均的数值")
    return sum(values, Decimal(0)) / len(values)


# ---------------------------------------------------------------- 分光光度法（甲醛、氨）


@dataclass(frozen=True)
class SpectroInput:
    """甲醛（AHMT 法）、氨（靛酚蓝法）原始记录的录入项。"""

    factor: Decimal  # 计算因子 Bg / Bs，μg/吸光度
    blank_abs: Decimal  # 空白样品吸光度 Ak
    outdoor_abs: Decimal  # 室外样品吸光度 Aw
    sample_abs: list[Decimal]  # 各测点样品吸光度 A
    volume_l: Decimal  # 采样体积：甲醛 20 L，氨 5 L
    temp_c: Decimal
    pressure_kpa: Decimal


@dataclass(frozen=True)
class SpectroPoint:
    absorbance: Decimal  # A
    mass_ug: Decimal  # m = (A − Ak) × B
    conc: Decimal  # C′ = m / V0
    actual: Decimal  # Cs = C′ − Cw（报告取值）


@dataclass(frozen=True)
class SpectroResult:
    v0: Decimal  # 标准采样体积（室内、室外相同）
    outdoor_mass_ug: Decimal  # mw = (Aw − Ak) × B
    outdoor_conc: Decimal  # Cw = mw / V0（报告“室外”行取值）
    points: list[SpectroPoint]


def calc_spectro(inp: SpectroInput) -> SpectroResult:
    b, ak = to_decimal(inp.factor), to_decimal(inp.blank_abs)
    v0 = standard_volume(inp.volume_l, inp.temp_c, inp.pressure_kpa)
    outdoor_mass = (to_decimal(inp.outdoor_abs) - ak) * b
    outdoor_conc = outdoor_mass / v0
    points = []
    for a in map(to_decimal, inp.sample_abs):
        mass = (a - ak) * b
        conc = mass / v0
        points.append(SpectroPoint(a, mass, conc, conc - outdoor_conc))
    return SpectroResult(v0, outdoor_mass, outdoor_conc, points)


# ---------------------------------------------------------------- 气相色谱法（苯、甲苯、二甲苯、TVOC）


@dataclass(frozen=True)
class GCInput:
    """苯系物、TVOC 原始记录的录入项。

    色谱工作站给出的“报告含量”(mg/m³) 是按名义采样体积（10 L）算好的浓度。
    按 GB 50325-2020 附录 D/E，先还原为组分质量 m = 报告含量 × 名义体积（mg/m³ 即 μg/L），
    再除以实际采样体积换算到标准状态的 V0：Cc = (m − m0) / V0。
    """

    blank_reported: Decimal  # 空白样品报告含量
    outdoor_reported: Decimal  # 室外样品报告含量
    sample_reported: list[Decimal]  # 各测点样品报告含量
    temp_c: Decimal
    pressure_kpa: Decimal
    volume_l: Decimal = Decimal(10)  # 实际采样体积
    nominal_volume_l: Decimal = Decimal(10)  # 工作站计算报告含量时所用的体积


@dataclass(frozen=True)
class GCPoint:
    reported: Decimal  # 样品报告含量
    actual: Decimal  # 样品实际含量 = 报告含量 − 空白（名义体积下）
    net: Decimal  # 扣除室外含量 = 实际含量 − 室外实际含量（名义体积下）
    mass_ug: Decimal  # 扣除空白后的组分质量 m − m0
    std_conc: Decimal  # 标准状态浓度 Cc = (m − m0) / V0
    final: Decimal  # 报告取值 = Cc − 室外 Cc


@dataclass(frozen=True)
class GCResult:
    v0: Decimal
    outdoor_actual: Decimal  # 室外样品实际含量（名义体积下）
    outdoor_std_conc: Decimal  # 室外标准状态浓度（报告“室外”行取值）
    points: list[GCPoint]


def calc_gc(inp: GCInput) -> GCResult:
    blank = to_decimal(inp.blank_reported)
    nominal = to_decimal(inp.nominal_volume_l)
    v0 = standard_volume(inp.volume_l, inp.temp_c, inp.pressure_kpa)
    outdoor_actual = to_decimal(inp.outdoor_reported) - blank
    outdoor_std = outdoor_actual * nominal / v0
    points = []
    for reported in map(to_decimal, inp.sample_reported):
        actual = reported - blank
        mass = actual * nominal
        std_conc = mass / v0
        points.append(GCPoint(reported, actual, actual - outdoor_actual, mass, std_conc, std_conc - outdoor_std))
    return GCResult(v0, outdoor_actual, outdoor_std, points)


# ---------------------------------------------------------------- 氡


def calc_radon(values: list[Number]) -> list[Decimal]:
    """测氡仪直读实际浓度，直接作为测点结果。报告“室外”行为“/”。"""
    return [to_decimal(v) for v in values]


# ---------------------------------------------------------------- 按房间取值


def room_values(point_values: list[Decimal], room_of_point: list[int], room_count: int) -> list[Decimal]:
    """一个房间多个点取平均值，单点直接取该点值。"""
    if len(point_values) != len(room_of_point):
        raise ValueError(f"测点结果数（{len(point_values)}）与测点数（{len(room_of_point)}）不一致")
    grouped: list[list[Decimal]] = [[] for _ in range(room_count)]
    for value, room_index in zip(point_values, room_of_point):
        grouped[room_index].append(value)
    return [mean(values) for values in grouped]


# ---------------------------------------------------------------- 从录入数据计算全部结果


@dataclass(frozen=True)
class PollutantResult:
    pollutant: Pollutant
    detail: SpectroResult | GCResult | None  # 中间值（原始记录表用）；氡没有中间值，为 None
    point_values: list[Decimal]  # 各测点报告取值
    room_values: list[Decimal]  # 各房间取值（多点取平均）
    outdoor_value: Decimal | None  # 报告“室外”行取值；氡为 None（填“/”）


@dataclass(frozen=True)
class ProjectResult:
    points: list[SamplePoint]
    pollutants: dict[str, PollutantResult]  # 键为检测项目 key，按报告列顺序


def calculate(project: IndoorAirProject) -> ProjectResult:
    """录入数据 → 全部计算结果（全精度，未修约）。录入数据不完整时抛出 models.ValidationError。"""
    check(project)
    env = project.environment
    points = project.sample_points()
    room_of_point = [p.room_index for p in points]
    results: dict[str, PollutantResult] = {}
    for pollutant in POLLUTANTS:
        params = project.params[pollutant.key]
        samples = project.point_readings(pollutant.key)  # 按测点顺序，读数随房间保存
        detail: SpectroResult | GCResult | None
        if pollutant.method is Method.RADON:
            detail, values, outdoor = None, calc_radon(samples), None
        elif pollutant.method is Method.SPECTRO:
            bo = project.blank_outdoor[pollutant.key]
            detail = calc_spectro(
                SpectroInput(
                    factor=params.factor,
                    blank_abs=bo.blank_abs,
                    outdoor_abs=bo.outdoor_abs,
                    sample_abs=samples,
                    volume_l=params.volume_l,
                    temp_c=env.temp_c,
                    pressure_kpa=env.pressure_kpa,
                )
            )
            values, outdoor = [p.actual for p in detail.points], detail.outdoor_conc
        else:
            bo = project.blank_outdoor[pollutant.key]
            detail = calc_gc(
                GCInput(
                    blank_reported=bo.blank,
                    outdoor_reported=bo.outdoor,
                    sample_reported=samples,
                    temp_c=env.temp_c,
                    pressure_kpa=env.pressure_kpa,
                    volume_l=params.volume_l,
                    nominal_volume_l=params.nominal_volume_l,
                )
            )
            values, outdoor = [p.final for p in detail.points], detail.outdoor_std_conc
        rooms = room_values(values, room_of_point, len(project.rooms))
        results[pollutant.key] = PollutantResult(pollutant, detail, values, rooms, outdoor)
    return ProjectResult(points, results)


# ---------------------------------------------------------------- 限值核对


def exceedances(project: IndoorAirProject, result: ProjectResult) -> list[str]:
    """按工程类别的限值逐项核对各房间取值，返回超标提示（中文，为空表示全部符合）。

    结论固定为"符合"（indoor-air.md §4），这里的提示只用于提醒检测人员核查，不改写结论。
    比较用全精度值：GB/T 8170-2008 第 4.1 条，标准对极限数值无特殊规定时用全数值比较法。
    修约后的值恰好等于限值但全精度值超过时，提示中同时给出未修约值。
    """
    building_class = project.info.building_class
    warnings: list[str] = []
    for pr in result.pollutants.values():
        p = pr.pollutant
        limit = p.limits[building_class]
        for room, value in zip(project.rooms, pr.room_values):
            if is_compliant(p, building_class, value):
                continue
            shown = round_to(value, p.decimals)
            detail = f"（未修约值 {value:.{p.decimals + 3}f}）" if shown <= limit else ""
            warnings.append(
                f"{p.name}：房间“{room.name}”检测值 {shown}{detail} {p.unit}，"
                f"超过{building_class.label}限值 ≤{limit} {p.unit}"
            )
    return warnings
