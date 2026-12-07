"""基桩静载试验：输出检验检测报告（Word）。

版式依据 `assets/report_reference.docx`（现行报告的脱敏副本，pile-static-load.md §5）：直接以它为模板，
替换 {{占位符}}，按桩重写“九、检测结果”各段和结果表，附件每根桩复制仪器文件中的汇总表和曲线表（原始 EMF），
再做与已有报告一致的版式修改和原报告问题的修正（§6）。

- 只填模板、不计算（design.md §7）：每根桩的结果和段落文字全部来自 `calc`；
- 与其他报告共用的做法（占位符、封面、声明、签字区、页眉、Logo、封面单独一节等）在 `reportgen.common.docx_report`；
- 公司信息、Logo 来自本机设置（不入库），缺少时报错（逐条中文提示）。
"""

from __future__ import annotations

import copy
import hashlib
import math
import re
from dataclasses import dataclass
from pathlib import Path

import docx
from docx.document import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.parts.image import ImagePart
from docx.text.paragraph import Paragraph
from lxml import etree

from reportgen.common import docx_report as wr
from reportgen.common.docx_report import W_P, W_R, W_TR, CoverLayout, ReportOutput, fmt_date
from reportgen.common.settings import Settings
from reportgen.common.storage import DEFAULT_DATA_DIR
from reportgen.report_types.pile_low_strain.report import STATEMENT_6  # 声明第 6 条与低应变相同（§6）

from . import calc
from .models import PARTICIPANT_ROLES, Inputs, StaticLoadProject, ValidationError, validate
from .readers import PileTest

TEMPLATE = Path(__file__).parent / "assets" / "report_reference.docx"

# 封面“工程名称”“委托单位”“检测类别”三栏，做法与其他报告相同（下划线起止对齐、长名称换行）
COVER = CoverLayout(label_start=1400)  # 下划线右端用公共默认值，三种报告一致
_COVER_TEMPLATE_LINES = 3
_COVER_BLANKS_PER_LINE = 2

# 结果表的列（输出的表头写法，§6 第 3 条：单位统一写“(kN)”，“单桩竖向抗压极限承载力”）
RESULT_COLUMNS = (
    "桩号", "桩长(m)", "桩径(mm)", "设计单桩竖向抗压极限承载力(kN)", "最大试验荷载(kN)", "最大沉降量(mm)",
    "单桩竖向抗压极限承载力(kN)", "相应沉降量(mm)", "桩型", "备注",
)
APPENDIX_TITLE = "单桩竖向抗压静载试验汇总表"

