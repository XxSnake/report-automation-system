"""室内空气检测：输出 7 张原始记录表（Excel，同一个工作簿）。

版式依据 `assets/raw_records_reference.xlsx`（现行记录表的脱敏副本，indoor-air.md §7）：
直接以它为模板，替换 {{占位符}}，按实际测点数扩展/删减数据行，再把 `calc.calculate` 的结果写入。

- 只填数、不计算（design.md §7）：单元格里写的是数值，不写 Excel 公式，保证与报告一致；
  计算值先按单元格显示位数用 `round_to`（GB/T 8170）修约后再写入，显示的数字就是修约后的值。
- 显示位数：模板单元格有明确数字格式（如 0.0000_ ）时沿用；模板为"常规"时，
  录入值按录入时的小数位显示，计算值用 `_DEFAULT_FORMATS` 中的默认格式（indoor-air.md §5.1）。
- 公司名称由本机设置提供（不入库），模拟项目带"模拟数据·仅供培训"页眉水印。
- 打印：字体统一为宋体；每张表缩放到一页宽，测点不太多时整张缩到一页，否则纵向分页并重复表头。
"""

from __future__ import annotations

import re
from copy import copy
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

import openpyxl
from openpyxl.utils import get_column_letter, range_boundaries
from openpyxl.workbook import Workbook
from openpyxl.worksheet.worksheet import Worksheet

from reportgen.common.rounding import round_to

from .calc import GCResult, PollutantResult, ProjectResult, SpectroResult
from .models import GCBlankOutdoor, GCParams, IndoorAirProject, SpectroBlankOutdoor, SpectroParams
from .standards import POLLUTANTS, Method, Pollutant

TEMPLATE = Path(__file__).parent / "assets" / "raw_records_reference.xlsx"
TEMPLATE_POINTS = 11  # 模板固定的测点行数
BLANK_SAMPLE_NO = 0  # 空白样品编号（与原表一致）；室外样品编号 = 室内测点数 + 1
WATERMARK_TEXT = "模拟数据·仅供培训"
FONT_NAME = "宋体"  # 记录表一律用宋体（用户确认，原表即为宋体）

# 打印：A4 纵向（模板 paperSize = 9）。整张表能以不小于 MIN_SCALE 的比例缩进一页时就缩成一页，
# 否则一页宽、纵向分页，并在每页重复表头行。
_A4_HEIGHT_IN = 11.69
_MIN_SCALE = 0.75

# 模板为"常规"格式的计算值所用的默认显示格式（待用户确认，indoor-air.md §9）
_CONC_SPECTRO = "0.0000_ "  # 甲醛、氨：含量、浓度，与同表其他浓度栏一致
_CONC_GC = "0.000_ "  # 色谱：浓度，与同表"扣除室外含量""平均值"栏一致


_EXPLAIN_ROWS = 4  # 色谱表"计算过程说明"合并区域的行数
_EXPLAIN_ROW_HEIGHT = 22.5  # 原为 14.25～15.75；6 行文字需要约 88 磅


@dataclass(frozen=True)
class _Layout:
    first_row: int  # 第 1 个测点所在行
    average_col: str | None  # "平均值"列（按房间纵向合并），氡表没有


_LAYOUTS = {
    Method.RADON: _Layout(first_row=7, average_col=None),
    Method.SPECTRO: _Layout(first_row=13, average_col="K"),
    Method.GC: _Layout(first_row=16, average_col="O"),
}


# ---------------------------------------------------------------- 对外接口


def raw_records_filename(project: IndoorAirProject) -> str:
    """输出文件名：报告编号（模拟项目带 MN- 前缀）+ 原始记录表。"""
    stem = project.output_report_no if project.info.report_no else project.id
    return re.sub(r'[\\/:*?"<>|]', "_", stem) + "_原始记录表.xlsx"


