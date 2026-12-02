"""读取 RS-JYC 导出的静载试验文件：段落中的桩号、日期、桩长桩径，汇总表各级，详测表跳过，曲线表与三张图，自动核对。"""

from dataclasses import replace
from datetime import date
from decimal import Decimal as D

import pytest

from reportgen.report_types.pile_static_load.readers import FileFormatError, pile_sort_key, read_pile

from .factory import FIXTURES, modified, set_cell

# 4 根桩的累计值、回弹量、回弹率（文件末行，已人工核对一致，pile-static-load.md §1.3）
EXPECTED = {
    "pile_76.docx": ("76#", date(2023, 9, 12), "24.55", "4.45", "18.13", "20.10"),
    "pile_115.docx": ("115#", date(2023, 9, 1), "27.27", "3.54", "12.98", "23.73"),
    "pile_255.docx": ("255#", date(2023, 9, 8), "24.89", "2.23", "8.96", "22.66"),
    "pile_324.docx": ("324#", date(2023, 9, 11), "29.79", "2.25", "7.55", "27.54"),
}


def read(name: str):
    return read_pile((FIXTURES / name).read_bytes(), name)


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_samples(name):
    pile_no, test_date, max_settle, rebound, rate, final = EXPECTED[name]
    p = read(name)
    assert p.pile_no == pile_no and p.test_date == test_date
    assert p.length == D("15") and p.diameter == D("800")
    assert len(p.rows) == 15 and p.loading_count == 10 and len(p.unloading) == 5
    assert p.step_load == D("500") and p.max_load == D("5000")
    assert str(p.max_settlement) == max_settle
    assert (str(p.summary_max_settlement), str(p.summary_max_rebound), str(p.summary_rebound_rate)) == (max_settle, rebound, rate)
    assert str(p.rows[-1].settle_total) == final
    assert len(p.curve_rids) == 3
    assert p.project_name == "示例工程"
    assert p.warnings == []  # 累计值、回弹、分级、曲线表全部核对一致


def test_values_keep_written_form():
    """数值用 Decimal 读取并保留写法：“0.00”“-0.10”。"""
    p = read("pile_76.docx")
    assert str(p.rows[0].settle_step) == "0.00"
    assert str(p.rows[10].settle_step) == "-0.10"
    assert p.rows[10].load == D("4000") and p.rows[10].time_step == D("60")


def test_detail_table_is_skipped():
    """pile_255 多一张详测表：读取时跳过，汇总表、曲线表照常读出。"""
    p = read("pile_255.docx")
    assert len(p.rows) == 15 and p.warnings == []
    assert p.summary_table is not p.curve_table


def test_rebound_rate_rounding():
    """回弹率 = 最大回弹量 ÷ 最大沉降量 × 100%，GB/T 8170 修约到 2 位：4.45 ÷ 24.55 = 18.126% → 18.13%。"""
    from reportgen.common.rounding import round_to
    from reportgen.report_types.pile_static_load.readers import rebound_rate

    assert round_to(rebound_rate(D("24.55"), D("4.45")), 2) == D("18.13")


def test_cumulative_mismatch_is_warned():
    """累计沉降不等于逐级相加：提示，不改数（以文件为准）。"""
    content = modified("pile_76.docx", lambda d: set_cell(d, 0, 5, 5, "4.36"))  # 第 3 级累计 4.35 → 4.36
    p = read_pile(content, "x.docx")
    assert str(p.rows[3].settle_total) == "4.36"
    assert any("第 3 级累计沉降 4.36" in w for w in p.warnings)
    assert any("第 4 级累计沉降" in w for w in p.warnings)


def test_footer_mismatch_is_warned():
    def edit(d):
        set_cell(d, 0, 17, 0, "最大沉降量：24.55 mm  最大回弹量：4.40 mm  回弹率：18.00%")
    p = read_pile(modified("pile_76.docx", edit), "x.docx")
    assert any("最大回弹量 4.40mm" in w for w in p.warnings)
    assert any("回弹率 18.00%" in w and "18.13%" in w for w in p.warnings)


def test_grading_is_checked():
    """第一级 = 分级荷载 × 2，以后每级等量递增，卸载每级 = 分级荷载 × 2（JGJ 106-2014 第 4.3.3 条）。"""
    p = read_pile(modified("pile_76.docx", lambda d: set_cell(d, 0, 3, 1, "1200")), "x.docx")
    assert p.step_load == D("300")
    assert "76#：第一级荷载 1200kN 不是分级荷载 300kN 的 2 倍，请核对" in p.warnings
    assert any("第 3 级荷载 2000kN 与上一级相差 500kN" in w for w in p.warnings)


def test_curve_table_mismatch_is_warned():
    p = read_pile(modified("pile_76.docx", lambda d: set_cell(d, 1, 5, 3, "2.70")), "x.docx")
    assert any("曲线表中的“累计沉降”" in w for w in p.warnings)


def test_missing_pile_no_is_error():
    def edit(d):
        for para in d.paragraphs:
            if "试验桩号" in para.text:
                for r in para.runs:
                    r.text = r.text.replace("试验桩号", "编号")
    with pytest.raises(FileFormatError) as e:
        read_pile(modified("pile_76.docx", edit), "x.docx")
    assert any("试验桩号" in m for m in e.value.errors)


def test_units_are_accepted():
    """也接受带单位的写法“桩长：15m”“桩径：800mm”。"""
    def edit(d):
        for para in d.paragraphs[:6]:
            for r in para.runs:
                if r.text.startswith("桩长："):
                    r.text = "桩长：15.5m"
                elif r.text.startswith("桩径："):
                    r.text = "桩径：800mm"
    p = read_pile(modified("pile_76.docx", edit), "x.docx")
    assert str(p.length) == "15.5" and str(p.diameter) == "800"


def test_not_docx_is_rejected():
    with pytest.raises(FileFormatError):
        read_pile(b"not a zip", "x.docx")


def test_curve_count_must_be_three():
    def edit(d):
        from docx.oxml.ns import qn
        drawing = next(d.element.body.iter(qn("w:drawing")))
        drawing.getparent().remove(drawing)
    with pytest.raises(FileFormatError) as e:
        read_pile(modified("pile_76.docx", edit), "x.docx")
    assert "实际 2 张" in e.value.errors[0]


def test_sort_by_number_in_pile_no():
    assert sorted(["255#", "76#", "324#", "115#"], key=pile_sort_key) == ["76#", "115#", "255#", "324#"]
    assert sorted(["S2", "A", "S10"], key=pile_sort_key) == ["S2", "S10", "A"]


def test_loading_segment():
    """加载段：从 0 开始荷载递增的各行；卸载段：之后的各行。"""
    p = read("pile_76.docx")
    assert [r.load for r in p.loading] == [D(x) for x in (0, 1000, 1500, 2000, 2500, 3000, 3500, 4000, 4500, 5000)]
    assert [r.load for r in p.unloading] == [D(x) for x in (4000, 3000, 2000, 1000, 0)]
    shorter = replace(p, rows=p.rows[:12], loading_count=10)
    assert shorter.max_load == D("5000")