# 五、检测方法：按 JGJ 106-2014 第 4.3.3、4.3.5、4.3.7 条原文改写（§6 第 8 条）。
# (模板中段落的开头, 改写后的文字)；None 表示删去该段
METHOD_TEXT: tuple[tuple[str, str | None], ...] = (
    ("单桩竖向抗压静载试验", "加载与卸载方式："),
    ("1．加载方式", "1．加载应分级进行，采用逐级等量加载；分级荷载宜为最大加载值或预估极限承载力的1/10，"
                 "其中第一级加载量可取分级荷载的2倍；"),
    ("2．卸载方式", "2．卸载应分级进行，每级卸载量宜取加载时分级荷载的2倍，且应逐级等量卸载；"),
    ("3．加、卸载时", "3．加、卸载时应使荷载传递均匀、连续、无冲击，每级荷载在维持过程中的变化幅度不得超过分级荷载的±10%；"),
    ("4．该工程桩检测", "4．本工程桩检测采用慢速维持荷载法，即逐级加载，每级荷载达到相对稳定标准后再加下一级荷载。"),
    ("终止加载条件", "终止加载条件：当出现下列情况之一时，可终止加载："),
    ("当出现下列情况之一时", None),
    ("1．某级荷载作用下", "1．某级荷载作用下，桩顶沉降量大于前一级荷载作用下沉降量的5倍，且桩顶总沉降量超过40mm；"),
    ("2．某级荷载作用下", "2．某级荷载作用下，桩顶沉降量大于前一级荷载作用下沉降量的2倍，且经24h尚未达到相对稳定标准；"),
    ("3．已达到设计要求", "3．已达到设计要求的最大加载值，且桩顶沉降达到相对稳定标准；"),
    ("4．当工程桩作锚桩时", "4．工程桩作锚桩时，锚桩上拔量已达到允许值；"),
    ("5．当荷载-沉降曲线", "5．荷载-沉降曲线呈缓变型时，可加载至桩顶总沉降量60mm～80mm；当桩端阻力尚未充分发挥时，"
                      "可加载至桩顶累计沉降量超过80mm；"),
    ("6．建设方、设计方", "6．建设方、设计方若有特殊技术要求，按建设方和设计方要求进行。"),
    ("加载与卸载的读数方法", "加载与卸载的读数方法："),
    ("1．每级荷载施加后", "1．每级荷载施加后，按第5、15、30、45、60min测读桩顶沉降量，以后每隔30min测读一次；"),
    ("2．试验桩沉降相对稳定", "2．试桩沉降相对稳定标准：每一小时内的桩顶沉降量不超过0.1mm，并连续出现两次"
                        "（从分级荷载施加后的第30min开始，按1.5h连续三次每30min的沉降观测值计算）；"),
    ("3．当桩顶沉降速率", "3．当桩顶沉降速率达到相对稳定标准时，再施加下一级荷载；"),
    ("4．卸载时", "4．卸载时，每级荷载维持1h，按第15、30、60min测读桩顶沉降量后，即可卸下一级荷载；"
              "卸载至零后，应测读桩顶残余沉降量，维持时间不少于3h，测读时间为第15、30min，以后每隔30min测读一次。"),
)
# 八、承载力值的确定：补第 5 款（JGJ 106-2014 第 4.4.2 条第 5 款），改最后一句（第 4.4.4 条）
BEARING_ITEM_5 = "5．不满足上述第1～4款情况时，桩的竖向抗压极限承载力宜取最大加载值。"
BEARING_LAST = "单位工程同一条件下的单桩竖向抗压承载力特征值Ra应按单桩竖向抗压极限承载力统计值的一半取值。"


# ---------------------------------------------------------------- 对外接口


def report_filename(project: StaticLoadProject) -> str:
    """输出文件名：就是报告编号（同低应变）。没填报告编号时用项目编号。"""
    return wr.safe_filename(project.info.report_no or project.id) + ".docx"


def pile_inputs(project: StaticLoadProject, inputs: Inputs) -> list[calc.PileInput]:
    """各桩的仪器文件 + 录入的 Ra、桩型、是否破坏（按桩号排序）。Ra 没填时不能计算，调用前先 validate。"""
    result = []
    for p in inputs.piles:
        no = p.test.pile_no
        s = project.setting(no)
        result.append(calc.PileInput(
            test=p.test, ra=project.pile_ra(no), pile_type=project.pile_type(no),
            failed=s.failed, ultimate=s.ultimate if s.failed else None, settlement=s.settlement if s.failed else None,
        ))
    return result


def pile_results(project: StaticLoadProject, inputs: Inputs) -> list[calc.PileResult]:
    return [calc.pile_result(p) for p in pile_inputs(project, inputs)]


def input_warnings(project: StaticLoadProject, inputs: Inputs) -> list[str]:
    """不影响输出、请用户核对的问题：文件核对（§1.3）、Ra 核对（§3.2）、可能破坏而未确认的桩（§3.3）。"""
    warnings = [w for p in inputs.piles for w in p.test.warnings]
    for p in inputs.piles:
        no = p.test.pile_no
        ra = project.pile_ra(no)
        if ra is None:
            continue
        s = project.setting(no)
        if not s.failed:
            for reason in calc.possible_failure(p.test, ra):
                warnings.append(f"{no}：可能破坏——{reason}。请在“导入数据”页确认是否破坏")
        warnings += calc.pile_warnings(calc.pile_result(calc.PileInput(
            p.test, ra, project.pile_type(no), s.failed, s.ultimate if s.failed else None,
            s.settlement if s.failed else None,
        )))
    return warnings