def build_raw_records(
    project: IndoorAirProject, result: ProjectResult, company: str, template: Path | str = TEMPLATE
) -> Workbook:
    """生成 7 张原始记录表。`result` 为 `calc.calculate(project)` 的结果；`company` 取自本机设置。"""
    if not company.strip():
        raise ValueError("未设置公司名称：请在本机设置 data/settings.json 中填写 company")
    if len(result.points) != len(project.sample_points()):
        raise ValueError("计算结果与项目的测点不一致，请重新计算")
    wb = openpyxl.load_workbook(template)
    if len(wb.worksheets) != len(POLLUTANTS):
        raise ValueError(f"原始记录表模板应有 {len(POLLUTANTS)} 张表，实际为 {len(wb.worksheets)} 张")

    groups = _room_groups([p.room_index for p in result.points])
    for ws, pollutant in zip(wb.worksheets, POLLUTANTS):
        if not ws.title.startswith(pollutant.name):
            raise ValueError(f"模板第 {POLLUTANTS.index(pollutant) + 1} 张表应为{pollutant.name}，实际为“{ws.title}”")
        layout = _LAYOUTS[pollutant.method]
        _resize_point_rows(ws, layout, len(result.points), groups)
        _replace_placeholders(ws, _placeholders(project, pollutant, company))
        pr = result.pollutants[pollutant.key]
        if pollutant.method is Method.RADON:
            _fill_radon(ws, layout, result, pr)
        elif pollutant.method is Method.SPECTRO:
            _fill_spectro(ws, layout, project, result, pr, groups)
        else:
            _fill_gc(ws, layout, project, result, pr, groups)
        if project.simulated:
            _add_watermark(ws)
        _use_font(ws, FONT_NAME)
        _fit_to_page(ws, layout)

    props = wb.properties
    props.creator = "reportgen"
    props.lastModifiedBy = None
    props.title = f"{project.output_report_no} 原始记录表"
    props.subject = WATERMARK_TEXT if project.simulated else None
    return wb


