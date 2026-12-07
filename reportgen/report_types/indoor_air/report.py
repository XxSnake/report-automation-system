"""室内空气检测：输出检验检测报告（Word）。

版式依据 `assets/report_reference.docx`（现行报告的脱敏副本，indoor-air.md §7.1）：直接以它为模板，
替换 {{占位符}}，按项目重建抽样数量表和结果表，再做几处固定修正。原始记录表（Excel）在 `render.py`。

- 只填数、不计算（design.md §7）：数字全部来自 `calc.calculate`，按各检测项目的保留位数用
  `round_to`（GB/T 8170）修约后写入；抽样数量来自 `sampling.sampling_summary`，限值来自 `standards`。
- 占位符可能跨多个 run，替换时整段拼接后再写回，保留第一个 run 的格式；输出中不得残留 "{{"。
- 公司信息（名称、地址、邮编、电话、传真、Logo）和项目数据里没有的仪器编号来自本机设置（不入库）。
  缺少时报错（`models.ValidationError`，逐条中文提示）；Logo 未配置时保留模板占位图，只给提示。
- 结论固定为"符合"（indoor-air.md §4）；按限值核对的超标项作为警告返回给调用方，不改写结论。
- 模拟项目：页眉中加斜向文字水印"模拟数据·仅供培训"（每页都打印），报告编号加 MN- 前缀。
"""

from __future__ import annotations

import copy
from decimal import Decimal
from pathlib import Path

import docx
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph
from lxml import etree

from reportgen.common import docx_report as wr
from reportgen.common.docx_report import (  # noqa: F401  ReportOutput、fmt_date 沿用本模块的名称
    W_P,
    W_TR,
    CoverLayout,
    ReportOutput,
    fmt_date,
)
from reportgen.common.rounding import round_to
from reportgen.common.settings import Settings
from reportgen.common.storage import DEFAULT_DATA_DIR

from .calc import ProjectResult, exceedances
from .models import REPORT_TYPE, IndoorAirProject, ValidationError, default_params, report_no_prefix
from .render import WATERMARK_TEXT
from .sampling import BandCount, sampling_summary
from .standards import POLLUTANTS, BuildingClass

TEMPLATE = Path(__file__).parent / "assets" / "report_reference.docx"

# 项目数据里没有、长期固定的仪器编号，放在本机设置 report_types.indoor_air.report_instruments 中
REPORT_INSTRUMENTS: tuple[tuple[str, str], ...] = (
    ("sampler", "双气路恒流大气采样仪"),
    ("balance", "电子分析天平"),
    ("barometer", "空盒气压表"),
)
# 取自项目参数的仪器编号：(占位符, 仪器名称, 检测项目, 取 instrument 还是 desorber)
_PROJECT_INSTRUMENTS: tuple[tuple[str, str, tuple[str, ...], str], ...] = (
    ("serial_gc", "气相色谱仪", ("benzene", "toluene", "xylene", "tvoc"), "instrument"),
    ("serial_desorber", "全自动热解析仪", ("benzene", "toluene", "xylene", "tvoc"), "desorber"),
    ("serial_spectro", "可见分光光度计", ("formaldehyde", "ammonia"), "instrument"),
    ("serial_radon", "测氡仪", ("radon",), "instrument"),
)

# 封面"工程名称""委托单位""检测类别"三栏：标签从版心左边 1400 缇开始，值从标签（5 个四号字）之后开始，
# 下划线用带下划线的制表符画到同一个右端，三栏（含换行）的下划线起止都对齐（用户 2026-12-01 要求）。
# 右端 8400 缇："民用建筑工程室内环境空气污染物浓度检测"（19 字）放得下，不换行。
COVER = CoverLayout(label_start=1400)  # 下划线右端用公共默认值，三种报告一致
_COVER_LABEL_START = COVER.label_start
_COVER_VALUE_START = COVER.value_start
_COVER_LINE_END = COVER.line_end
_COVER_LINE_EM = COVER.line_em
_COVER_TEMPLATE_LINES = 4  # 模板中三栏共 4 行（工程名称 2 行）；行数变化时增减封面下方的空行，封面总高度不变
_COVER_BLANKS_PER_LINE = 2  # 一行名称（14 磅、1.5 倍行距）约等于 2 个空段落（10.5 磅）