def report_problems(
    project: StaticLoadProject, inputs: Inputs, settings: Settings, data_root: Path | str = DEFAULT_DATA_DIR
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
    project: StaticLoadProject,
    inputs: Inputs,
    settings: Settings,
    data_root: Path | str = DEFAULT_DATA_DIR,
    template: Path | str = TEMPLATE,
) -> ReportOutput:
    """生成检验检测报告。inputs 为 `models.load_inputs(project)` 读出的各桩文件。

    录入数据、上传文件或本机设置缺少时抛出 ValidationError（逐条中文提示）。
    """
    errors = validate(project, inputs) + _info_errors(project, settings)
    if errors:
        raise ValidationError(errors)
    logos, notices = wr.logo_files(settings, data_root)
    results = pile_results(project, inputs)
    paragraphs = _paragraphs(project, inputs, results, settings)
    values = _placeholders(project, inputs, paragraphs, settings)

    doc = docx.Document(str(template))
    body = doc.element.body
    first_page_lines = _first_page_row_lines(body)  # 模板首页表格各行的行数（填数之前）
    _fill_cover(body, project.info.project_name, project.info.client)
    wr.fix_statement(body, STATEMENT_6)
    # 封面单独一节、不计页数，声明页为第 1 页（所有报告相同）
    wr.cover_own_section(doc, wr.find_paragraph(body, lambda t: t.strip() == "声明", "“声明”标题"))
    _fix_first_page(body, calc.instrument_lines(project.dial_gauges, project.jack_sets))
    wr.fill_signature(body, wr.sign_slots(_text_width(doc.sections[-1])))
    _fix_text(body)
    _fill_results(body, paragraphs.results)
    _fill_result_table(body, results)
    if "cover_logo" in logos:
        wr.replace_image(doc.part, _cover_blip(body), logos["cover_logo"])
    header = doc.sections[-1].header.part
    if "header_logo" in logos:
        wr.replace_logo(header, logos["header_logo"])
    _fill_appendix(doc, [p.test for p in inputs.piles], project.info.project_name)

    wr.fill_placeholders(doc, values)
    _fit_first_page(body, first_page_lines)
    # “共 N 页”为本节页数（不含封面）；缓存值写估计的页数，Word 打开时重新计算
    wr.use_page_count_field(header.element, cached="15", field_name="SECTIONPAGES",
                            display=str(estimated_pages(len(results))))
    wr.remove_header_line(doc.sections[0].first_page_header.paragraphs)  # 封面不要页眉横线
    wr.clean_metadata(doc, f"{project.output_report_no} 检验检测报告")
    wr.check_no_placeholders(doc)
    return ReportOutput(doc, warnings=input_warnings(project, inputs), notices=notices)


