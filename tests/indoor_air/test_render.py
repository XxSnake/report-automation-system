"""原始记录表输出：关键单元格的值、随测点数扩展的合并区域、模拟项目水印。"""

from decimal import Decimal as D

import openpyxl
import pytest

from reportgen.common.rounding import round_to
from reportgen.report_types.indoor_air import calc, render
from reportgen.report_types.indoor_air.sampling import Room

from .factory import make_project

COMPANY = "示例公司"


def _build(project):
    return render.build_raw_records(project, calc.calculate(project), COMPANY)


def _merged(ws) -> set[str]:
    return {str(m) for m in ws.merged_cells.ranges}


def _sheets(wb):
    radon, formaldehyde, ammonia, benzene, toluene, xylene, tvoc = wb.worksheets
    return radon, formaldehyde, ammonia, benzene, tvoc


@pytest.fixture(scope="module")
def project_11():
    return make_project()


@pytest.fixture(scope="module")
def wb_11(project_11):
    return _build(project_11)


def _project_17():
    """在样例后加一个 1500㎡ 的房间（手动设置 6 点），共 17 点。"""
    project = make_project()
    room = Room("房间D", D("1500"), points_override=6)
    room.readings = {k: (v * 2)[:6] for k, v in project.rooms[0].readings.items()}
    project.rooms.append(room)
    return project


def _project_3():
    """1 点房间 + 2 点房间，共 3 点（少于模板的 11 行）。"""
    project = make_project()
    room_e = Room("房间E", D("60"), readings={k: (v * 2)[:2] for k, v in project.rooms[0].readings.items()})
    project.rooms = [project.rooms[1], room_e]
    return project


# ---------------------------------------------------------------- 11 个测点（与模板相同）


def test_seven_sheets_in_order(wb_11):
    names = [ws.title.strip() for ws in wb_11.worksheets]
    assert names[0] == "氡" and names[1].startswith("甲醛") and names[-1].startswith("TVOC")
    assert len(names) == 7


def test_no_placeholder_or_formula_left(wb_11):
    for ws in wb_11.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if isinstance(cell.value, str):
                    assert "{{" not in cell.value, (ws.title, cell.coordinate)
                    assert not cell.value.startswith("="), (ws.title, cell.coordinate)
                    assert "靛粉蓝" not in cell.value


def test_header_fields(wb_11):
    radon, formaldehyde, ammonia, benzene, _ = _sheets(wb_11)
    assert radon["A1"].value == "示例公司\n室内空气中氡浓度检测记录"
    assert radon["B2"].value == "示例工程"
    assert radon["B3"].value == "示例委托单位"  # 氡表"委托单位"填委托单位（原表误填规范编号）
    assert radon["D3"].value == "2026.11.20"
    assert formaldehyde["A1"].value == COMPANY
    assert formaldehyde["A3"].value == "工程名称:示例工程"
    assert formaldehyde["H3"].value == "检测时间：2026.11.20  分析时间：2026.11.21"
    assert formaldehyde["I6"].value == "2026.11.01"
    assert ammonia["I4"].value == "靛酚蓝分光光度法"
    # 苯、甲苯、二甲苯共用一张谱图，TVOC 单独一张
    for ws in wb_11.worksheets[3:6]:
        assert (ws["B11"].value, ws["B13"].value) == ("PT-B-0", "PT-B-W")
    assert (wb_11.worksheets[6]["B11"].value, wb_11.worksheets[6]["B13"].value) == ("PT-T-0", "PT-T-W")


def test_empty_chromatogram_numbers_left_blank():
    project = make_project()
    project.chromatograms = {}
    ws = _build(project).worksheets[3]
    assert not ws["B11"].value and not ws["B13"].value


def test_all_cells_use_songti(wb_11):
    for ws in wb_11.worksheets:
        names = {c.font.name for c in ws._cells.values() if c.has_style}
        assert names == {render.FONT_NAME}, ws.title
    assert wb_11.worksheets[1]["A2"].font.b and wb_11.worksheets[1]["A2"].font.sz == 17  # 字号、加粗不变


def test_fits_one_page_when_points_are_few(wb_11):
    for ws in wb_11.worksheets:
        assert ws.sheet_properties.pageSetUpPr.fitToPage
        assert (ws.page_setup.fitToWidth, ws.page_setup.fitToHeight) == (1, 1)
        assert int(ws.page_setup.paperSize) == 9 and ws.page_setup.orientation == "portrait"


