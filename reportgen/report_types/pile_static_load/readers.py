"""读取 RS-JYC 静载荷测试仪软件导出的 .docx（每根桩一个文件，pile-static-load.md §1）。

文件结构：标题“单桩竖向静载试验汇总表”，段落“工程名称：”“试验桩号：…测试日期：…”“桩长：…桩径：…”，
汇总表（两行表头 + 每级一行 + 末行“最大沉降量…最大回弹量…回弹率…”），可选的详测表（忽略），
曲线表（荷载、本级沉降、累计沉降三行 + 三张 EMF：Q-s、s-lgt、s-lgQ）。

读取和核对与浅层平板载荷共用 `reportgen.common.rsjyc_load`（文件格式相同，只有标签和单位不同），
这里只写静载的标签、单位和规范倍数，并把结果整理成 `PileTest`。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from docx.document import Document
from lxml import etree

from reportgen.common.rsjyc_load import (  # noqa: F401  MAX_UPLOAD_BYTES 供界面使用
    CURVE_COUNT,
    MAX_UPLOAD_BYTES,
    FileFormatError,
    Layout,
    LoadFile,
    LoadRow,
    LoadSeries,
    check_load_file,
    read_load_file,
    rebound_rate,
)

from .standards import FIRST_STEP_FACTOR, REBOUND_RATE_DECIMALS, UNLOAD_STEP_FACTOR

CURVE_NAMES = ("Q-s", "s-lgt", "s-lgQ")

LAYOUT = Layout(
    what="静载试验文件",
    number_label="试验桩号",
    number_word="桩号",
    fields=(("length", "桩长"), ("diameter", "桩径")),
    load_unit="kN",
    curve_names=CURVE_NAMES,
    first_step_factor=FIRST_STEP_FACTOR,  # JGJ 106-2014 第 4.3.3 条
    unload_step_factor=UNLOAD_STEP_FACTOR,  # JGJ 106-2014 第 4.3.3 条
    rebound_rate_decimals=REBOUND_RATE_DECIMALS,
)


@dataclass
class PileTest(LoadSeries):
    """一根桩的仪器文件。"""

    pile_no: str
    test_date: date
    test_date_text: str
    length: Decimal  # 桩长 (m)，文件中没有单位
    diameter: Decimal  # 桩径 (mm)
    rows: list[LoadRow]  # 汇总表各级（加载段 + 卸载段）
    loading_count: int  # 加载段的行数（从荷载 0 的第 0 级到最大荷载）
    summary_max_settlement: Decimal | None  # 汇总表末行写的最大沉降量
    summary_max_rebound: Decimal | None  # 最大回弹量
    summary_rebound_rate: Decimal | None  # 回弹率 (%)
    project_name: str  # 文件中“工程名称：”后面的文字（只用来预填）
    document: Document  # 生成报告时从这里复制汇总表、曲线表和图片
    summary_table: etree._Element
    summary_heading: list[etree._Element]  # 汇总表上方的段落（标题、工程名称、桩号、桩长）
    curve_table: etree._Element
    curve_rids: list[str]  # 曲线表中三张图的关系编号（按位置：Q-s、s-lgt、s-lgQ）
    warnings: list[str] = field(default_factory=list)  # §1.3 核对不一致等，不影响输出


def read_pile(content: bytes, filename: str = "") -> PileTest:
    """读取一根桩的仪器文件。缺少必要内容时抛出 FileFormatError（逐条中文提示）。"""
    f: LoadFile = read_load_file(content, filename, LAYOUT)
    return PileTest(
        pile_no=f.number,
        test_date=f.test_date,
        test_date_text=f.test_date_text,
        length=f.values["length"],
        diameter=f.values["diameter"],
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
        warnings=check_load_file(f, LAYOUT),  # §1.3
    )


# ---------------------------------------------------------------- 排序


def pile_sort_key(pile_no: str) -> tuple:
    """按桩号中的数字排序：76# < 115# < 255#（§1.2）；没有数字的排在后面，按文字排。"""
    numbers = re.findall(r"\d+", pile_no)
    return (0, [int(n) for n in numbers], pile_no) if numbers else (1, [], pile_no)
