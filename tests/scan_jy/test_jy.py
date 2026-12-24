"""RS-JYC .JY 文件的读写（docs/scan-to-jy.md §4）。模板是用户 3-13# 文件的脱敏副本（工程名称换成“示例工程”）。"""

from datetime import datetime

import pytest

from reportgen.common.rsjyc_jy import JyFormatError, JyRecord, read_jy, write_jy
from reportgen.scan_jy.__main__ import DEFAULT_TEMPLATE

RAW = DEFAULT_TEMPLATE.read_bytes()


def test_read_template():
    j = read_jy(RAW)
    assert (j.project_name, j.point_no) == ("示例工程", "3-13#")
    assert j.test_time == datetime(2026, 9, 17, 16, 46, 6)
    assert len(j.records) == 96 and j.stage_loads == [40, 60, 80, 100, 120, 140, 160, 180, 200, 160, 120, 80, 40, 0]
    assert j.records[1] == JyRecord(1, True, 40, 10, 0.31)
    assert j.records[-1] == JyRecord(14, False, 0, 180, 12.82)


def test_round_trip_is_byte_identical():
    j = read_jy(RAW)
    assert write_jy(j, project_name=j.project_name, point_no=j.point_no, test_time=j.test_time, records=j.records) == RAW


def test_write_changes_fields():
    """用户 2026-12-16 用 RS 软件验证过：改点号和读数的文件能打开、改动生效。"""
    j = read_jy(RAW)
    records = list(j.records)
    records[1] = JyRecord(1, True, 40, 10, 0.30)
    out = read_jy(write_jy(j, project_name="另一个示例工程名称比较长超过十六个汉字的情况", point_no="TEST-1#",
                           test_time=datetime(2026, 12, 1, 9, 30), records=records))
    assert out.point_no == "TEST-1#" and out.records[1].settlement == 0.30
    assert out.project_name == "另一个示例工程名称比较长超过十六个汉字的情况"  # 尾部存全称
    assert out.raw[12:44].rstrip(b"\x00") == "另一个示例工程名称比较长超过十六个汉字的情况".encode("gbk")[:31]
    assert out.test_time == datetime(2026, 12, 1, 9, 30)


def test_stage_loads_rewritten():
    j = read_jy(RAW)
    records = [JyRecord(r.stage, r.loading, r.load * 2, r.time, r.settlement) for r in j.records]
    out = read_jy(write_jy(j, project_name="示例工程", point_no="X", test_time=j.test_time, records=records))
    assert out.stage_loads == [x * 2 for x in j.stage_loads]


def test_stage_count_must_match_template():
    j = read_jy(RAW)
    short = [r for r in j.records if r.stage <= 13]
    with pytest.raises(JyFormatError, match="13 级，模板是 14 级"):
        write_jy(j, project_name="示例工程", point_no="X", test_time=j.test_time, records=short)


def test_not_jy():
    with pytest.raises(JyFormatError):
        read_jy(b"PK\x03\x04 not a jy file")


def test_plate_area_is_read_and_written():
    """压板面积在偏移 76（double）：用户 2026-12-24 把 1 ㎡ 的文件在 RS 软件里只改成 0.5 ㎡ 另存，对比认出。"""
    import struct

    j = read_jy(RAW)
    assert j.plate_area == 1.0
    out = write_jy(j, project_name=j.project_name, point_no=j.point_no, test_time=j.test_time,
                   records=j.records, plate_area=0.5)
    assert read_jy(out).plate_area == 0.5
    # 尾部的面积文字要一起改，否则软件仍显示 1 ㎡
    assert (j.plate_area_text, read_jy(out).plate_area_text) == ("1.000 ㎡", "0.500 ㎡")
    text = j.records_end + 648
    changed = [i for i in range(len(RAW)) if RAW[i] != out[i]]
    assert changed == [82, text, text + 2]  # 数值一个字节，文字 "1.000" -> "0.500" 两个字节
    assert out[76:84] == struct.pack("<d", 0.5)
    # 不给面积就保留模板的
    assert write_jy(j, project_name=j.project_name, point_no=j.point_no, test_time=j.test_time, records=j.records) == RAW


def test_plate_area_must_be_positive():
    j = read_jy(RAW)
    with pytest.raises(JyFormatError):
        write_jy(j, project_name="示例工程", point_no="X", test_time=j.test_time, records=j.records, plate_area=0)


def test_plate_area_text_uses_decimal_rounding():
    """面积文字按 GB/T 8170 修约到 3 位小数，不受 float 二进制误差影响（审查意见：0.5015 → 0.502，不是 0.501）。"""
    j = read_jy(RAW)

    def text(area):
        out = write_jy(j, project_name="示例工程", point_no="X", test_time=j.test_time, records=j.records, plate_area=area)
        return read_jy(out).plate_area_text

    assert text(0.5015) == "0.502 ㎡"  # 恰好在中间，前一位 1 是奇数，进位
    assert text(0.5025) == "0.502 ㎡"  # 恰好在中间，前一位 2 是偶数，舍去
    assert text(0.50265) == "0.503 ㎡"
    assert [text(a) for a in (1, 0.5, 0.25)] == ["1.000 ㎡", "0.500 ㎡", "0.250 ㎡"]