# ---------------------------------------------------------------- 对外接口


def report_filename(project: IndoorAirProject) -> str:
    """输出文件名：就是报告编号（模拟项目带 MN- 前缀），如 XX-KQHJ-2026-022.docx（用户 2026-12-01 要求；
    原始记录表的文件名不变）。没填报告编号时用项目编号。"""
    stem = project.output_report_no if project.info.report_no else project.id
    return wr.safe_filename(stem) + ".docx"


def report_instruments(settings: Settings) -> dict[str, str]:
    """本机设置中的固定仪器编号：{"sampler": ..., "balance": ..., "barometer": ...}。"""
    return dict(settings.report_types.get(REPORT_TYPE, {}).get("report_instruments", {}))


def set_report_instruments(settings: Settings, **serials: str) -> None:
    """设置固定仪器编号（之后用 `save_settings` 写入文件），如 set_report_instruments(s, sampler="A-01")。"""
    unknown = set(serials) - {key for key, _ in REPORT_INSTRUMENTS}
    if unknown:
        raise ValueError(f"未知的仪器：{'、'.join(sorted(unknown))}")
    settings.section(REPORT_TYPE).setdefault("report_instruments", {}).update(serials)


def setup_problems(settings: Settings, data_root: Path | str = DEFAULT_DATA_DIR) -> list[str]:
    """本机设置还缺哪些长期固定的信息（项目列表页的首次使用提示）：公司信息、固定仪器编号、
    各检测项目的仪器编号、Logo。全部填好后为空列表。"""
    return list(settings.missing_company_fields()) + type_setup_problems(settings) + wr.missing_logos(settings, data_root)


def type_setup_problems(settings: Settings) -> list[str]:
    """本报告类型自己的设置还缺哪些（不含公司信息和 Logo，这两项各报告类型共用）。"""
    problems = []
    if not report_no_prefix(settings):
        problems.append("报告编号前缀")
    fixed = report_instruments(settings)
    problems += [f"{name}编号" for key, name in REPORT_INSTRUMENTS if not fixed.get(key, "").strip()]
    params = default_params(settings)
    for _, name, keys, attr in _PROJECT_INSTRUMENTS:
        if not any(getattr(params[key], attr).serial.strip() for key in keys):
            problems.append(f"{name}编号")
    return problems


def report_problems(
    project: IndoorAirProject, settings: Settings, data_root: Path | str = DEFAULT_DATA_DIR
) -> tuple[list[str], list[str]]:
    """输出报告前的检查（不生成文档）：(错误, 提示)。

    错误为输出报告必需而缺少的公司信息、项目信息、仪器编号，Logo 文件不存在等（与 `build_report` 报的相同）；
    提示为 Logo 未配置等不影响输出的问题。录入数据本身的校验见 `models.validate`。界面的"预览与导出"页用。
    """
    errors: list[str] = []
    notices: list[str] = []
    try:
        _placeholders(project, settings)
    except ValidationError as e:
        errors += e.errors
    try:
        notices += _logos(settings, data_root)[1]
    except ValidationError as e:
        errors += e.errors
    return errors, notices