def test_many_points_span_pages_with_repeated_header():
    project = make_project()
    room = Room("大厅", D("9500"), points_override=14)  # ≥1000㎡ 手动设置点数
    room.readings = {k: (v * 3)[:14] for k, v in project.rooms[0].readings.items()}
    project.rooms += [room, Room("大厅2", D("9500"), points_override=14, readings={k: list(v) for k, v in room.readings.items()})]
    wb = _build(project)  # 共 39 点
    formaldehyde = wb.worksheets[1]
    assert (formaldehyde.page_setup.fitToWidth, formaldehyde.page_setup.fitToHeight) == (1, 0)
    assert formaldehyde.print_title_rows == "$1:$12"
    assert wb.worksheets[3].print_title_rows == "$1:$15"


def test_radon_values(wb_11):
    radon = wb_11.worksheets[0]
    assert [radon[f"A{r}"].value for r in (7, 17)] == [1, 11]
    assert radon["B7"].value == "房间A1号点"
    assert radon["B12"].value == "房间B"  # 单点房间直接用房间名
    assert radon["E9"].value == D("60.0") and radon["E9"].number_format == "0.0_ "  # 按录入的位数显示


def test_spectro_values_match_report(wb_11, project_11):
    ws = wb_11.worksheets[1]
    result = calc.calculate(project_11).pollutants["formaldehyde"]
    assert ws["F7"].value == D("2.75") and ws["H8"].value == D("0.014")
    assert ws["K7"].value == D("23.6") and ws["K8"].value == D("80.0")
    assert ws["C8"].value == 0  # 空白样品编号
    assert ws["A10"].value == 12  # 室外样品编号 = 测点数 + 1
    assert float(ws["H10"].value) == pytest.approx(float(round_to(result.detail.v0, 2)))
    assert float(ws["I10"].value) == pytest.approx(0.0019)  # 报告"室外"行
    assert ws["I10"].number_format == "0.0000_ "
    # 平均值按房间：与报告的房间取值相同
    assert [float(ws[c].value) for c in ("K13", "K18", "K19")] == pytest.approx([0.0191, 0.0182, 0.0185])
    assert float(ws["D13"].value) == pytest.approx(float(round_to(result.detail.points[0].mass_ug, 4)))
    assert ws["E10"].number_format == "0.0000_ "  # 原表为常规，用默认格式


def test_gc_values_use_v0_consistently(wb_11, project_11):
    ws = wb_11.worksheets[3]  # 苯
    result = calc.calculate(project_11).pollutants["benzene"]
    detail = result.detail
    assert ws["I10"].value == D("0.08") and ws["I12"].value == D("0.24")  # m0、mw（μg）
    assert ws["D10"].value == "组分量m0(μg)" and ws["D12"].value == "组分量mw(μg)"
    assert ws["M12"].value == "浓度Cw(mg/m3)"
    assert (ws["D15"].value, ws["I15"].value, ws["L15"].value) == (
        "样品组分量m(μg)", "样品浓度Cc(mg/m3)", "扣除室外后浓度(mg/m3)")
    assert float(ws["O12"].value) == pytest.approx(float(round_to(result.outdoor_value, 3)))  # 报告"室外"行
    assert float(ws["B16"].value) == pytest.approx(7.27)
    for i, p in enumerate(detail.points):
        r = 16 + i
        assert ws[f"D{r}"].value == p.mass_ug  # 录入的组分量，原样显示
        assert float(ws[f"I{r}"].value) == pytest.approx(float(round_to(p.std_conc, 3)))
        assert float(ws[f"L{r}"].value) == pytest.approx(float(round_to(p.final, 3)))
        # 表上的关系：Cc = (m − m0)/V0，扣除室外后 = Cc − Cw
        assert p.std_conc == (p.mass_ug - D("0.08")) / detail.v0
        assert p.final == p.std_conc - detail.outdoor_std_conc
    room_cells = [float(ws[c].value) for c in ("O16", "O21", "O22")]
    assert room_cells == pytest.approx([float(round_to(v, 3)) for v in result.room_values])
    assert "(m-m0)/V0" in ws["A27"].value and "附录D" in ws["A27"].value
    assert "附录E" in wb_11.worksheets[6]["A27"].value  # TVOC


def test_merges_11_points(wb_11):
    _, formaldehyde, _, benzene, _ = _sheets(wb_11)
    merged = _merged(formaldehyde)
    assert {"K13:K17", "K19:K23", "A13:B13", "I23:J23", "A24:A25", "B24:K25"} <= merged
    assert not any(m.startswith("K18") for m in merged)  # 单点房间不合并
    assert formaldehyde.print_area == "'甲醛原始记录'!$A$1:$K$29"
    assert {"O16:O20", "O22:O26", "A27:O30", "C31:O31", "A32:G32"} <= _merged(benzene)


