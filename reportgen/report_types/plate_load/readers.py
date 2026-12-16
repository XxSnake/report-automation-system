"""读取 RS-JYC 静载荷测试仪软件导出的浅层平板载荷试验文件（每个试验点一个，plate-load.md §1）。

文件结构与静载相同（读取、核对共用 `reportgen.common.rsjyc_load`），区别：标题“压板静载试验汇总表”，
编号为“试验点号：12-E轴”，尺寸只有“压板面积：0.5㎡”，曲线依次为 p-s、s-lgt、s-lgp。
荷载单位有的文件是 kPa、有的是 kN（看汇总表表头，用户 2026-12-16 上传的样例为 kN），读出后记在 `load_unit`。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from docx.document import Document
from lxml import etree

from reportgen.common.rsjyc_load import (  # noqa: F401  MAX_UPLOAD_BYTES 供界面使用
    MAX_UPLOAD_BYTES,
    FileFormatError,
    Layout,
    LoadRow,
    LoadSeries,
    check_load_file,
    read_load_file,
)

from .standards import FIRST_STEP_FACTOR, REBOUND_RATE_DECIMALS, UNLOAD_STEP_FACTOR

CURVE_NAMES = ("p-s", "s-lgt", "s-lgp")

LAYOUT = Layout(
    what="平板载荷试验文件",
    number_label="试验点号",
    number_word="点号",
    fields=(("area", "压板面积"),),  # “0.5㎡”“0.5 ㎡”“0.5m²”都只取数字
    load_unit="kPa",
    curve_names=CURVE_NAMES,
    first_step_factor=FIRST_STEP_FACTOR,
    unload_step_factor=UNLOAD_STEP_FACTOR,
    rebound_rate_decimals=REBOUND_RATE_DECIMALS,
)


@dataclass
class PlateTest(LoadSeries):
    """一个试验点的仪器文件。荷载的单位见 load_unit（“kPa”或“kN”）。"""

    point_no: str  # 试验点号，如“12-E轴”
    test_date: date
    test_date_text: str
    area: Decimal  # 压板面积 (m²)，方形压板（用户 2026-12-07）
    rows: list[LoadRow]
    loading_count: int
    summary_max_settlement: Decimal | None
    summary_max_rebound: Decimal | None
    summary_rebound_rate: Decimal | None
    project_name: str  # 文件中“工程名称：”后面的文字（只用来预填）
    document: Document
    summary_table: etree._Element
    summary_heading: list[etree._Element]
    curve_table: etree._Element
    curve_rids: list[str]  # 按位置：p-s、s-lgt、s-lgp
    warnings: list[str] = field(default_factory=list)
    load_unit: str = "kPa"  # 汇总表表头写的荷载单位


def read_point(content: bytes, filename: str = "") -> PlateTest:
    """读取一个试验点的仪器文件。缺少必要内容时抛出 FileFormatError（逐条中文提示）。"""
    f = read_load_file(content, filename, LAYOUT)
    warnings = check_load_file(f, LAYOUT)
    if f.values["area"] <= 0:
        warnings.append(f"{f.number}：压板面积 {f.values['area']}㎡ 不正确，请核对")
    return PlateTest(
        point_no=f.number,
        test_date=f.test_date,
        test_date_text=f.test_date_text,
        area=f.values["area"],
        rows=f.rows,
        loading_count=f.loading_count,
        summary_max_settlement=f.summary_max_settlement,
        summary_max_rebound=f.summary_max_rebound,
        summary_rebound_rate=f.summary_rebound_rate,
        project_name=f.project_name,
        document=f.document,
        summary_table=f.summary_table,
        summary_heading=f.summary_heading,
        curve_table=f.curve_table,
        curve_rids=f.curve_rids,
        warnings=warnings,
        load_unit=f.load_unit,
    )


def sort_points(points: list[PlateTest]) -> list[PlateTest]:
    """按测试日期排序（用户 2026-12-07）；同一天的保持原来的顺序（上传顺序）。"""
    return sorted(points, key=lambda p: p.test_date)