def build_report(
    project: IndoorAirProject,
    result: ProjectResult,
    settings: Settings,
    data_root: Path | str = DEFAULT_DATA_DIR,
    template: Path | str = TEMPLATE,
) -> ReportOutput:
    """生成检验检测报告。`result` 为 `calc.calculate(project)` 的结果；Logo 的相对路径相对于 data_root。

    公司信息、项目信息、仪器编号缺少时抛出 `models.ValidationError`（逐条中文提示）。
    """
    if len(result.points) != len(project.sample_points()):
        raise ValueError("计算结果与项目的测点不一致，请重新计算")
    values = _placeholders(project, settings)  # 缺少信息时报错
    logos, notices = _logos(settings, data_root)
    try:
        summary = sampling_summary(project.rooms, project.sampling_bands)
    except ValueError as e:
        raise ValidationError([str(e)]) from None
    building_class = project.info.building_class

    doc = docx.Document(str(template))
    body = doc.element.body
    _fill_cover(body, project.info.project_name, project.info.client)
    _fix_template(body, building_class)
    wr.fill_signature(body, _SIGN_SLOTS, _SIGN_LABELS)
    # 封面单独一节、不计页数，声明页为第 1 页（用户 2026-12-01 确定）
    wr.cover_own_section(doc, _paragraph(body, lambda t: t.strip() == "声明", "“声明”标题"))
    _fill_sampling_table(_table_starting_with(body, "抽样数量"), summary, len(result.points))
    _fill_result_table(_table_starting_with(body, "测点编号"), project, result)

    wr.fill_placeholders(doc, values)
    header = doc.sections[-1].header.part
    # “共 N 页”为本节页数（不含封面）；缓存值写估计的页数，供不重新计算域的软件显示
    wr.use_page_count_field(header.element, cached="6", field_name="SECTIONPAGES",
                            display=str(estimated_pages(len(result.points))))
    # 封面不要页眉下方的横线（“页眉”样式自带下边框）；正文的页眉保留（用户 2026-12-01 要求）
    wr.remove_header_line(doc.sections[0].first_page_header.paragraphs)
    for key, path in logos.items():
        wr.replace_logo(doc.part if key == "cover_logo" else header, path)
    if project.simulated:
        for i, hdr in enumerate((doc.sections[-1].header, doc.sections[0].first_page_header)):
            wr.add_watermark(hdr.part.element, shape_id=i + 1, watermark=WATERMARK_TEXT)
    wr.clean_metadata(doc, f"{project.output_report_no} 检验检测报告", WATERMARK_TEXT if project.simulated else "")

    wr.check_no_placeholders(doc)
    return ReportOutput(doc, warnings=exceedances(project, result), notices=notices)


