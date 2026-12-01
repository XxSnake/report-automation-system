"""室内空气检测的规范常量：检测项目、单位、修约位数、Ⅰ/Ⅱ类限值。

依据 GB 50325-2020《民用建筑工程室内环境污染控制标准》。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum


class BuildingClass(Enum):
    CLASS_I = 1  # Ⅰ类民用建筑工程
    CLASS_II = 2  # Ⅱ类民用建筑工程

    @property
    def label(self) -> str:
        return "Ⅰ类" if self is BuildingClass.CLASS_I else "Ⅱ类"


class Method(Enum):
    RADON = "radon"  # 测氡仪直读
    SPECTRO = "spectro"  # 分光光度法：录入吸光度
    GC = "gc"  # 气相色谱法：录入工作站给出的组分量（μg）


@dataclass(frozen=True)
class Pollutant:
    key: str
    name: str
    unit: str
    decimals: int  # 报告中的保留小数位
    method: Method
    limits: dict[BuildingClass, Decimal]


def _limits(class_i: str, class_ii: str) -> dict[BuildingClass, Decimal]:
    return {BuildingClass.CLASS_I: Decimal(class_i), BuildingClass.CLASS_II: Decimal(class_ii)}


RADON = Pollutant("radon", "氡", "Bq/m³", 1, Method.RADON, _limits("150", "150"))
FORMALDEHYDE = Pollutant("formaldehyde", "甲醛", "mg/m³", 4, Method.SPECTRO, _limits("0.07", "0.08"))
AMMONIA = Pollutant("ammonia", "氨", "mg/m³", 4, Method.SPECTRO, _limits("0.15", "0.20"))
BENZENE = Pollutant("benzene", "苯", "mg/m³", 3, Method.GC, _limits("0.06", "0.09"))
TOLUENE = Pollutant("toluene", "甲苯", "mg/m³", 3, Method.GC, _limits("0.15", "0.20"))
XYLENE = Pollutant("xylene", "二甲苯", "mg/m³", 3, Method.GC, _limits("0.20", "0.20"))
TVOC = Pollutant("tvoc", "TVOC", "mg/m³", 3, Method.GC, _limits("0.45", "0.50"))

# 报告中的列顺序
POLLUTANTS: tuple[Pollutant, ...] = (RADON, FORMALDEHYDE, AMMONIA, BENZENE, TOLUENE, XYLENE, TVOC)
POLLUTANTS_BY_KEY: dict[str, Pollutant] = {p.key: p for p in POLLUTANTS}


def is_compliant(pollutant: Pollutant, building_class: BuildingClass, value: Decimal) -> bool:
    """限值均为"≤"。"""
    return value <= pollutant.limits[building_class]
