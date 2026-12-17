"""浅层平板载荷试验：输出检验检测报告（Word）。

版式依据 `assets/report_reference.docx`（用户 2026-12-07 上传的现行报告的脱敏副本，plate-load.md §5）：
直接以它为模板，替换 {{占位符}}，重写六节仪器表、七节逐点各段、表1，附件每个点复制仪器文件中的汇总表和曲线表
（原始 EMF），再做与已有报告一致的版式修改和原报告问题的修正（§6，用户 2026-12-08 同意）。

- 只填模板、不计算（design.md §7）：每个点的结果和段落文字全部来自 `calc`；
- 与其他报告共用的做法（占位符、封面栏目、声明、签字区、页眉页数、Logo、首页表格留在一页、附件复制）
  在 `reportgen.common`；
- 模板已分好两节：封面一节（不计页码），声明起为正文一节（页码从 1 开始，“共 N 页”用 SECTIONPAGES）；
- 公司信息、Logo 来自本机设置（不入库），缺少时报错（逐条中文提示）。
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass
from pathlib import Path

import docx
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph
from lxml import etree

from reportgen.common import docx_report as wr
from reportgen.common import first_page, rsjyc_report
from reportgen.common.docx_report import (
    W_P,
    W_TR,
    CoverLayout,
    ReportOutput,
    fmt_date,
    set_paragraph_text,
)
from reportgen.common.settings import Settings
from reportgen.common.storage import DEFAULT_DATA_DIR
from reportgen.report_types.pile_low_strain.report import (
    STATEMENT_6,  # 声明第 6 条与其他报告相同
)

from . import calc
from .models import (
    PARTICIPANT_ROLES,
    Inputs,
    PlateLoadProject,
    ValidationError,
    validate,
)

TEMPLATE = Path(__file__).parent / "assets" / "report_reference.docx"

COVER = CoverLayout(label_start=1400)  # 封面三栏，下划线右端用公共默认值，与其他报告一致
_COVER_TEMPLATE_LINES = 3
_COVER_BLANKS_PER_LINE = 2

FIRST_PAGE_TABLE = "*工程名称"  # 首页表格第一格
CONCLUSION_LABEL = "检验检测结论"
APPENDIX_HEADING = "附件一"
END_NOTE = "（此页以下无正文）"
APPENDIX_TITLE = "浅层平板载荷试验汇总表"  # 仪器文件写“压板静载试验汇总表”，改为规范用语（用户 2026-12-07）
TEMPLATE_PAGE_COUNT = "16"  # 模板页眉“共 16 页”（原报告手写的数字）

_AREA = re.compile(r"(压板面积[:：])\s*(\d+(?:\.\d+)?)\s*(?:㎡|m2|m²|平方米)?")


# ---------------------------------------------------------------- 对外接口


def report_filename(project: PlateLoadProject) -> str:
    """输出文件名：就是报告编号（同其他报告）。没填报告编号时用项目编号。"""
    return wr.safe_filename(project.info.report_no or project.id) + ".docx"


def point_inputs(project: PlateLoadProject, inputs: Inputs) -> list[calc.PointInput]:
    """各点的仪器文件 + 录入的 fak、是否破坏（按测试日期排序）。fak 没填时不能计算，调用前先 validate。"""
    result = []
    for p in inputs.points:
        no = p.test.point_no
        s = project.setting(no)
        result.append(calc.PointInput(
            test=p.test, fak=project.point_fak(no), failed=s.failed,
            ultimate=s.ultimate if s.failed else None, settlement=s.settlement if s.failed else None,
        ))
    return result


def point_results(project: PlateLoadProject, inputs: Inputs) -> list[calc.PointResult]:
    return [calc.point_result(p) for p in point_inputs(project, inputs)]


def input_warnings(project: PlateLoadProject, inputs: Inputs) -> list[str]:
    """不影响输出、请用户核对的问题：文件核对、fak 核对、可能破坏而未确认的点。"""
    warnings = [w for p in inputs.points for w in p.test.warnings]
    for p in inputs.points:
        no = p.test.point_no
        fak = project.point_fak(no)
        if fak is None:
            continue
        s = project.setting(no)
        if not s.failed:
            for reason in calc.possible_failure(p.test, fak):
                warnings.append(f"{no}：可能破坏——{reason}。请在“导入数据”页确认是否破坏")
        warnings += calc.point_warnings(calc.point_result(calc.PointInput(
            p.test, fak, s.failed, s.ultimate if s.failed else None, s.settlement if s.failed else None,
        )))
    return warnings


def report_problems(
    project: PlateLoadProject, inputs: Inputs, settings: Settings, data_root: Path | str = DEFAULT_DATA_DIR
) -> tuple[list[str], list[str]]:
    """输出报告前的检查（不生成文档）：(错误, 提示)。错误与 `build_report` 报的相同；提示为 Logo 未配置等。"""
    errors = _info_errors(project, settings)
    notices: list[str] = []
    try:
        notices = wr.logo_files(settings, data_root)[1]
    except ValidationError as e:
        errors += e.errors
    return errors, notices


def build_report(
    project: PlateLoadProject,
    inputs: Inputs,
    settings: Settings,
    data_root: Path | str = DEFAULT_DATA_DIR,
    template: Path | str = TEMPLATE,
) -> ReportOutput:
    """生成检验检测报告。inputs 为 `models.load_inputs(project)` 读出的各点文件。

    录入数据、上传文件或本机设置缺少时抛出 ValidationError（逐条中文提示）。
    """
    errors = validate(project, inputs) + _info_errors(project, settings)
    if errors:
        raise ValidationError(errors)
    logos, notices = wr.logo_files(settings, data_root)
    results = point_results(project, inputs)
    paragraphs = _paragraphs(project, inputs, results)
    values = _placeholders(project, inputs, paragraphs, settings)

    doc = docx.Document(str(template))
    body = doc.element.body
    table = wr.table_starting_with(body, FIRST_PAGE_TABLE)
    template_lines = first_page.row_lines(table)  # 模板首页表格各行的行数（填数之前）
    _fill_cover(body, project.info.project_name, project.info.client)
    wr.fix_statement(body, STATEMENT_6)
    # 模板中封面已单独一节，“声明”在新的一节开头，不再要段前分页（否则多出一页空白）
    Paragraph(wr.find_paragraph(body, lambda t: t.strip() == "声明", "“声明”标题"), None) \
        .paragraph_format.page_break_before = None
    _fix_first_page(body, calc.instrument_lines(project.dial_gauges, project.jack_sets))
    wr.fill_signature(body, wr.sign_slots(_text_width(doc.sections[-1])))
    _fix_text(body)
    _fill_instruments(body, calc.instrument_rows(project.dial_gauges, project.jack_sets))
    _fill_process(body, paragraphs.process)
    _fill_result_table(body, results)
    if "cover_logo" in logos:
        wr.replace_image(doc.part, _cover_blip(body), logos["cover_logo"])
    header = doc.sections[-1].header.part
    if "header_logo" in logos:
        wr.replace_logo(header, logos["header_logo"])
    heading = _starting(body, APPENDIX_HEADING, "“附件一”标题")
    rsjyc_report.clear_after(doc, heading)
    rsjyc_report.append_tests(doc, [p.test for p in inputs.points], APPENDIX_TITLE, project.info.project_name,
                              [(_AREA, lambda m: f"{m.group(1)}{m.group(2)}㎡")])
    # 第一个点的汇总表接在“附件一”标题下面，不另起一页（原报告如此）
    Paragraph(heading.getnext(), None).paragraph_format.page_break_before = None

    wr.fill_placeholders(doc, values)
    first_page.fit_first_page(table, template_lines, CONCLUSION_LABEL)
    # “共 N 页”为本节页数（不含封面）；缓存值写估计的页数，Word 打开时重新计算
    wr.use_page_count_field(header.element, cached=TEMPLATE_PAGE_COUNT, field_name="SECTIONPAGES",
                            display=str(estimated_pages(len(results))))
    wr.remove_header_line(doc.sections[0].first_page_header.paragraphs)  # 封面不要页眉横线
    wr.clean_metadata(doc, f"{project.output_report_no} 检验检测报告")
    wr.check_no_placeholders(doc)
    return ReportOutput(doc, warnings=input_warnings(project, inputs), notices=notices)


def write_report(
    project: PlateLoadProject, inputs: Inputs, settings: Settings, out_dir: Path | str,
    data_root: Path | str = DEFAULT_DATA_DIR,
) -> ReportOutput:
    """生成并保存到 out_dir（建议用不入库的 output/），返回值的 path 为文件路径。"""
    output = build_report(project, inputs, settings, data_root)
    path = Path(out_dir) / report_filename(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    output.document.save(str(path))
    output.path = path
    return output


def estimated_pages(point_count: int) -> int:
    """正文（不含封面）的估计页数：声明、首页各 1 页，一～八节约 4 页，附件每个点 2 页（原报告 5 个点共 16 页）。
    只用作“共 N 页”域的缓存值，Word 打开时按实际排版重新计算。"""
    return 6 + 2 * point_count


@dataclass(frozen=True)
class Preview:
    """预览页显示的结果和段落（与报告中的文字相同）。"""

    results: list[calc.PointResult]
    paragraphs: calc.Paragraphs
    test_date: str  # 首页的检测日期写法


def preview(project: PlateLoadProject, inputs: Inputs, settings: Settings) -> Preview | None:
    """录入完整时返回结果和段落文字，否则为 None。"""
    if validate(project, inputs):
        return None
    results = point_results(project, inputs)
    return Preview(results, _paragraphs(project, inputs, results), calc.date_header_text(inputs.dates))


# ---------------------------------------------------------------- 占位符的值


def _info_errors(project: PlateLoadProject, settings: Settings) -> list[str]:
    _, errors = wr.company_placeholders(settings)
    info = project.info
    for label, value in (
        ("报告编号", info.report_no),
        ("工程名称", info.project_name),
        ("工程地址", info.project_address),
        ("委托单位", info.client),
    ):
        if not value.strip():
            errors.append(f"项目信息未填写{label}")
    if not [n for n in info.inspectors if n.strip()]:
        errors.append("项目信息未填写检测人员")
    if info.report_date is None:
        errors.append("项目信息未填写报告日期")
    return errors


def _participants(project: PlateLoadProject) -> dict[str, str]:
    """参建单位，未填写的填“/”。"""
    return {attr: (getattr(project.info.participants, attr).strip() or "/") for attr, _ in PARTICIPANT_ROLES}


def _paragraphs(project: PlateLoadProject, inputs: Inputs, results: list[calc.PointResult]) -> calc.Paragraphs:
    info = project.info
    return calc.paragraphs(
        results=results,
        project_name=info.project_name,
        project_address=info.project_address,
        client=info.client,
        participants=_participants(project),
        dates=inputs.dates,
    )


def _placeholders(project: PlateLoadProject, inputs: Inputs, paragraphs: calc.Paragraphs,
                  settings: Settings) -> dict[str, str]:
    company, _ = wr.company_placeholders(settings)
    info = project.info
    parts = _participants(project)
    return {
        **company,
        "report_no": info.report_no,
        "project_name": info.project_name,
        "project_address": info.project_address,
        "client": info.client,
        "client_phone": info.client_phone.strip() or "/",
        "inspectors": "、".join(n.strip() for n in info.inspectors if n.strip()),
        "test_date": calc.date_header_text(inputs.dates),
        "report_date": fmt_date(info.report_date),
        "builder": parts["owner"],
        "designer": parts["designer"],
        "supervisor": parts["supervisor"],
        "constructor": parts["contractor"],
        "conclusion_summary": paragraphs.conclusion_summary,
        "conclusion_result": paragraphs.conclusion_result,
        "overview_parties": paragraphs.overview_parties,
        "overview_commission": paragraphs.overview_commission,
        "process_intro": paragraphs.process_intro,
    }


# ---------------------------------------------------------------- 段落工具


def _text_width(section) -> int:
    """版心宽（缇）。"""
    return section.page_width.twips - section.left_margin.twips - section.right_margin.twips


def _starting(body: etree._Element, prefix: str, what: str) -> etree._Element:
    return wr.find_paragraph(body, lambda t: t.strip().startswith(prefix), what)


def _between(body: etree._Element, start: etree._Element, end: etree._Element) -> list[etree._Element]:
    """start 与 end 之间（不含两端）的元素。"""
    result = []
    el = start.getnext()
    while el is not None and el is not end:
        result.append(el)
        el = el.getnext()
    return result


# ---------------------------------------------------------------- 封面、首页


def _fill_cover(body: etree._Element, project_name: str, client: str) -> None:
    """封面三栏（同其他报告）：下划线起止对齐；值从下划线起点左对齐；长名称换行，封面总高度不变。"""
    name_p = wr.find_paragraph(body, lambda t: t.replace(" ", "").startswith("工程名称：{{"), "封面工程名称")
    client_p = wr.find_paragraph(body, lambda t: t.replace(" ", "").startswith("委托单位：{{"), "封面委托单位")
    category = wr.find_paragraph(body, lambda t: t.replace(" ", "").startswith("检测类别："), "封面检测类别")
    category_text = wr.text(category).split("：", 1)[1].strip()
    lines = len(wr.fill_cover_field(name_p, "工程名称：", project_name, COVER))
    lines += len(wr.fill_cover_field(client_p, "委托单位：", client, COVER))
    lines += len(wr.fill_cover_field(category, "检测类别：", category_text, COVER))
    wr.keep_cover_height(body, category, (lines - _COVER_TEMPLATE_LINES) * _COVER_BLANKS_PER_LINE)


def _cover_blip(body: etree._Element) -> etree._Element:
    """封面 Logo 占位图：封面一节（第一个分节符之前）中唯一的图片。"""
    blips = []
    for el in body:
        blips += list(el.iter(qn("a:blip")))
        if el.find(f"{qn('w:pPr')}/{qn('w:sectPr')}") is not None:
            break
    if len(blips) != 1:
        raise RuntimeError("报告模板与预期不符：封面中应只有一张 Logo 占位图")
    return blips[0]


def _fix_first_page(body: etree._Element, lines: list[str]) -> None:
    """首页：仪器设备（多行，每行一段，写法同静载，用户 2026-12-08）；报告日期靠右，“一、工程概况”从新的一页开始。"""
    table = wr.table_starting_with(body, FIRST_PAGE_TABLE)
    p = wr.find_paragraph(table, lambda t: t.strip() == "{{instruments}}", "首页仪器设备")
    set_paragraph_text(p, lines[0])
    # 模板中这一栏数字、字母用 Times New Roman，汉字用新宋体，看起来不统一：一律用宋体（用户 2026-12-17）
    for r in p.iter(wr.W_R):
        wr.set_run_font(r, "宋体")
    for line in reversed(lines[1:]):
        extra = copy.deepcopy(p)
        set_paragraph_text(extra, line)
        p.addnext(extra)
    date_p = wr.find_paragraph(body, lambda t: t.startswith("报告日期："), "报告日期")
    fmt = Paragraph(date_p, None).paragraph_format
    fmt.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    fmt.first_line_indent = 0
    wr.page_break_before(body, _starting(body, "一、工程概况", "“一、工程概况”标题"))


# ---------------------------------------------------------------- 正文固定修正（§6）


def _fix_text(body: etree._Element) -> None:
    wr.apply_replacements(body, [
        # §6 第 3、4 条：检测目的去掉“桩端”，名称统一为“浅层平板载荷试验”
        (lambda t: t.startswith("通过浅层平板"), "浅层平板地基载荷试验", "浅层平板载荷试验", "三、检测目的"),
        (lambda t: t.startswith("通过浅层平板"), "测试其桩端地基承载力值", "测试其地基承载力值", "三、检测目的"),
        # §6 第 5 条：规范编号写法
        (lambda t: t.startswith("1. 《建筑地基检测技术规范》"), "（JGJ340-2015）", "（JGJ 340-2015）", "四、检测依据第 1 条"),
    ])


def _result_table(body: etree._Element) -> etree._Element:
    """表1 浅层平板载荷试验结果表（表头第一行有“压板”）。"""
    for tbl in body.iter(qn("w:tbl")):
        if "压板" in wr.text(tbl.find(W_TR)):
            return tbl
    raise RuntimeError("报告模板与预期不符：找不到表1 浅层平板载荷试验结果表")


def _instrument_table(body: etree._Element) -> etree._Element:
    for tbl in body.iter(qn("w:tbl")):
        if "仪器名称" in wr.text(tbl.find(W_TR)):
            return tbl
    raise RuntimeError("报告模板与预期不符：找不到六、检测仪器表")


# ---------------------------------------------------------------- 六、检测仪器


def _fill_instruments(body: etree._Element, rows: list[calc.InstrumentRow]) -> None:
    """六节仪器表：千斤顶及压力表每套一行，同规格的百分表一行（calc.instrument_rows）。"""
    tbl = _instrument_table(body)
    trs = tbl.findall(W_TR)
    proto = trs[1]
    for tr in trs[1:]:
        tbl.remove(tr)
    for i, row in enumerate(rows, start=1):
        tr = copy.deepcopy(proto)
        for tc, s in zip(wr.cells(tr), (str(i), row.name, row.spec, row.serial, "/")):
            wr.set_cell_text(tc, s)
        height = tr.find(qn("w:trPr") + "/" + qn("w:trHeight"))
        if height is not None:  # 模板为固定行高，规格、编号多时折行会被截掉：改为最小行高
            height.set(qn("w:hRule"), "atLeast")
        wr.set_row_props(tr)
        tbl.append(tr)


# ---------------------------------------------------------------- 七、检测过程；表1


def _fill_process(body: etree._Element, sentences: list[str]) -> None:
    """七节逐点一段：替换模板中作版式参考的各段（“{{process_intro}}”之后到“八、检测结果”之前）。"""
    intro = wr.find_paragraph(body, lambda t: t.strip() == "{{process_intro}}", "七、检测过程第 1 段")
    end = _starting(body, "八、检测结果", "“八、检测结果”标题")
    old = [el for el in _between(body, intro, end) if el.tag == W_P and wr.text(el).strip()]
    if not old:
        raise RuntimeError("报告模板与预期不符：七、检测过程下面没有逐点的段落")
    for s in sentences:
        p = copy.deepcopy(old[0])
        set_paragraph_text(p, s)
        old[0].addprevious(p)
    for p in old:
        p.getparent().remove(p)


def _fill_result_table(body: etree._Element, results: list[calc.PointResult]) -> None:
    """表1：每个点一行；表头跨页重复，行不跨页断开。"""
    tbl = _result_table(body)
    rows = tbl.findall(W_TR)
    header, proto = rows[0], rows[1]
    wr.set_cell_text(wr.cells(header)[0], "试验点号")  # §6 第 7 条
    if results and results[0].unit == calc.KN:  # kN 的文件，极限值写 kN（用户 2026-12-16）
        p = next(x for x in wr.cells(header)[4].iter(W_P) if "(kPa)" in wr.text(x))
        wr.replace_literal(p, "(kPa)", "(kN)")
    wr.set_row_props(header, header=True)
    for p in header.iter(W_P):
        Paragraph(p, None).paragraph_format.keep_with_next = True
    title = _starting(body, "表1", "表1 标题")
    Paragraph(title, None).paragraph_format.keep_with_next = True
    for tr in rows[1:]:
        tbl.remove(tr)
    num, plain = calc.num, calc.plain
    for r in results:
        tr = copy.deepcopy(proto)
        texts = (r.point_no, num(r.area), plain(r.max_force_kn), num(r.max_settlement), r.ultimate_text,
                 num(r.settlement), r.characteristic_text)
        for tc, s in zip(wr.cells(tr), texts):
            wr.set_cell_text(tc, s)
        wr.set_row_props(tr)
        tbl.append(tr)
    _add_end_note(body, tbl)


def _add_end_note(body: etree._Element, tbl: etree._Element) -> None:
    """表1 后面接“（此页以下无正文）”（用户 2026-12-17）：表1 是正文的最后一部分，后面附件一另起一页，
    这一页下面常留大片空白。格式照首页结论中的同一句，去掉缩进；表的最后一行与它不分页，免得它单独落到下一页。"""
    proto = wr.find_paragraph(body, lambda t: t.strip() == END_NOTE, "首页“（此页以下无正文）”")
    note = copy.deepcopy(proto)
    ppr = note.find(qn("w:pPr"))
    if ppr is not None:
        for ind in ppr.findall(qn("w:ind")):
            ppr.remove(ind)
    Paragraph(note, None).paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
    tbl.addnext(note)
    for p in tbl.findall(W_TR)[-1].iter(W_P):
        Paragraph(p, None).paragraph_format.keep_with_next = True