def estimated_pages(point_count: int) -> int:
    """正文（不含封面）的估计页数：声明至抽样数量 4 页，结果表约 30 行一页（模板 11 个测点为 1 页）。
    只用作“共 N 页”域的缓存值，Word 打开时按实际排版重新计算。"""
    return 4 + max(1, -(-(point_count + 1) // 30))


def write_report(
    project: IndoorAirProject,
    result: ProjectResult,
    settings: Settings,
    out_dir: Path | str,
    data_root: Path | str = DEFAULT_DATA_DIR,
) -> ReportOutput:
    """生成并保存到 out_dir（建议用不入库的 output/），返回值的 path 为文件路径。"""
    output = build_report(project, result, settings, data_root)
    path = Path(out_dir) / report_filename(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    output.document.save(str(path))
    output.path = path
    return output


# ---------------------------------------------------------------- 占位符的值


def _placeholders(project: IndoorAirProject, settings: Settings) -> dict[str, str]:
    company, errors = wr.company_placeholders(settings)
    info = project.info
    for label, value in (
        ("报告编号", info.report_no),
        ("工程名称", info.project_name),
        ("工程地址", info.project_address),
        ("委托单位", info.client),
    ):
        if not value.strip():
            errors.append(f"项目信息未填写{label}")
    inspectors = [name.strip() for name in info.inspectors if name.strip()]
    if not inspectors:
        errors.append("项目信息未填写检测人员")
    for label, value in (("检测日期", info.test_date), ("报告日期", info.report_date)):
        if value is None:
            errors.append(f"项目信息未填写{label}")
    if info.building_class is None:
        errors.append("未选择工程类别（Ⅰ类/Ⅱ类）")

    serials: dict[str, str] = {}
    fixed = report_instruments(settings)
    for key, name in REPORT_INSTRUMENTS:
        serials[f"serial_{key}"] = fixed.get(key, "").strip()
        if not serials[f"serial_{key}"]:
            errors.append(f"本机设置未填写{name}编号")
    for placeholder, name, keys, attr in _PROJECT_INSTRUMENTS:
        found = []  # 几个检测项目的仪器编号不同时都列出
        for key in keys:
            serial = getattr(project.params[key], attr).serial.strip()
            if serial and serial not in found:
                found.append(serial)
        serials[placeholder] = "、".join(found)
        if not found:
            errors.append(f"仪器参数未填写{name}编号")
    if errors:
        raise ValidationError(errors)

    participants = {role: (getattr(info.participants, attr).strip() or "/") for role, attr in (
        ("builder", "owner"),
        ("designer", "designer"),
        ("supervisor", "supervisor"),
        ("constructor", "contractor"),
    )}
    return {
        **company,
        "report_no": project.output_report_no,
        "project_name": info.project_name,
        "project_address": info.project_address,
        "client": info.client,
        **participants,
        "inspectors": "、".join(inspectors),
        "test_date": fmt_date(info.test_date),
        "report_date": fmt_date(info.report_date),
        **serials,
    }


def _logos(settings: Settings, data_root: Path | str) -> tuple[dict[str, Path], list[str]]:
    return wr.logo_files(settings, data_root)


_paragraph = wr.find_paragraph
_text = wr.text
_is_blank = wr.is_blank
_replace_literal = wr.replace_literal


# ---------------------------------------------------------------- 模板中的固定修正


# 声明第 6 条（用户 2026-12-01 确定）
STATEMENT_6 = (
    "本检验检测报告所涉及的现场抽样、采样及检测工作，由本公司按照委托要求和适用的检测标准实施，"
    "检测点位、数量及检测结果以本报告所列内容为准。本检验检测结果仅对本次检测时所抽检房间的室内环境状况负责。"
)


def _fix_template(body: etree._Element, building_class: BuildingClass) -> None:
    label = building_class.label  # "Ⅰ类" / "Ⅱ类"
    wr.apply_replacements(body, [
        # 结论、结果表标题中的工程类别（模板写死为Ⅱ类）；结果表"标准"行在 _fill_result_table 中处理
        (lambda t: "检测结果均符合" in t, "Ⅱ类", label, "结论"),
        (lambda t: t.strip() == "Ⅱ类民用建筑工程室内环境污染物浓度值", "Ⅱ类", label, "结果表标题"),
        # 原报告的已知问题（indoor-air.md §5）
        (lambda t: "靛粉蓝" in t, "靛粉蓝", "靛酚蓝", "氨的检测方法"),
        (lambda t: t.strip() == "（此页以下正文）", "（此页以下正文）", "（此页以下无正文）", "末页结束语"),
        # 检测依据去掉 GB/T16129-1995（用户 2026-12-01 要求）：第 3 页表格；第 4 页列表见下
        (lambda t: t.startswith("GB50325-2020、T/CECS 569-2019"), "、GB/T16129-1995", "", "第 3 页检测依据"),
        (lambda t: t.strip().startswith("5.") and "设计图纸及相关技术资料" in t, "5.", "4.", "第 4 页检测依据序号"),
    ])
    # 声明第 1、4、6 条（用户 2026-12-01 确定的写法），"声明"段前分页、上方不空行
    wr.fix_statement(body, STATEMENT_6)

    gb16129 = _paragraph(body, lambda t: t.strip().startswith("4.") and "GB/T16129-1995" in t, "第 4 页检测依据第 4 条")
    body.remove(gb16129)

    # 结果表标题与表格在同一页
    title = _paragraph(body, lambda t: t.strip().endswith("民用建筑工程室内环境污染物浓度值"), "结果表标题")
    Paragraph(title, None).paragraph_format.keep_with_next = True

    # 第 5 页原来靠空段落把"检测方法及抽样数量"挤到下一页，工程概况变长时会错位；改为段前分页
    wr.page_break_before(body, _paragraph(body, lambda t: t.strip() == "检测方法及抽样数量", "“检测方法及抽样数量”标题"))


# 签字区（用户 2026-12-01 要求，与现行报告一致）："签字："后三条签名横线，"批准""审核""主检"居中在各自横线下方。
# 横线位置按现行报告量取：版心宽 9638 缇，三段分别约占 13%～33%、42%～63%、73%～94%。
_SIGN_SLOTS = wr.sign_slots(9638)  # ((1224, 3132), (4048, 6072), (7036, 9060))，缇，距版心左边
_SIGN_LABELS = wr.SIGN_LABELS


# ---------------------------------------------------------------- 封面工程名称


def split_cover_name(name: str, capacity: float = _COVER_LINE_EM) -> list[str]:
    """把封面栏目的值按行宽分行；一行放得下就只有一行（空值也是一行）。"""
    return wr.split_cover_name(name, capacity)


def _fill_cover(body: etree._Element, project_name: str, client: str) -> None:
    """封面三栏（用户 2026-12-01 要求）：下划线起止对齐；文字从下划线起点左对齐；
    一行放得下只有一条下划线，放不下换行，续行下划线画到同一右端。"""
    name_p = _paragraph(body, lambda t: t.startswith("工程名称：{{project_name}}"), "封面工程名称")
    second = name_p.getnext()  # 模板的第二行（空下划线），统一重新生成
    if second is None or second.tag != W_P or _text(second).strip():
        raise RuntimeError("报告模板与预期不符：封面工程名称第二行不是空格下划线")
    body.remove(second)
    client_p = _paragraph(body, lambda t: t.startswith("委托单位："), "封面委托单位")
    category = _paragraph(body, lambda t: t.startswith("检测类别"), "封面检测类别")
    category_text = _text(category).split("：", 1)[1].strip()

    lines = len(wr.fill_cover_field(name_p, "工程名称：", project_name, COVER))
    lines += len(wr.fill_cover_field(client_p, "委托单位：", client, COVER))
    lines += len(wr.fill_cover_field(category, "检测类别：", category_text, COVER))
    # 封面总高度不变：每多一行，去掉"检测类别"与 Logo 之间相应的空段落；每少一行，补上空段落
    wr.keep_cover_height(body, category, (lines - _COVER_TEMPLATE_LINES) * _COVER_BLANKS_PER_LINE)


# ---------------------------------------------------------------- 表格


_table_starting_with = wr.table_starting_with
_cells = wr.cells
_set_cell_text = wr.set_cell_text
_set_row_props = wr.set_row_props


def _set_width(tc: etree._Element, twips: int, span: int | None = None) -> None:
    tc_pr = tc.find(qn("w:tcPr"))
    tc_pr.find(qn("w:tcW")).set(qn("w:w"), str(twips))
    grid_span = tc_pr.find(qn("w:gridSpan"))
    if span is not None and span > 1:
        if grid_span is None:
            grid_span = etree.Element(qn("w:gridSpan"))
            tc_pr.find(qn("w:tcW")).addnext(grid_span)
        grid_span.set(qn("w:val"), str(span))
    elif grid_span is not None:
        tc_pr.remove(grid_span)


def _vmerge(tc: etree._Element) -> str | None:
    """"restart"、"continue" 或 None（不合并）。"""
    vm = tc.find(qn("w:tcPr") + "/" + qn("w:vMerge"))
    if vm is None:
        return None
    return vm.get(qn("w:val")) or "continue"


def _number(value: Decimal, decimals: int) -> str:
    """修约后的数值文字（GB/T 8170），保留末尾 0；不出现"-0.000"。"""
    rounded = round_to(value, decimals)
    if rounded == 0:
        rounded = abs(rounded)
    return format(rounded, "f")


def _fill_result_table(tbl: etree._Element, project: IndoorAirProject, result: ProjectResult) -> None:
    """结果表：表头、标准行、每个测点一行（数值按房间纵向合并）、室外行。跨页时重复表头和标准行。"""
    rows = tbl.findall(W_TR)
    header, standard, data_rows = rows[0], rows[1], rows[2:]
    if len(_cells(header)) != 2 + len(POLLUTANTS):
        raise RuntimeError("报告模板与预期不符：结果表列数不对")
    proto_restart = next(r for r in data_rows if _vmerge(_cells(r)[2]) == "restart")
    proto_continue = next(r for r in data_rows if _vmerge(_cells(r)[2]) == "continue")
    proto_single = next(r for r in data_rows[:-1] if _vmerge(_cells(r)[2]) is None)
    proto_outdoor = data_rows[-1]
    if _text(_cells(proto_outdoor)[1]).strip() != "室外":
        raise RuntimeError("报告模板与预期不符：结果表最后一行不是室外")

    # 标准行：工程类别和限值
    building_class = project.info.building_class
    std_cells = _cells(standard)
    _set_cell_text(std_cells[1], building_class.label)
    for tc, pollutant in zip(std_cells[2:], POLLUTANTS):
        _set_cell_text(tc, f"≤{pollutant.limits[building_class]}")
    for tr in (header, standard):
        _set_row_props(tr, header=True)
        # 表头、标准行与下面第一个房间的各行排在同一页：页末放不下时整体移到下一页，
        # 不会把表头单独留在上一页末尾（用户 2026-12-07 反馈）
        for p in tr.iter(W_P):
            Paragraph(p, None).paragraph_format.keep_with_next = True

    for tr in data_rows:
        tbl.remove(tr)
    pollutant_results = [result.pollutants[p.key] for p in POLLUTANTS]
    points_by_room: dict[int, list] = {}
    for point in result.points:
        points_by_room.setdefault(point.room_index, []).append(point)

    for room_index, points in points_by_room.items():
        for k, point in enumerate(points):
            if len(points) == 1:
                tr = copy.deepcopy(proto_single)
            else:
                tr = copy.deepcopy(proto_restart if k == 0 else proto_continue)
            cells = _cells(tr)
            _set_cell_text(cells[0], str(point.number))
            _set_cell_text(cells[1], point.label)
            for tc, pr in zip(cells[2:], pollutant_results):
                text = _number(pr.room_values[room_index], pr.pollutant.decimals) if k == 0 else ""
                _set_cell_text(tc, text)
            _set_row_props(tr)
            if k < len(points) - 1:  # 同一房间的各行尽量不分在两页
                for p in tr.iter(W_P):
                    Paragraph(p, None).paragraph_format.keep_with_next = True
            tbl.append(tr)

    tr = copy.deepcopy(proto_outdoor)
    cells = _cells(tr)
    _set_cell_text(cells[0], str(len(result.points) + 1))
    _set_cell_text(cells[1], "室外")
    for tc, pr in zip(cells[2:], pollutant_results):
        _set_cell_text(tc, "/" if pr.outdoor_value is None else _number(pr.outdoor_value, pr.pollutant.decimals))
    _set_row_props(tr)
    tbl.append(tr)


def _fill_sampling_table(tbl: etree._Element, bands: list[BandCount], point_count: int) -> None:
    """抽样数量表：每个面积档一列（自然间数、设置点数、小计点数），室外点数、总点数。"""
    rows = tbl.findall(W_TR)
    if len(rows) != 7:
        raise RuntimeError("报告模板与预期不符：抽样数量表应为 7 行")
    grid = tbl.find(qn("w:tblGrid"))
    cols = grid.findall(qn("w:gridCol"))
    label_w = int(cols[0].get(qn("w:w")))
    total_w = sum(int(c.get(qn("w:w"))) for c in cols)
    n = len(bands)
    band_widths = [(total_w - label_w) // n] * n
    band_widths[-1] += total_w - label_w - sum(band_widths)
    for c in cols:
        grid.remove(c)
    for w in [label_w] + band_widths:
        etree.SubElement(grid, qn("w:gridCol")).set(qn("w:w"), str(w))

    _set_width(_cells(rows[0])[0], total_w, span=n + 1)  # "抽样数量："
    texts = [
        [b.label for b in bands],
        [str(b.rooms) if b.rooms else "/" for b in bands],
        ["、".join(map(str, b.points_per_room)) if b.rooms else "/" for b in bands],
        [str(b.points) if b.rooms else "/" for b in bands],
    ]
    for tr, row_texts in zip(rows[1:5], texts):
        cells = _cells(tr)
        proto = cells[1]
        for tc in cells[1:]:
            tr.remove(tc)
        for text, width in zip(row_texts, band_widths):
            tc = copy.deepcopy(proto)
            _set_width(tc, width)
            _set_cell_text(tc, text)
            tr.append(tc)
    for tr in rows[5:7]:  # 室外点数、总点数
        _set_width(_cells(tr)[1], total_w - label_w, span=n)
    if not _replace_literal(_cells(rows[6])[1].find(W_P), "12", str(point_count + 1)):
        raise RuntimeError("报告模板与预期不符：总点数一栏应为“12（含1个室外）”")