# ---------------------------------------------------------------- 测点数与模板不同


def test_expand_to_17_points():
    wb = _build(_project_17())
    radon, formaldehyde, _, benzene, _ = _sheets(wb)
    delta = 6
    assert radon["A23"].value == 17 and radon["B23"].value == "房间D6号点"
    assert radon["A24"].value.startswith("检")  # 签字行下移
    assert "A24:F24" in _merged(radon) and "B23:D23" in _merged(radon)
    assert radon.print_area == "'氡'!$A$1:$F$26"

    assert formaldehyde["A10"].value == 18
    merged = _merged(formaldehyde)
    assert {"K19:K23", "K24:K29", "A29:B29", "D29:F29", "I29:J29"} <= merged
    assert {f"A{24 + delta}:A{25 + delta}", f"B{24 + delta}:K{25 + delta}"} <= merged
    assert formaldehyde[f"A{24 + delta}"].value == "备 注"
    assert formaldehyde[f"A{27 + delta}"].value == "分析、计算："
    assert formaldehyde.row_dimensions[29].height == formaldehyde.row_dimensions[23].height
    assert formaldehyde["K29"].border.bottom.style == "thin"

    assert {"O27:O32", f"A{27 + delta}:O{30 + delta}", f"A{32 + delta}:G{32 + delta}"} <= _merged(benzene)
    assert benzene[f"A{27 + delta}"].value.startswith("计算过程说明")
    assert benzene.print_area.endswith(f"$O${34 + delta}")


def test_shrink_to_3_points():
    project = _project_3()
    wb = _build(project)
    radon, formaldehyde, _, benzene, _ = _sheets(wb)
    delta = -8
    assert [radon[f"B{r}"].value for r in (7, 8, 9)] == ["房间B", "房间E1号点", "房间E2号点"]
    assert radon["A10"].value.startswith("检")
    assert radon.print_area == "'氡'!$A$1:$F$12"

    assert formaldehyde["A10"].value == 4
    merged = _merged(formaldehyde)
    assert "K14:K15" in merged and not any(m.startswith("K13") for m in merged)
    assert not any(int(m.split(":")[0][1:]) in range(16, 24) and m[0] in "DI" for m in merged)
    assert formaldehyde[f"A{24 + delta}"].value == "备 注"
    assert formaldehyde[f"A{27 + delta}"].value == "分析、计算："
    assert {f"A{24 + delta}:A{25 + delta}", f"B{24 + delta}:K{25 + delta}"} <= merged

    result = calc.calculate(project).pollutants["benzene"]
    assert float(benzene["O16"].value) == pytest.approx(float(round_to(result.room_values[0], 3)))
    assert float(benzene["O17"].value) == pytest.approx(float(round_to(result.room_values[1], 3)))
    assert "O17:O18" in _merged(benzene)
    assert benzene[f"A{27 + delta}"].value.startswith("计算过程说明")
    assert benzene[f"H{32 + delta}"].value == "审核："
    assert benzene["A19"].value.startswith("计算过程说明")


# ---------------------------------------------------------------- 模拟项目、文件


def test_real_project_has_no_watermark(wb_11, project_11):
    assert all(not ws.oddHeader.center.text for ws in wb_11.worksheets)
    assert render.raw_records_filename(project_11) == "SN2026-001_原始记录表.xlsx"


def test_simulated_project_watermark_and_prefix(tmp_path):
    project = make_project(simulated=True)
    path = render.write_raw_records(project, calc.calculate(project), COMPANY, tmp_path)
    assert path.name == "MN-SN2026-001_原始记录表.xlsx"
    wb = openpyxl.load_workbook(path)
    assert wb.properties.title == "MN-SN2026-001 原始记录表"
    for ws in wb.worksheets:
        assert ws.oddHeader.center.text == render.WATERMARK_TEXT


def test_company_required(project_11):
    with pytest.raises(ValueError, match="公司名称"):
        render.build_raw_records(project_11, calc.calculate(project_11), " ")


def test_saved_file_reopens_with_values(tmp_path, project_11):
    path = render.write_raw_records(project_11, calc.calculate(project_11), COMPANY, tmp_path)
    ws = openpyxl.load_workbook(path).worksheets[2]  # 氨
    assert float(ws["K13"].value) == pytest.approx(0.0813)
    assert float(ws["I10"].value) == pytest.approx(0.0330)
