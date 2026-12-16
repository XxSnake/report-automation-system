"""RS-JYC 数据文件（.JY）的读取。样例为 2026-12-16 用户上传的平板载荷点 3-13#（工程名称已换成“示例工程”）。"""

from decimal import Decimal as D
from pathlib import Path

import pytest

from reportgen.common.rsjyc_jy import JyFormatError, read_jy
from reportgen.report_types.plate_load.readers import read_point

FIXTURES = Path(__file__).parents[1] / "plate_load" / "fixtures"


def jy():
    return read_jy((FIXTURES / "point_kN_3-13.JY").read_bytes())


def test_header_and_count():
    f = jy()
    assert (f.project_name, f.point_no, len(f.readings)) == ("示例工程", "3-13#", 96)


def test_reading_fields():
    first, second, last = jy().readings[0], jy().readings[1], jy().readings[-1]
    assert (first.stage, first.loading, first.load, first.minutes, first.average) == (1, True, 40, 0, D("0.0"))
    assert (second.minutes, second.average, second.channels[0], second.channels[1]) == (10, D("0.31"), D("0.31"), D("0.0"))
    assert (last.stage, last.loading, last.load, last.minutes, last.average) == (14, False, 0, 180, D("12.82"))


def test_matches_exported_word_summary():
    """每级最后一次读数 = 导出 Word 汇总表的累计沉降；荷载相同。"""
    readings = jy().readings
    last_of_stage = {}
    for r in readings:
        last_of_stage[r.stage] = r
    word = read_point((FIXTURES / "point_kN_3-13.docx").read_bytes(), "point_kN_3-13.docx")
    rows = word.rows[1:]  # 第一行是 0 荷载
    assert [(D(r.load), r.average) for r in last_of_stage.values()] == [(r.load, r.settle_total) for r in rows]


def test_each_stage_starts_with_previous_reading():
    """每级开头的 0 分钟读数 = 上一级最后读数（记录表上没有这一行）。"""
    readings = jy().readings
    for prev, cur in zip(readings, readings[1:]):
        if cur.stage != prev.stage:
            assert cur.minutes == 0 and cur.average == prev.average


def test_rejects_other_files():
    with pytest.raises(JyFormatError):
        read_jy(b"not a jy file" * 100)
    content = (FIXTURES / "point_kN_3-13.JY").read_bytes()
    with pytest.raises(JyFormatError):
        read_jy(content[:200])
