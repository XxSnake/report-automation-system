"""读取 RS-JYC 导出的浅层平板载荷试验文件：点号、日期、压板面积，汇总表各级，曲线表与三张图，自动核对，按日期排序。

样例（fixtures/point_*.docx）是用户 2026-12-07 上传的 5 个试验点的脱敏副本：工程名称换成“示例工程”，
去掉了作者和 WPS 自定义属性；点号、日期、读数、曲线保持原样。
"""

from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest

from reportgen.report_types.plate_load.readers import (
    FileFormatError,
    read_point,
    sort_points,
)
from tests.pile_static_load.factory import set_cell

FIXTURES = Path(__file__).parent / "fixtures"

# 文件末行的最大沉降量、最大回弹量、回弹率和卸载至零的累计沉降（已人工核对一致，plate-load.md §1.3）
EXPECTED = {
    "point_12-E.docx": ("12-E轴", date(2025, 4, 1), "17.05", "0.93", "5.45", "16.12"),
    "point_12-F.docx": ("12-F轴", date(2025, 4, 1), "15.40", "2.06", "13.38", "13.34"),
    "point_2-F.docx": ("2-F轴", date(2025, 4, 1), "14.47", "1.75", "12.09", "12.72"),
    "point_A-B-1.docx": ("A-B-1轴", date(2025, 4, 2), "17.77", "2.00", "11.25", "15.77"),
    "point_11-12-A.docx": ("11-12-A轴", date(2025, 4, 2), "14.61", "1.84", "12.59", "12.77"),
}


def read(name: str):
    return read_point((FIXTURES / name).read_bytes(), name)


def modified(name: str, edit) -> bytes:
    import io

    import docx

    doc = docx.Document(str(FIXTURES / name))
    edit(doc)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_samples(name):
    point_no, test_date, max_settle, rebound, rate, final = EXPECTED[name]
    p = read(name)
    assert p.point_no == point_no and p.test_date == test_date
    assert p.area == D("0.5")  # “0.5㎡”和“0.5 ㎡”两种写法都能读
    assert len(p.rows) == 15 and p.loading_count == 10 and len(p.unloading) == 5
    assert p.step_load == D("36") and p.max_load == D("360")
    assert p.loading[1].load == D("72")  # 第一级 = 分级 × 2
    assert str(p.max_settlement) == max_settle
    assert (str(p.summary_max_settlement), str(p.summary_max_rebound), str(p.summary_rebound_rate)) == (max_settle, rebound, rate)
    assert str(p.rows[-1].settle_total) == final
    assert len(p.curve_rids) == 3
    assert p.project_name == "示例工程"
    assert p.warnings == []  # 累计值、回弹、分级、曲线表全部核对一致


def test_values_keep_written_form():
    p = read("point_12-E.docx")
    assert str(p.rows[0].settle_step) == "0.00"
    assert str(p.rows[10].settle_step) == "-0.05"
    assert p.rows[10].load == D("288") and p.rows[10].time_step == D("60")


def test_units_in_messages_are_kpa():
    """第一级不是分级的 2 倍：提示中用 kPa、点号。"""
    p = read_point(modified("point_12-E.docx", lambda d: set_cell(d, 0, 3, 1, "90")), "x.docx")
    assert p.step_load == D("18")
    assert "12-E轴：第一级荷载 90kPa 不是分级荷载 18kPa 的 2 倍，请核对" in p.warnings


def test_rebound_mismatch_is_warned():
    def edit(d):
        set_cell(d, 0, 17, 0, "最大沉降量：17.05 mm  最大回弹量：0.90 mm  回弹率：5.45%")
    p = read_point(modified("point_12-E.docx", edit), "x.docx")
    assert any("最大回弹量 0.90mm" in w for w in p.warnings)


def test_missing_area_is_error():
    def edit(d):
        for para in d.paragraphs:
            for r in para.runs:
                r.text = r.text.replace("压板面积", "面积")
    with pytest.raises(FileFormatError) as e:
        read_point(modified("point_12-E.docx", edit), "x.docx")
    assert any("压板面积" in m for m in e.value.errors)


def test_static_load_file_is_rejected():
    """误传了静载的文件：没有“试验点号”“压板面积”，报错。"""
    static = Path(__file__).parents[1] / "pile_static_load" / "fixtures" / "pile_76.docx"
    with pytest.raises(FileFormatError) as e:
        read_point(static.read_bytes(), "pile_76.docx")
    assert any("试验点号" in m for m in e.value.errors)


def test_sort_by_test_date_keeps_upload_order_within_a_day():
    """按测试日期排序（用户 2026-12-07）；同一天按上传顺序。"""
    uploaded = ["point_A-B-1.docx", "point_12-F.docx", "point_11-12-A.docx", "point_2-F.docx", "point_12-E.docx"]
    points = sort_points([read(n) for n in uploaded])
    assert [p.point_no for p in points] == ["12-F轴", "2-F轴", "12-E轴", "A-B-1轴", "11-12-A轴"]
