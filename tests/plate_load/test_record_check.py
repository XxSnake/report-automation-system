"""手写原始记录表识别结果的整理与核对（record_check.py，plate-load.md §10）。"""

import json
from decimal import Decimal as D
from pathlib import Path

import pytest

from reportgen.common.rsjyc_jy import read_jy
from reportgen.report_types.plate_load.record_check import (
    INFERRED,
    RELIABLE,
    UNSURE,
    SheetRow,
    compare,
    jy_sheet_readings,
    parse_reading,
    reading_rows,
)

FIXTURES = Path(__file__).parent / "fixtures"


def row(n, gauges=("", "", "", ""), avg="", stage="", load="", minutes=""):
    """一行记录：每格一个候选（字符串）或几个候选（元组）。"""
    def cell(x):
        return x if isinstance(x, tuple) else ((x,) if x else ())
    cells = [cell(stage), (), cell(load), (), cell(minutes), (), *map(cell, gauges), cell(avg), (), ()]
    return SheetRow(1, n, tuple(cells))


@pytest.mark.parametrize(
    "text,hint,expected",
    [
        ("0.31", None, "0.31"),
        ("031", None, "0.31"),  # 小数点没认出来：末两位为小数
        ("13.5.1", None, "13.51"),
        ("9.32", D("0.31"), "0.32"),  # 0 认成 9：用参照值的整数位
        ("1.28", D("0.31"), "0.28"),
        ("1.79", D("1.26"), "1.79"),  # 换整数位并不明显更近：不改
        ("1100", D("14.30"), "14.00"),
        ("0", None, None),
        ("", None, None),
    ],
)
def test_parse_reading(text, hint, expected):
    v = parse_reading(text, hint)
    assert (str(v) if v is not None else None) == expected


def test_reliable_row_and_stage_rows():
    rows = [
        row(1, stage="1-2", load="40"),  # 级行：分级和荷载写在第一次读数同一行时也可以，这里分开写
        row(2, ("0.27", "0.28", "0.33", "0.35"), "0.31", minutes="10"),  # (0.27+0.28+0.33+0.35)/4 = 0.3075 → 0.31
        row(3, ("0.28", "0.30", "0.34", "0.36"), "0.32", minutes="20"),
    ]
    out = reading_rows(rows)
    assert [r.status for r in out] == [RELIABLE, RELIABLE]
    assert [str(r.value) for r in out] == ["0.31", "0.32"]
    assert out[0].stage_start and not out[1].stage_start


def test_stage_on_same_row_as_first_reading():
    """分级、荷载与本级第一次读数写在同一行时，也重新开始一级：不用上一级的读数纠正整数位。"""
    rows = [
        row(1, ("0.31", "0.31", "0.31", "0.31"), "0.31", stage="1", load="40"),
        row(2, ("1.31", "1.31", "1.31", "1.31"), "1.31", stage="2", load="60"),
    ]
    out = reading_rows(rows)
    assert [(r.stage_start, r.status, str(r.value)) for r in out] == [(True, RELIABLE, "0.31"), (True, RELIABLE, "1.31")]


def test_candidates_make_row_consistent():
    """主要结果对不上时，在其他候选中找能使四表平均 = 平均值的组合。"""
    rows = [row(1, ("0.27", ("0.84", "0.28"), "0.33", "0.35"), ("1.21", "0.34", "0.31"))]
    (r,) = reading_rows(rows)
    assert (r.status, str(r.value), [str(g) for g in r.gauges]) == (RELIABLE, "0.31", ["0.27", "0.28", "0.33", "0.35"])


def test_half_up_also_accepted():
    """四表平均恰好为 5 时，GB/T 8170 与四舍五入两种结果都认可。1.09+1.12+1.17+1.20 = 4.58，平均 1.145。"""
    for avg in ("1.14", "1.15"):
        (r,) = reading_rows([row(1, ("1.09", "1.12", "1.17", "1.20"), avg)])
        assert r.status == RELIABLE and str(r.value) == avg


def test_inferred_and_unsure():
    base = row(1, ("1.00", "1.03", "1.09", "1.12"), "1.06", stage="6", load="80")
    # 平均值认错成与上一行不连续的数，四块表连续：取四表平均
    bad_avg = row(2, ("1.03", "1.06", "1.12", "1.15"), "1.69")
    # 四块表缺一块，平均值连续：取平均值
    missing = row(3, ("1.05", "", "1.14", "1.17"), "1.12")
    # 四块表齐全、平均值也连续，但两者对不上：存疑
    clash = row(4, ("1.06", "1.08", "1.15", "1.18"), "1.15")
    out = reading_rows([base, bad_avg, missing, clash])
    assert [(r.status, str(r.value)) for r in out] == [
        (RELIABLE, "1.06"), (INFERRED, "1.09"), (INFERRED, "1.12"), (UNSURE, "1.15"),
    ]


def recorded_rows():
    """3-13# 五页记录表的识别结果（record_ocr.py 2026-12-16 的输出，只有数字）。"""
    data = json.loads((FIXTURES / "record_ocr_3-13.json").read_text(encoding="utf-8"))
    return [SheetRow(x["page"], x["row"], tuple(tuple(c) for c in x["cells"])) for x in data]


def test_recorded_sheet_against_jy():
    """真实记录表：82 行读数与 .JY 一一对应；自检一致的行全部与 .JY 相同；整体至少 75 行相同。

    人工看过扫描件：其余 7 行不同都是识别错，手写的平均值与 .JY 一致（plate-load.md §10）。
    """
    jy = read_jy((FIXTURES / "point_kN_3-13.JY").read_bytes())
    sheet = reading_rows(recorded_rows())
    assert len(sheet) == len(jy_sheet_readings(jy.readings)) == 82
    result = compare(sheet, jy.readings)
    reliable = [c for c in result if c.sheet.status == RELIABLE]
    assert len(reliable) >= 45 and all(c.matches for c in reliable)
    assert sum(c.matches for c in result) >= 75
    # 对应关系：页、行与荷载、时间
    first, last = result[0], result[-1]
    assert (first.sheet.page, first.jy.load, first.jy.minutes) == (1, 40, 10)
    assert (last.sheet.page, last.jy.load, last.jy.minutes) == (5, 0, 180)