def write_raw_records(
    project: IndoorAirProject, result: ProjectResult, company: str, out_dir: Path | str
) -> Path:
    """生成并保存到 out_dir（建议用不入库的 output/），返回文件路径。"""
    wb = build_raw_records(project, result, company)
    path = Path(out_dir) / raw_records_filename(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


# ---------------------------------------------------------------- 各表填数


def _fill_radon(ws: Worksheet, layout: _Layout, result: ProjectResult, pr: PollutantResult) -> None:
    for i, (point, value) in enumerate(zip(result.points, pr.point_values)):
        r = layout.first_row + i
        ws[f"A{r}"] = point.number
        ws[f"B{r}"] = point.label
        _put_input(ws[f"E{r}"], value)


def _fill_spectro(
    ws: Worksheet,
    layout: _Layout,
    project: IndoorAirProject,
    result: ProjectResult,
    pr: PollutantResult,
    groups: list[tuple[int, int]],
) -> None:
    detail: SpectroResult = pr.detail
    params: SpectroParams = project.params[pr.pollutant.key]
    bo: SpectroBlankOutdoor = project.blank_outdoor[pr.pollutant.key]
    env = project.environment
    _put_input(ws["F7"], params.factor)  # 计算因子 B
    _put_input(ws["K7"], env.temp_c)  # 温度
    _put_input(ws["K8"], env.pressure_kpa)  # 气压
    ws["C8"] = BLANK_SAMPLE_NO  # 空白样品编号
    _put_input(ws["H8"], bo.blank_abs)  # Ak
    ws["A10"] = len(result.points) + 1  # 室外样品编号
    _put_input(ws["C10"], bo.outdoor_abs)  # Aw
    _put_calc(ws["E10"], detail.outdoor_mass_ug, _CONC_SPECTRO)  # mw
    _put_calc(ws["H10"], detail.v0)  # Vw
    _put_calc(ws["I10"], detail.outdoor_conc)  # Cw
    for i, (point, p) in enumerate(zip(result.points, detail.points)):
        r = layout.first_row + i
        ws[f"A{r}"] = point.number
        _put_input(ws[f"C{r}"], p.absorbance)  # A
        _put_calc(ws[f"D{r}"], p.mass_ug, _CONC_SPECTRO)  # m
        _put_calc(ws[f"G{r}"], detail.v0)  # V
        _put_calc(ws[f"H{r}"], p.conc, _CONC_SPECTRO)  # C′
        _put_calc(ws[f"I{r}"], p.actual, _CONC_SPECTRO)  # Cs
    _fill_averages(ws, layout, pr, groups, _CONC_SPECTRO)


def _fill_gc(
    ws: Worksheet,
    layout: _Layout,
    project: IndoorAirProject,
    result: ProjectResult,
    pr: PollutantResult,
    groups: list[tuple[int, int]],
) -> None:
    detail: GCResult = pr.detail
    params: GCParams = project.params[pr.pollutant.key]
    bo: GCBlankOutdoor = project.blank_outdoor[pr.pollutant.key]
    env = project.environment
    _put_input(ws["D9"], env.temp_c)
    _put_input(ws["N9"], env.pressure_kpa)
    _put_input(ws["I10"], bo.blank)  # 空白样品报告含量
    _put_input(ws["I12"], bo.outdoor)  # 室外样品报告含量
    # 室外样品一栏改为标准状态浓度（= 报告"室外"行取值），见 indoor-air.md §5.1
    ws["M12"] = "标准状态浓度(mg/m3)"
    _put_calc(ws["O12"], detail.outdoor_std_conc, _CONC_GC)
    for i, (point, p) in enumerate(zip(result.points, detail.points)):
        r = layout.first_row + i
        ws[f"A{r}"] = point.number
        _put_calc(ws[f"B{r}"], detail.v0)  # V0
        _put_input(ws[f"D{r}"], p.reported)  # 样品报告含量
        _put_calc(ws[f"I{r}"], p.actual, _CONC_GC)  # 样品实际含量（名义体积下）
        _put_calc(ws[f"L{r}"], p.final, _CONC_GC)  # 扣除室外含量（标准状态，= 报告取值）
    _fill_averages(ws, layout, pr, groups, _CONC_GC)

    explain_row = layout.first_row + len(result.points)
    ws[f"A{explain_row}"] = gc_explanation(pr.pollutant, params.nominal_volume_l)
    # 说明由原来的 4 行增加到 6 行：合并区域（4 行）加高，避免文字被截断
    for r in range(explain_row, explain_row + _EXPLAIN_ROWS):
        ws.row_dimensions[r].height = _EXPLAIN_ROW_HEIGHT


def gc_explanation(pollutant: Pollutant, nominal_volume_l: Decimal) -> str:
    """色谱表"计算过程说明"：按 GB 50325-2020 附录 D/E 用 V0 计算后的写法。"""
    source = "TVOC含量" if pollutant.key == "tvoc" else "苯、甲苯、二甲苯含量"
    appendix = "E" if pollutant.key == "tvoc" else "D"
    vn = _plain(nominal_volume_l)
    return (
        "计算过程说明：\n"
        f"（1）报告含量(mg/m3)：见所附色谱分析报告中“{source}”（按采样体积{vn}L计）；\n"
        "（2）样品实际含量(mg/m3)=样品报告含量-空白样品报告含量；\n"
        f"（3）室外样品标准状态浓度(mg/m3)=室外样品实际含量×{vn}/V0；\n"
        f"（4）扣除室外含量(mg/m3)=样品实际含量×{vn}/V0-室外样品标准状态浓度；\n"
        f"注：V0为标准采样体积(L)，按GB 50325-2020附录{appendix}换算到标准状态。"
    )


def _fill_averages(
    ws: Worksheet, layout: _Layout, pr: PollutantResult, groups: list[tuple[int, int]], default_fmt: str
) -> None:
    for (start, _), value in zip(groups, pr.room_values):
        _put_calc(ws[f"{layout.average_col}{layout.first_row + start}"], value, default_fmt)


# ---------------------------------------------------------------- 占位符、水印


def _fmt_date(d: date | None) -> str:
    """日期写法（待用户确认，indoor-air.md §9）。"""
    return "" if d is None else f"{d.year}.{d.month:02d}.{d.day:02d}"


def _placeholders(project: IndoorAirProject, pollutant: Pollutant, company: str) -> dict[str, str]:
    info = project.info
    params = project.params[pollutant.key]
    values = {
        "company": company,
        "project_name": info.project_name,
        "client": info.client,
        "test_date": _fmt_date(info.test_date),
        "analysis_date": _fmt_date(info.analysis_date),
        "instrument_model": params.instrument.model,
        "instrument_serial": params.instrument.serial,
    }
    if isinstance(params, (SpectroParams, GCParams)):
        values["curve_date"] = _fmt_date(params.curve_date)
    if isinstance(params, GCParams):
        chromatogram = project.chromatogram_for(pollutant.key)  # 苯系物共用一张谱图
        values |= {
            "td_instrument_model": params.desorber.model,
            "td_instrument_serial": params.desorber.serial,
            "chromatogram_blank": chromatogram.blank,
            "chromatogram_outdoor": chromatogram.outdoor,
        }
    return values


_PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")


def _replace_placeholders(ws: Worksheet, values: dict[str, str]) -> None:
    for row in ws.iter_rows():
        for cell in row:
            if isinstance(cell.value, str) and "{{" in cell.value:

                def sub(m: re.Match) -> str:
                    if m.group(1) not in values:
                        raise ValueError(f"模板“{ws.title}”{cell.coordinate} 有未知的占位符 {m.group(0)}")
                    return values[m.group(1)]

                cell.value = _PLACEHOLDER.sub(sub, cell.value)


def _add_watermark(ws: Worksheet) -> None:
    """模拟项目：每页页眉印"模拟数据·仅供培训"（页眉能打印出来；Excel 的背景图片不打印）。"""
    for header in (ws.oddHeader, ws.evenHeader, ws.firstHeader):
        header.center.text = WATERMARK_TEXT
        header.center.size = 20
        header.center.font = "宋体,Bold"
        header.center.color = "FF0000"


# ---------------------------------------------------------------- 字体、打印


def _use_font(ws: Worksheet, name: str) -> None:
    """全部单元格改用指定字体，字号、加粗等保持不变。"""
    for cell in ws._cells.values():
        if cell.has_style and cell.font.name != name:
            font = copy(cell.font)
            font.name = name
            cell.font = font


def _content_height_pt(ws: Worksheet) -> float:
    """打印区域的总行高（磅）。"""
    _, min_row, _, max_row = range_boundaries(ws.print_area.split("!")[-1].replace("$", ""))
    default = ws.sheet_format.defaultRowHeight or 15
    return sum(ws.row_dimensions[r].height or default for r in range(min_row, max_row + 1))


def _fit_to_page(ws: Worksheet, layout: _Layout) -> None:
    """一页宽；能以不小于 _MIN_SCALE 的比例放进一页时整张缩成一页，否则纵向分页并重复表头。"""
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    margins = ws.page_margins
    printable = (_A4_HEIGHT_IN - margins.top - margins.bottom) * 72
    if _content_height_pt(ws) * _MIN_SCALE <= printable:
        ws.page_setup.fitToHeight = 1
    else:
        ws.page_setup.fitToHeight = 0  # 不限页数
        ws.print_title_rows = f"1:{layout.first_row - 1}"


# ---------------------------------------------------------------- 写数值


def _decimals_of(fmt: str) -> int | None:
    """数字格式的小数位：'0.0000_ ' → 4，'0' → 0，'General' → None。"""
    m = re.match(r"^0(?:\.(0+))?(?:_ )?$", fmt)
    if not m:
        return None
    return len(m.group(1) or "")


def _put_calc(cell, value: Decimal, default_fmt: str | None = None) -> None:
    """计算值：沿用模板的数字格式（模板为常规时用 default_fmt），按显示位数修约后写入。"""
    if _decimals_of(cell.number_format) is None:
        if default_fmt is None:
            raise ValueError(f"{cell.coordinate} 没有数字格式，需要指定默认格式")
        cell.number_format = default_fmt
    cell.value = round_to(value, _decimals_of(cell.number_format))


def _put_input(cell, value: Decimal | None) -> None:
    """录入值：模板有数字格式时沿用；为常规时按录入的小数位显示（60.0 显示为 60.0）。"""
    if value is None:
        cell.value = None
        return
    decimals = _decimals_of(cell.number_format)
    if decimals is None:
        exp = value.as_tuple().exponent
        decimals = -exp if isinstance(exp, int) and exp < 0 else 0
        cell.number_format = ("0." + "0" * decimals if decimals else "0") + "_ "
        cell.value = value
    else:
        cell.value = round_to(value, decimals)


def _plain(d: Decimal) -> str:
    """10 → "10"，9.50 → "9.5"。"""
    return format(d.normalize(), "f")


# ---------------------------------------------------------------- 按测点数调整行


def _room_groups(room_of_point: list[int]) -> list[tuple[int, int]]:
    """把测点按房间分组：[(该房间第 1 个测点的序号（从 0 起）, 点数), ...]。测点按房间连续排列。"""
    groups: list[tuple[int, int]] = []
    for i, room in enumerate(room_of_point):
        if i > 0 and room == room_of_point[i - 1]:
            start, count = groups[-1]
            groups[-1] = (start, count + 1)
        else:
            groups.append((i, 1))
    return groups


def _resize_point_rows(ws: Worksheet, layout: _Layout, points: int, groups: list[tuple[int, int]]) -> None:
    """把模板的 11 行测点区调整为 points 行。

    数据区下方的内容（备注、计算过程说明、签字行）整体上移/下移，连同合并单元格、行高、打印区域；
    每个测点行复制模板第 1 个测点行的格式和横向合并；"平均值"列按房间纵向合并。
    """
    first, old = layout.first_row, TEMPLATE_POINTS
    last = first + old - 1
    delta = points - old
    max_col = ws.max_column

    # 1. 记下模板测点行的格式、横向合并、行高
    row_styles = {c: copy(ws._cells[(first, c)]._style) for c in range(1, max_col + 1) if (first, c) in ws._cells}
    row_merges = [(m.min_col, m.max_col) for m in ws.merged_cells.ranges if m.min_row == m.max_row == first]
    heights = [ws.row_dimensions[r].height for r in range(first, last + 1)]

    # 2. 去掉数据区内的合并和单元格
    for m in list(ws.merged_cells.ranges):
        if m.min_row <= last and m.max_row >= first:
            if m.min_row < first or m.max_row > last:
                raise ValueError(f"模板“{ws.title}”的合并区域 {m.coord} 跨过了测点区，无法扩展")
            ws.merged_cells.remove(m)
    for key in [k for k in ws._cells if first <= k[0] <= last]:
        del ws._cells[key]

    # 3. 下方内容整体移动
    if delta:
        below = [(k, ws._cells.pop(k)) for k in [k for k in ws._cells if k[0] > last]]
        for (r, c), cell in below:
            cell.row = r + delta
            ws._cells[(r + delta, c)] = cell
        for m in ws.merged_cells.ranges:
            if m.min_row > last:
                m.shift(row_shift=delta)
        below_heights = {r: ws.row_dimensions[r].height for r in list(ws.row_dimensions) if r > last}
        for r in below_heights:
            del ws.row_dimensions[r]
        for r, h in below_heights.items():
            ws.row_dimensions[r + delta].height = h
        _shift_print_area(ws, delta)

    # 4. 生成测点行：格式、行高、横向合并
    for i in range(points):
        r = first + i
        ws.row_dimensions[r].height = heights[min(i, old - 1)]
        for c1, c2 in row_merges:
            ws.merge_cells(start_row=r, start_column=c1, end_row=r, end_column=c2)
        _apply_styles(ws, r, row_styles)

    # 5. "平均值"列按房间纵向合并
    if layout.average_col:
        col = openpyxl.utils.column_index_from_string(layout.average_col)
        for start, count in groups:
            if count > 1:
                ws.merge_cells(start_row=first + start, start_column=col, end_row=first + start + count - 1, end_column=col)
        for i in range(points):
            ws._cells[(first + i, col)]._style = copy(row_styles[col])


def _apply_styles(ws: Worksheet, row: int, styles: dict[int, object]) -> None:
    for c, style in styles.items():
        cell = ws._cells.get((row, c)) or ws.cell(row, c)
        cell._style = copy(style)


def _shift_print_area(ws: Worksheet, delta: int) -> None:
    if not ws.print_area:
        return
    area = ws.print_area.split("!")[-1].replace("$", "")
    min_col, min_row, max_col, max_row = range_boundaries(area)
    ws.print_area = f"{get_column_letter(min_col)}{min_row}:{get_column_letter(max_col)}{max_row + delta}"