def write_report(
    project: StaticLoadProject, inputs: Inputs, settings: Settings, out_dir: Path | str,
    data_root: Path | str = DEFAULT_DATA_DIR,
) -> ReportOutput:
    """生成并保存到 out_dir（建议用不入库的 output/），返回值的 path 为文件路径。"""
    output = build_report(project, inputs, settings, data_root)
    path = Path(out_dir) / report_filename(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    output.document.save(str(path))
    output.path = path
    return output


def estimated_pages(pile_count: int) -> int:
    """正文（不含封面）的估计页数：声明、首页、一～八节约 4 页，九、十节约 1 页（结果表约 20 根一页），
    附件每根桩 2 页。只用作“共 N 页”域的缓存值，Word 打开时按实际排版重新计算。"""
    return 2 + 4 + 1 + max(0, -(-(pile_count - 6) // 20)) + 2 * pile_count


@dataclass(frozen=True)
class Preview:
    """预览页显示的结果和段落（与报告中的文字相同）。"""

    statistics: calc.Statistics
    results: list[calc.PileResult]
    paragraphs: calc.Paragraphs
    test_date: str  # 首页的检测日期写法


def preview(project: StaticLoadProject, inputs: Inputs, settings: Settings) -> Preview | None:
    """录入完整时返回结果和段落文字，否则为 None。"""
    if validate(project, inputs):
        return None
    results = pile_results(project, inputs)
    return Preview(
        calc.statistics(results, project.total_piles),
        results,
        _paragraphs(project, inputs, results, settings),
        calc.date_header_text(inputs.dates),
    )


# ---------------------------------------------------------------- 占位符的值


def _info_errors(project: StaticLoadProject, settings: Settings) -> list[str]:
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


def _participants(project: StaticLoadProject) -> dict[str, str]:
    """参建单位，未填写的填“/”。"""
    return {attr: (getattr(project.info.participants, attr).strip() or "/") for attr, _ in PARTICIPANT_ROLES}


def _paragraphs(project: StaticLoadProject, inputs: Inputs, results: list[calc.PileResult],
                settings: Settings) -> calc.Paragraphs:
    info = project.info
    return calc.paragraphs(
        results=results,
        total=project.total_piles,
        project_name=info.project_name,
        project_address=info.project_address,
        client=info.client,
        company=settings.company,
        participants=_participants(project),
        dates=inputs.dates,
    )


def _placeholders(project: StaticLoadProject, inputs: Inputs, paragraphs: calc.Paragraphs,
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
        "client_phone": info.client_phone.strip() or "/",  # 联系电话可以不填（同低应变）
        "inspectors": "、".join(n.strip() for n in info.inspectors if n.strip()),
        "test_date": calc.date_header_text(inputs.dates),
        "report_date": fmt_date(info.report_date),
        "pile_count": str(len(inputs.piles)),
        "builder": parts["owner"],
        "designer": parts["designer"],
        "supervisor": parts["supervisor"],
        "constructor": parts["contractor"],
        "overview_parties": paragraphs.overview_parties,
        "overview_piles": paragraphs.overview_piles,
        "overview_commission": paragraphs.overview_commission,
        "conclusion_summary": paragraphs.conclusion_summary,
        "conclusion_summary_result": paragraphs.conclusion_summary_result,
        "conclusion_final": paragraphs.conclusion_final,
        "conclusion_final_result": paragraphs.conclusion_final_result,
    }


# ---------------------------------------------------------------- 段落工具


def _text_width(section) -> int:
    """版心宽（缇）。"""
    return section.page_width.twips - section.left_margin.twips - section.right_margin.twips


def set_paragraph_text(p: etree._Element, s: str) -> None:
    """整段换成新文字，沿用第一个有文字的 run 的格式。"""
    runs = p.findall(W_R)
    keep = next((r for r in runs if wr.text(r)), runs[0] if runs else None)
    for r in runs:
        if r is not keep:
            p.remove(r)
    if keep is None:
        keep = etree.SubElement(p, W_R)
    for child in list(keep):
        if child.tag != qn("w:rPr"):
            keep.remove(child)
    wr.set_t(etree.SubElement(keep, qn("w:t")), s)


def _starting(body: etree._Element, prefix: str, what: str) -> etree._Element:
    return wr.find_paragraph(body, lambda t: t.strip().startswith(prefix), what)


# ---------------------------------------------------------------- 封面、首页


def _fill_cover(body: etree._Element, project_name: str, client: str) -> None:
    """封面三栏（同低应变）：下划线起止对齐；值从下划线起点左对齐；长名称换行，封面总高度不变。"""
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
    """首页：检测仪器（多行，每行一段）、检测依据、说明第 2 条；报告日期靠右，“一、工程概况”从新的一页开始。"""
    table = wr.table_starting_with(body, "委托单位")
    # 检测仪器：本项目勾选的百分表、千斤顶及压力表（§6 第 6 条），每行一段；不写静载荷测试仪（用户 2026-12-07）
    p = wr.find_paragraph(table, lambda t: t.strip() == "{{instruments}}", "首页检测仪器")
    set_paragraph_text(p, lines[0])
    for line in reversed(lines[1:]):
        extra = copy.deepcopy(p)
        set_paragraph_text(extra, line)
        p.addnext(extra)
    # 检测依据：规范编号统一写法，JGJ 106-2014 在前（§6 第 2 条）
    basis = [x for x in table.iter(W_P) if wr.text(x).strip().startswith(("《建筑地基基础设计规范》", "《建筑基桩检测技术规范》"))]
    if len(basis) != 2:
        raise RuntimeError("报告模板与预期不符：首页检测依据应为两段")
    set_paragraph_text(basis[0], "《建筑基桩检测技术规范》JGJ 106-2014")
    set_paragraph_text(basis[1], "《建筑地基基础设计规范》GB 50007-2011")
    wr.apply_replacements(table, [
        (lambda t: t.startswith("说明："), "由监理设计提供", "由监理、设计单位提供", "首页说明第 2 条"),  # §6 第 5 条
    ])

    date_p = wr.find_paragraph(body, lambda t: t.startswith("报告日期："), "报告日期")
    for r in list(date_p.iter(W_R)):  # 去掉占位符后面的空 run 和分页符（改为“一、工程概况”段前分页）
        if not wr.text(r) and r.find(qn("w:drawing")) is None:
            r.getparent().remove(r)
    fmt = Paragraph(date_p, None).paragraph_format
    fmt.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    fmt.first_line_indent = 0
    wr.page_break_before(body, _starting(body, "一、工程概况", "“一、工程概况”标题"))


# 首页表格要始终留在一页上（用户 2026-12-07，WPS 实测）：模板中“检测结论”一行的最小高度（4442 缇，约 7.8 cm）
# 让表格正好占满首页；上面各行比模板多出几行字时（检测日期多、勾选的仪器多……），表格变高，
# “报告日期”就被挤到下一页，留下几乎空白的一页。按各格文字估计行数，比模板多出几行，就把“检测结论”一行的
# 最小高度减少几行的高度，再多留一点余量（WPS 的排版比估计略紧）；但不小于结论文字本身需要的高度。
_FIRST_PAGE_LINE = 330  # 缇：首页表格五号字一行的高度（含行距），略往大估
_FIRST_PAGE_SLACK = 400  # 缇：余量（约 0.7 cm）
_FIRST_PAGE_CHAR = 210  # 缇：五号字（10.5 磅）一个汉字宽
_CELL_PADDING = 220  # 缇：格子左右边距合计


def _cell_lines(tc: etree._Element) -> int:
    """格子里文字大约占几行：每段按格宽折行。"""
    width_el = tc.find(qn("w:tcPr") + "/" + qn("w:tcW"))
    width = int(width_el.get(qn("w:w"))) if width_el is not None and width_el.get(qn("w:w")) else 2000
    per_line = max(1.0, (width - _CELL_PADDING) / _FIRST_PAGE_CHAR)
    total = 0
    for p in tc.iter(W_P):
        segments, current = [], ""
        for el in p.iter(qn("w:t"), qn("w:br")):  # 手动换行分开算
            if el.tag == qn("w:br"):
                segments.append(current)
                current = ""
            else:
                current += el.text or ""
        segments.append(current)
        total += sum(max(1, math.ceil(wr.em_width(s.strip()) / per_line)) for s in segments)
    return total


def _first_page_row_lines(body: etree._Element) -> list[int]:
    table = wr.table_starting_with(body, "委托单位")
    return [max(_cell_lines(tc) for tc in wr.cells(tr)) for tr in table.findall(W_TR)]


def _wrap_dates(tc: etree._Element) -> None:
    """检测日期不连续时（“2023.09.01、2023.09.08、……”）按格宽自己分行：每行放得下几个就放几个，
    行末是“、”，下一行从日期开始；左对齐。原来交给 WPS/LibreOffice 折行，两端对齐时“、”被拉开，
    或者“、”落到下一行行首（用户 2026-12-07）。"""
    paragraphs = list(tc.iter(W_P))
    if len(paragraphs) != 1:
        return
    p = paragraphs[0]
    Paragraph(p, None).paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
    items = [s for s in wr.text(p).strip().split("、") if s]
    width_el = tc.find(qn("w:tcPr") + "/" + qn("w:tcW"))
    width = int(width_el.get(qn("w:w"))) if width_el is not None and width_el.get(qn("w:w")) else 2000
    capacity = (width - _CELL_PADDING) / _FIRST_PAGE_CHAR
    lines, line = [], ""
    for k, item in enumerate(items):
        piece = item + ("、" if k < len(items) - 1 else "")
        if line and wr.em_width(line + piece) > capacity:
            lines.append(line)
            line = ""
        line += piece
    lines.append(line)
    if len(lines) == 1:
        return
    runs = list(p.iter(W_R))
    rpr = runs[0].find(qn("w:rPr")) if runs else None
    for r in runs:
        r.getparent().remove(r)
    for k, s in enumerate(lines):
        run = etree.SubElement(p, W_R)
        if rpr is not None:
            run.append(copy.deepcopy(rpr))
        if k:
            etree.SubElement(run, qn("w:br"))
        wr.set_t(etree.SubElement(run, qn("w:t")), s)


def _fit_first_page(body: etree._Element, template_lines: list[int]) -> None:
    table = wr.table_starting_with(body, "委托单位")
    rows = table.findall(W_TR)
    k = next(i for i, tr in enumerate(rows) if wr.text(tr).strip() == "检测结论")
    for tr in rows[:k]:
        tcs = wr.cells(tr)
        if wr.text(tcs[0]).replace(" ", "").strip() == "检测日期":
            _wrap_dates(tcs[1])
    now = _first_page_row_lines(body)
    extra = sum(max(0, a - b) for a, b in zip(now[:k], template_lines[:k]))
    height = rows[k + 1].find(qn("w:trPr") + "/" + qn("w:trHeight"))
    if height is None:
        return
    needed = _cell_lines(wr.cells(rows[k + 1])[0]) * _FIRST_PAGE_LINE + 300
    old = int(height.get(qn("w:val")))
    height.set(qn("w:val"), str(max(needed, old - extra * _FIRST_PAGE_LINE - _FIRST_PAGE_SLACK)))


# ---------------------------------------------------------------- 正文固定修正（§6）


def _fix_text(body: etree._Element) -> None:
    wr.apply_replacements(body, [
        (lambda t: t.startswith("1、《建筑基桩检测技术规范》"), "（JGJ106－2014）", "（JGJ 106-2014）", "四、检测依据第 1 条"),
        (lambda t: t.startswith("2、《建筑地基基础设计规范》"), "（GB50007-2011）", "（GB 50007-2011）", "四、检测依据第 2 条"),
        (lambda t: t.startswith("根据规范要求"), "Q-s、s-lgQ、和s-lgt", "Q-s、s-lgQ和s-lgt", "七、数据整理"),
        (lambda t: t.startswith("根据规范要求"), "极限承载力标准值", "极限承载力统计值", "七、数据整理"),
        (lambda t: t.startswith("根据规范要求"), "（GB50007-2011）", "（GB 50007-2011）", "七、数据整理"),
    ])
    # 五、检测方法：按规范原文改写
    heading = _starting(body, "五、检测方法", "“五、检测方法”标题")
    end = _starting(body, "六、检测仪器", "“六、检测仪器”标题")
    method = []
    el = heading.getnext()
    while el is not None and el is not end:
        if el.tag == W_P and wr.text(el).strip():
            method.append(el)
        el = el.getnext()
    if len(method) != len(METHOD_TEXT):
        raise RuntimeError(f"报告模板与预期不符：五、检测方法应有 {len(METHOD_TEXT)} 段，实际 {len(method)} 段")
    for p, (prefix, new) in zip(method, METHOD_TEXT):
        if not wr.text(p).strip().startswith(prefix):
            raise RuntimeError(f"报告模板与预期不符：五、检测方法中应有以“{prefix}”开头的段落")
        if new is None:
            p.getparent().remove(p)
        else:
            set_paragraph_text(p, new)
    # 八、承载力值的确定
    item4 = _starting(body, "4．对于缓变型Q-s曲线", "八、承载力值的确定第 4 款")
    item5 = copy.deepcopy(item4)
    set_paragraph_text(item5, BEARING_ITEM_5)
    item4.addnext(item5)
    set_paragraph_text(_starting(body, "单位工程同一条件下", "八、承载力值的确定最后一句"), BEARING_LAST)


# ---------------------------------------------------------------- 九、检测结果


def _fill_results(body: etree._Element, sentences: list[str]) -> None:
    """九、检测结果：每根桩一段，替换模板中作版式参考的 4 段。"""
    heading = _starting(body, "九、检测结果", "“九、检测结果”标题")
    old = []
    el = heading.getnext()
    while el is not None and el.tag == W_P and re.match(r"^\d+、", wr.text(el).strip()):
        old.append(el)
        el = el.getnext()
    if not old:
        raise RuntimeError("报告模板与预期不符：九、检测结果下面没有“1、…”段落")
    proto = old[0]
    for s in sentences:
        p = copy.deepcopy(proto)
        set_paragraph_text(p, s)
        old[0].addprevious(p)
    for p in old:
        p.getparent().remove(p)


def _fill_result_table(body: etree._Element, results: list[calc.PileResult]) -> None:
    """单桩竖向抗压静载试验结果表：表头统一写法、每根桩一行；表头跨页重复，行不跨页断开。"""
    tbl = wr.table_starting_with(body, "桩号")
    rows = tbl.findall(W_TR)
    header, proto = rows[0], rows[1]
    cells = wr.cells(header)
    if len(cells) != len(RESULT_COLUMNS):
        raise RuntimeError(f"报告模板与预期不符：结果表应有 {len(RESULT_COLUMNS)} 列")
    for tc, name in zip(cells, RESULT_COLUMNS):
        wr.set_cell_text(tc, name)
    wr.set_row_props(header, header=True)
    for p in header.iter(W_P):
        Paragraph(p, None).paragraph_format.keep_with_next = True
    title = _starting(body, "单桩竖向抗压静载试验结果表", "结果表标题")
    Paragraph(title, None).paragraph_format.keep_with_next = True
    for tr in rows[1:]:
        tbl.remove(tr)
    num = calc.num
    for r in results:
        tr = copy.deepcopy(proto)
        texts = (r.pile_no, num(r.length), num(r.diameter), r.design_text, num(r.max_load), num(r.max_settlement),
                 r.ultimate_text, num(r.settlement), r.pile_type, r.remark)
        for tc, s in zip(wr.cells(tr), texts):
            wr.set_cell_text(tc, s)
        wr.set_row_props(tr)
        tbl.append(tr)


# ---------------------------------------------------------------- 附件


_W14 = "http://schemas.microsoft.com/office/word/2010/wordml"
_THEME_FONT_ATTRS = [qn(f"w:{a}") for a in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme")]
_LENGTH = re.compile(r"(桩长[:：]\s*\d+(?:\.\d+)?)(?![\d.]|\s*(?:m|米))")
_DIAMETER = re.compile(r"(桩径[:：]\s*\d+(?:\.\d+)?)(?![\d.]|\s*(?:mm|毫米))")
_PROJECT = re.compile(r"(工程名称[:：]).*$")


def _fill_appendix(doc: Document, piles: list[PileTest], project_name: str) -> None:
    """附件：每根桩复制仪器文件中的汇总表（含上方的标题、工程名称、桩号、桩长桩径）和曲线表（原始 EMF），
    替换模板中作版式参考的 4 根桩；不放详测表（§5）。标题统一为“单桩竖向抗压静载试验汇总表”，
    工程名称用项目信息中的写法，桩长、桩径补单位。每根桩的汇总表、曲线表各从新的一页开始。"""
    body = doc.element.body
    catalog = _starting(body, "2．桩的Q-s", "附件目录第 2 条")
    # 删掉附件目录后面（模板中的 4 根桩）直到文末分节属性之前的全部内容
    removed_rids: set[str] = set()
    el = catalog.getnext()
    while el is not None and el.tag != qn("w:sectPr"):
        nxt = el.getnext()
        removed_rids |= {b.get(qn("r:embed")) for b in el.iter(qn("a:blip"))}
        body.remove(el)
        el = nxt
    used = {b.get(qn("r:embed")) for b in body.iter(qn("a:blip"))}
    for rid in removed_rids - used:
        doc.part.drop_rel(rid)

    end = body.find(qn("w:sectPr"))
    images: dict[str, str] = {}
    doc_pr_ids = [int(x.get("id")) for x in body.iter(qn("wp:docPr")) if (x.get("id") or "").isdigit()]
    next_id = [max(doc_pr_ids, default=0) + 1]
    for pile in piles:
        elements = [copy.deepcopy(p) for p in pile.summary_heading]
        elements.append(copy.deepcopy(pile.summary_table))
        elements.append(_tiny_paragraph())  # 两个表格之间要有段落（曲线表第一段自带段前分页）
        curve = copy.deepcopy(pile.curve_table)
        elements.append(curve)
        title = elements[0]
        set_paragraph_text(title, APPENDIX_TITLE)
        Paragraph(title, None).paragraph_format.page_break_before = True
        first_curve_p = next(curve.iter(W_P))
        Paragraph(first_curve_p, None).paragraph_format.page_break_before = True
        for el in elements:
            _adopt(doc, pile, el, images, next_id)
            for p in el.iter(W_P):
                wr.sub(p, _PROJECT, lambda m: m.group(1) + project_name)
                wr.sub(p, _LENGTH, lambda m: m.group(1) + "m")
                wr.sub(p, _DIAMETER, lambda m: m.group(1) + "mm")
            end.addprevious(el)
    end.addprevious(_tiny_paragraph())  # 文末段落尽量小，避免最后一张曲线表后多出一页空白


def _tiny_paragraph() -> etree._Element:
    return parse_xml(
        f'<w:p {nsdecls("w")}><w:pPr><w:snapToGrid w:val="0"/>'
        '<w:spacing w:before="0" w:after="0" w:line="20" w:lineRule="exact"/>'
        '<w:rPr><w:sz w:val="2"/></w:rPr></w:pPr></w:p>'
    )


def _adopt(doc: Document, pile: PileTest, el: etree._Element, images: dict, next_id: list[int]) -> None:
    """复制来的内容放进报告前的处理：不用原文件的样式和主题字体（报告里没有，套用报告正文的宋体、
    Times New Roman），图片换成报告中的关系编号（相同的图片只存一份），图片编号不重复。"""
    for tag in ("w:tblStyle", "w:pStyle", "w:rStyle"):
        for style in list(el.iter(qn(tag))):
            style.getparent().remove(style)
    for fonts in el.iter(qn("w:rFonts")):
        for attr in _THEME_FONT_ATTRS:
            fonts.attrib.pop(attr, None)
    for node in el.iter():
        for attr in (f"{{{_W14}}}paraId", f"{{{_W14}}}textId"):
            node.attrib.pop(attr, None)
    for doc_pr in el.iter(qn("wp:docPr"), qn("pic:cNvPr")):
        doc_pr.set("id", str(next_id[0]))
        if doc_pr.tag == qn("pic:cNvPr"):
            next_id[0] += 1
    for blip in el.iter(qn("a:blip")):
        blip.set(qn("r:embed"), _copy_image(doc, pile, blip.get(qn("r:embed")), images))


def _copy_image(doc: Document, pile: PileTest, rid: str, images: dict) -> str:
    """把仪器文件中的图片原样（EMF）放进报告，返回报告中的关系编号。"""
    src = pile.document.part.related_parts[rid]
    digest = hashlib.sha1(src.blob).hexdigest()
    if digest not in images:
        ext = src.partname.ext or "bin"
        partname = doc.part.package.next_partname(f"/word/media/image%d.{ext}")
        images[digest] = doc.part.relate_to(ImagePart(partname, src.content_type, src.blob), RT.IMAGE)
    return images[digest]

