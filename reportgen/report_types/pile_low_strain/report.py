"""基桩低应变检测：输出检验检测报告（Word）。

版式依据 `assets/report_reference.docx`（现行报告的脱敏副本，pile-low-strain.md §4）：直接以它为模板，
替换 {{占位符}}，按桩数重建“七、检测结果”汇总表，把波形图文件中的原始 EMF 图连同软件写的标注
插入“九、附图表”（每页一个 5×1 表格），再做与室内空气一致的版式修改和原报告问题的修正（§5）。

- 只填模板、不计算（design.md §7）：统计和段落文字全部来自 `calc`；
- 与室内空气共用的做法（占位符、封面、声明、签字区、页眉、Logo 等）在 `reportgen.common.docx_report`；
- 公司信息、Logo、仪器型号与设备编号来自本机设置（不入库），缺少时报错（逐条中文提示）。
"""

from __future__ import annotations

import copy
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

import docx
from docx.document import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.parts.image import ImagePart
from docx.text.paragraph import Paragraph
from lxml import etree

from reportgen.common import docx_report as wr
from reportgen.common.docx_report import W_P, W_R, W_TC, W_TR, CoverLayout, ReportOutput, fmt_date
from reportgen.common.settings import Settings
from reportgen.common.storage import DEFAULT_DATA_DIR

from . import calc
from .models import PARTICIPANT_ROLES, Inputs, PileProject, ValidationError, detection_dates, input_warnings, instrument, validate
from .readers import PileRecord, Waveforms

TEMPLATE = Path(__file__).parent / "assets" / "report_reference.docx"

# 封面“工程名称”“委托单位”“检测类别”三栏，做法与室内空气相同（下划线起止对齐、长名称换行）
COVER = CoverLayout(label_start=1400)  # 下划线右端用公共默认值，三种报告一致
_COVER_TEMPLATE_LINES = 3  # 模板中三栏各 1 行；行数变化时增减封面下方的空段落，封面总高度不变
_COVER_BLANKS_PER_LINE = 2

# 声明第 6 条（用户 2026-12-01 提供）。第 1、4 条与室内空气相同（docx_report.fix_statement）
STATEMENT_6 = (
    "委托方应对其提供的工程技术资料的真实性、准确性负责，本公司对检测数据及检测结果的真实性、准确性负责，"
    "检测结果仅适用于本次实际受检对象及所检项目。"
)

FIGURES_PER_PAGE = 5  # 附图每页 5 张，沿用仪器软件导出文件的版式

# 结果表的列（与模板表头一致）
RESULT_COLUMNS = ("序号", "桩号", "测试日期", "桩长(m)", "桩径(mm)", "强度", "波速(m/s)", "桩身完整性", "类别")


# ---------------------------------------------------------------- 对外接口


def report_filename(project: PileProject) -> str:
    """输出文件名：就是报告编号，如 XX-DJJC-2026-001.docx（用户 2026-12-01 要求）。没填报告编号时用项目编号。"""
    stem = project.info.report_no or project.id
    return wr.safe_filename(stem) + ".docx"


def report_problems(
    project: PileProject, inputs: Inputs, settings: Settings, data_root: Path | str = DEFAULT_DATA_DIR
) -> tuple[list[str], list[str]]:
    """输出报告前的检查（不生成文档）：(错误, 提示)。

    错误为输出报告必需而缺少的公司信息、项目信息、仪器信息，Logo 文件不存在等（与 `build_report` 报的相同）；
    提示为 Logo 未配置、出现Ⅲ/Ⅳ类桩但没填补充结论等不影响输出的问题。录入数据和上传文件的校验见 `models.validate`。
    """
    errors = _info_errors(project, settings)
    notices = _severe_notices(project, inputs)
    try:
        notices = wr.logo_files(settings, data_root)[1] + notices
    except ValidationError as e:
        errors += e.errors
    return errors, notices


def build_report(
    project: PileProject,
    inputs: Inputs,
    settings: Settings,
    data_root: Path | str = DEFAULT_DATA_DIR,
    template: Path | str = TEMPLATE,
) -> ReportOutput:
    """生成检验检测报告。inputs 为 `models.load_inputs(project)` 读出的两个文件。

    录入数据、上传文件或本机设置缺少时抛出 ValidationError（逐条中文提示）。
    """
    errors = validate(project, inputs) + _info_errors(project, settings)
    if errors:
        raise ValidationError(errors)
    logos, notices = wr.logo_files(settings, data_root)
    piles = inputs.summary.piles
    values = _placeholders(project, inputs, settings)

    doc = docx.Document(str(template))
    body = doc.element.body
    _fill_cover(body, project.info.project_name, project.info.client)
    _fix_template(body)
    _fix_first_page(body)
    wr.fill_signature(body, wr.sign_slots(_text_width(doc.sections[-1])))
    _fill_result_table(body, piles)
    # Logo 先换（封面占位图是正文中的第一张图），再插入波形图
    if "cover_logo" in logos:
        wr.replace_image(doc.part, _cover_blip(body), logos["cover_logo"])
    header = doc.sections[-1].header.part
    if "header_logo" in logos:
        wr.replace_logo(header, logos["header_logo"])
    _fill_figures(doc, inputs.waveforms)

    wr.fill_placeholders(doc, values)
    # 封面单独一节，正文从“声明”起重新编页码（第 1 页），“共 N 页”用本节页数（SECTIONPAGES），不含封面（与原报告一致）。
    # Word 打开时重新计算；缓存值写估计的页数，供不重新计算域的软件显示
    wr.use_page_count_field(header.element, cached="8", field_name="SECTIONPAGES",
                            display=str(estimated_pages(len(piles))))
    wr.remove_header_line(doc.sections[0].header.paragraphs)  # 封面不要页眉横线
    wr.clean_metadata(doc, f"{project.output_report_no} 检验检测报告")
    wr.check_no_placeholders(doc)
    return ReportOutput(doc, warnings=input_warnings(project, inputs), notices=notices + _severe_notices(project, inputs))


def write_report(
    project: PileProject, inputs: Inputs, settings: Settings, out_dir: Path | str, data_root: Path | str = DEFAULT_DATA_DIR
) -> ReportOutput:
    """生成并保存到 out_dir（建议用不入库的 output/），返回值的 path 为文件路径。"""
    output = build_report(project, inputs, settings, data_root)
    path = Path(out_dir) / report_filename(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    output.document.save(str(path))
    output.path = path
    return output


def estimated_pages(pile_count: int) -> int:
    """正文（不含封面）的估计页数：声明、首页、概况至方法 3 页、检测结果与结论（汇总表约 45 行一页）、
    附图（每页 5 张）。只用作“共 N 页”域的缓存值，Word 打开时按实际排版重新计算。"""
    table_pages = 1 + max(0, -(-(pile_count - 30) // 45))
    return 2 + 3 + table_pages + -(-pile_count // FIGURES_PER_PAGE)


@dataclass(frozen=True)
class Preview:
    """预览页显示的统计和段落（与报告中的文字相同）。"""

    statistics: calc.Statistics
    paragraphs: calc.Paragraphs
    test_date: str  # 首页的检测日期写法


def preview(project: PileProject, inputs: Inputs, settings: Settings) -> Preview | None:
    """录入完整时返回统计和段落文字，否则为 None。"""
    if validate(project, inputs):
        return None
    dates = detection_dates(project, inputs)
    return Preview(
        calc.statistics(inputs.summary.piles, project.total_piles),
        _paragraphs(project, inputs, settings),
        calc.date_header_text(dates),
    )


# ---------------------------------------------------------------- 占位符的值


def _info_errors(project: PileProject, settings: Settings) -> list[str]:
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
    model, serial = instrument(settings)
    if not model:
        errors.append("本机设置未填写低应变检测仪器型号")
    if not serial:
        errors.append("本机设置未填写低应变检测仪器设备编号")
    return errors


def _severe_notices(project: PileProject, inputs: Inputs) -> list[str]:
    if inputs.summary and any(p.category.severe for p in inputs.summary.piles) and not project.supplement.strip():
        return ["出现Ⅲ类或Ⅳ类桩，还没有填写补充结论（在“项目信息”页填写，接在结论后面）"]
    return []


def _participants(project: PileProject) -> dict[str, str]:
    """参建单位，未填写的填“/”。"""
    return {attr: (getattr(project.info.participants, attr).strip() or "/") for attr, _ in PARTICIPANT_ROLES}


def _paragraphs(project: PileProject, inputs: Inputs, settings: Settings) -> calc.Paragraphs:
    info = project.info
    return calc.paragraphs(
        piles=inputs.summary.piles,
        total=project.total_piles,
        project_name=info.project_name,
        project_address=info.project_address,
        client=info.client,
        company=settings.company,
        participants=_participants(project),
        pile_types=project.pile_types,
        strength_percent=project.strength_percent,
        dates=detection_dates(project, inputs),
        supplement=project.supplement,
    )


def _placeholders(project: PileProject, inputs: Inputs, settings: Settings) -> dict[str, str]:
    company, _ = wr.company_placeholders(settings)
    info = project.info
    parts = _participants(project)
    paragraphs = _paragraphs(project, inputs, settings)
    model, serial = instrument(settings)
    return {
        **company,
        "report_no": info.report_no,
        "project_name": info.project_name,
        "project_address": info.project_address,
        "client": info.client,
        "client_phone": info.client_phone.strip() or "/",  # 联系电话可以不填，留空填“/”（用户 2026-12-01 确定）
        "inspectors": "、".join(n.strip() for n in info.inspectors if n.strip()),
        "test_date": calc.date_header_text(detection_dates(project, inputs)),
        "report_date": fmt_date(info.report_date),
        "pile_count": str(len(inputs.summary.piles)),
        "builder": parts["owner"],
        "designer": parts["designer"],
        "supervisor": parts["supervisor"],
        "constructor": parts["contractor"],
        "instrument_model": model,
        "instrument_serial": serial,
        "overview_parties": paragraphs.overview_parties,
        "overview_piles": paragraphs.overview_piles,
        "overview_commission": paragraphs.overview_commission,
        "conclusion_summary": paragraphs.conclusion_summary,
        "conclusion_final": paragraphs.conclusion_final,
    }


# ---------------------------------------------------------------- 封面、固定修正


def _text_width(section) -> int:
    """版心宽（缇）。"""
    return section.page_width.twips - section.left_margin.twips - section.right_margin.twips


def _fill_cover(body: etree._Element, project_name: str, client: str) -> None:
    """封面三栏（与室内空气一致）：下划线起止对齐；值从下划线起点左对齐；长名称换行，封面总高度不变。"""
    name_p = wr.find_paragraph(body, lambda t: t.replace(" ", "").startswith("工程名称："), "封面工程名称")
    client_p = wr.find_paragraph(body, lambda t: t.replace(" ", "").startswith("委托单位："), "封面委托单位")
    category = wr.find_paragraph(body, lambda t: t.replace(" ", "").startswith("检测类别："), "封面检测类别")
    category_text = wr.text(category).split("：", 1)[1].strip()
    lines = len(wr.fill_cover_field(name_p, "工程名称：", project_name, COVER))
    lines += len(wr.fill_cover_field(client_p, "委托单位：", client, COVER))
    lines += len(wr.fill_cover_field(category, "检测类别：", category_text, COVER))
    wr.keep_cover_height(body, category, (lines - _COVER_TEMPLATE_LINES) * _COVER_BLANKS_PER_LINE)


_LETTER_CATEGORY = re.compile(r"(?<![A-Za-z])(IV|III|II|I)(?=类桩)")
_ROMAN = {"I": "Ⅰ", "II": "Ⅱ", "III": "Ⅲ", "IV": "Ⅳ"}


def _fix_template(body: etree._Element) -> None:
    """声明、规范编号写法、小标题序号等固定修正（pile-low-strain.md §5）。"""
    wr.fix_statement(body, STATEMENT_6)
    wr.apply_replacements(body, [
        # 规范编号统一写作“JGJ 106-2014”，中文语句中的括号用全角
        (lambda t: t.startswith("《建筑基桩检测技术规范》JGJ"), "JGJ 106－2014", "JGJ 106-2014", "首页检测依据"),
        (lambda t: t.startswith("1、《建筑基桩检测技术规范》"), "(JGJ106-2014)", "（JGJ 106-2014）", "四、检测依据第 1 条"),
        (lambda t: t.startswith("本次检测，严格依据JGJ106-2014"), "JGJ106-2014", "JGJ 106-2014", "五、检测方法第 1 段"),
        # 五、检测方法的小标题序号 1、2、3、3、4 改为 1、2、3、4、5
        (lambda t: t.startswith("4、桩身完整性判定"), "4、", "5、", "五、检测方法第 5 个小标题"),
        (lambda t: t.startswith("3、桩身完整性分类"), "3、", "4、", "五、检测方法第 4 个小标题"),
        # 公式说明中的破折号改为减号
        (lambda t: t.startswith("Ci——第i根"), "| Ci—Cm|", "|Ci−Cm|", "桩身波速公式说明"),
        # 汇总表上方“工程名称”用全角冒号
        (lambda t: t.startswith("工程名称:{{project_name}}"), "工程名称:", "工程名称：", "汇总表上方工程名称"),
    ])
    # “I类桩”（字母）统一为“Ⅰ类桩”（罗马数字）
    replaced = sum(wr.sub(p, _LETTER_CATEGORY, lambda m: _ROMAN[m.group(1)]) for p in list(body.iter(W_P)))
    if not replaced:
        raise RuntimeError("报告模板与预期不符：五、检测方法中没有字母写法的“I类桩”")
    # “八、结论”后多余的制表符
    heading = wr.find_paragraph(body, lambda t: t.strip() == "八、结论", "“八、结论”标题")
    for tab in list(heading.iter(qn("w:tab"))):
        if tab.getparent().tag == W_R:
            tab.getparent().remove(tab)
    # 六、检测设备表：“主机”改为“基桩低应变检测仪”（用户 2026-12-01 要求）
    equipment = wr.table_starting_with(body, "检测设备")
    host = [p for p in equipment.iter(W_P) if wr.text(p).strip() == "主机"]
    if len(host) != 1:
        raise RuntimeError("报告模板与预期不符：检测设备表中应有一格“主机”")
    wr.replace_literal(host[0], "主机", "基桩低应变检测仪")
    _widen_first_column(equipment, 2400)  # 8 个小四号字放一行；多出的宽度从最后一列“备注”（只有“/”）扣
    # 五、检测方法中的分类表、判定表，六、检测设备表：表格不跨页断开，与上方的小标题在同一页
    for prefix, title in (("桩身完整性类别", "4、桩身完整性分类"), ("类别", "5、桩身完整性判定"), ("检测设备", "低应变现场检测设备一览表")):
        _keep_together(wr.table_starting_with(body, prefix),
                       wr.find_paragraph(body, lambda t, title=title: t.strip().startswith(title), f"“{title}”"))
    # 汇总表标题、“工程名称”与表格在同一页
    title = wr.find_paragraph(body, lambda t: t.startswith("工程名称："), "汇总表上方工程名称")
    Paragraph(title, None).paragraph_format.keep_with_next = True
    for p in wr.table_starting_with(body, "低应变反射波法检测结果汇总表").iter(W_P):
        Paragraph(p, None).paragraph_format.keep_with_next = True


def _widen_first_column(tbl: etree._Element, width: int) -> None:
    """第一列放宽到 width 缇，多出的宽度从最后一列扣，表格总宽不变（各行都没有合并单元格时）。"""
    cols = tbl.find(qn("w:tblGrid")).findall(qn("w:gridCol"))
    extra = width - int(cols[0].get(qn("w:w")))
    if extra <= 0:
        return
    rows = [tr.findall(W_TC) for tr in tbl.findall(W_TR)]
    if any(len(tcs) != len(cols) for tcs in rows):
        raise RuntimeError("报告模板与预期不符：检测设备表有合并单元格")
    for i, delta in ((0, extra), (-1, -extra)):
        cols[i].set(qn("w:w"), str(int(cols[i].get(qn("w:w"))) + delta))
        for tcs in rows:
            tc_w = tcs[i].find(f"{qn('w:tcPr')}/{qn('w:tcW')}")
            tc_w.set(qn("w:w"), str(int(tc_w.get(qn("w:w"))) + delta))


def _keep_together(tbl: etree._Element, title: etree._Element) -> None:
    """小表格整张排在同一页，并与上方的标题在同一页。"""
    Paragraph(title, None).paragraph_format.keep_with_next = True
    rows = tbl.findall(W_TR)
    for tr in rows:
        wr.set_row_props(tr)
        if tr is not rows[-1]:
            for p in tr.iter(W_P):
                Paragraph(p, None).paragraph_format.keep_with_next = True


def _fix_first_page(body: etree._Element) -> None:
    """首页：信息表原来是浮动表格，“签字：”被排到了表格上方（原报告的问题）；改为普通表格，签字区跟在表格后面。
    报告日期靠右。"""
    table = wr.table_starting_with(body, "工程名称")
    tbl_pr = table.find(qn("w:tblPr"))
    for tag in ("w:tblpPr", "w:tblOverlap"):
        el = tbl_pr.find(qn(tag))
        if el is not None:
            tbl_pr.remove(el)
    # 原来浮动表格定位在下一页；改为普通表格后，用第一行段落的“段前分页”让首页从新的一页开始
    first = next(table.iter(W_P))
    Paragraph(first, None).paragraph_format.page_break_before = True
    date_p = wr.find_paragraph(body, lambda t: t.startswith("报告日期："), "报告日期")
    for r in list(date_p.iter(W_R)):  # 去掉模板占位符后面的空 run
        if not wr.text(r) and r.find(qn("w:tab")) is None and r.find(qn("w:drawing")) is None:
            r.getparent().remove(r)
    fmt = Paragraph(date_p, None).paragraph_format
    fmt.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    fmt.first_line_indent = 0
    # “一、工程概况”从新的一页开始（首页只有信息表和签字区；原来跟在报告日期后面，落在首页底部）
    wr.page_break_before(body, wr.find_paragraph(body, lambda t: t.strip() == "一、工程概况", "“一、工程概况”标题"))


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


# ---------------------------------------------------------------- 七、检测结果


def _fill_result_table(body: etree._Element, piles: list[PileRecord]) -> None:
    """汇总表：表头 + 每根桩一行（文字照抄汇总表，类别统一为罗马数字）。表头跨页重复，行不跨页断开。"""
    tbl = wr.table_starting_with(body, "序号")
    rows = tbl.findall(W_TR)
    header, proto = rows[0], rows[1]
    headers = tuple(wr.text(tc).replace(" ", "") for tc in wr.cells(header))
    if headers != RESULT_COLUMNS:
        raise RuntimeError(f"报告模板与预期不符：结果表表头应为 {'、'.join(RESULT_COLUMNS)}")
    wr.set_row_props(header, header=True)
    for p in header.iter(W_P):  # 表头与第一根桩在同一页（标题、“工程名称”又与表头在同一页）
        Paragraph(p, None).paragraph_format.keep_with_next = True
    for tr in rows[1:]:
        tbl.remove(tr)
    for pile in piles:
        tr = copy.deepcopy(proto)
        texts = (pile.seq, pile.pile_no, pile.test_date_text, str(pile.length), str(pile.diameter), pile.strength,
                 str(pile.wave_speed), pile.integrity, pile.category.value)
        for tc, s in zip(wr.cells(tr), texts):
            wr.set_cell_text(tc, s)
        wr.set_row_props(tr)
        tbl.append(tr)


# ---------------------------------------------------------------- 九、附图表


_W14 = "http://schemas.microsoft.com/office/word/2010/wordml"


def _fill_figures(doc: Document, waveforms: Waveforms) -> None:
    """把波形图文件中每根桩的格子（软件写的桩号、桩长等标注 + 原始 EMF 图）按顺序复制到“九、附图表”，
    每页一个 5×1 表格，替换模板中的两张截图占位图；最后接“（此页以下无正文）”。

    原格子比本报告的版心宽，按比例缩小（宽、高、图片同比例），字号不变。
    """
    body = doc.element.body
    heading = wr.find_paragraph(body, lambda t: t.strip().startswith("九、附图表"), "“九、附图表”标题")
    # 附图从新的一页开始，标题在第一页附图上方（原来靠空段落定位，结论变长时会错位）
    wr.page_break_before(body, heading)
    end_p = heading.getnext()
    if end_p is None or end_p.tag != W_P or wr.text(end_p).strip() != "（此页以下无正文）":
        raise RuntimeError("报告模板与预期不符：附图标题后应为截图和“（此页以下无正文）”")
    old_rids = [b.get(qn("r:embed")) for b in end_p.iter(qn("a:blip"))]
    if len(old_rids) != 2:
        raise RuntimeError("报告模板与预期不符：附图表中应有两张截图占位图")
    for drawing in list(end_p.iter(qn("w:drawing"))):
        run = drawing.getparent()
        run.getparent().remove(run)
    for rid in old_rids:
        doc.part.drop_rel(rid)

    width = _text_width(doc.sections[-1])
    images: dict[str, str] = {}  # 图片内容摘要 → 报告中的关系编号（相同的图片只存一份）
    doc_pr_ids = [int(x.get("id")) for x in body.iter(qn("wp:docPr")) if (x.get("id") or "").isdigit()]
    next_id = max(doc_pr_ids, default=0) + 1
    blocks = waveforms.blocks
    for start in range(0, len(blocks), FIGURES_PER_PAGE):
        if start:  # 每页一个表格：表格之间放一个段前分页的极小段落
            end_p.addprevious(parse_xml(
                f'<w:p {nsdecls("w")}><w:pPr><w:pageBreakBefore/><w:snapToGrid w:val="0"/>'
                '<w:spacing w:before="0" w:after="0" w:line="20" w:lineRule="exact"/>'
                '<w:rPr><w:sz w:val="2"/></w:rPr></w:pPr></w:p>'
            ))
        tbl = _figure_table(width)
        for block in blocks[start : start + FIGURES_PER_PAGE]:
            tr, next_id = _figure_row(doc, waveforms, block, width, images, next_id)
            tbl.append(tr)
        end_p.addprevious(tbl)


def _figure_table(width: int) -> etree._Element:
    borders = "".join(f'<w:{side} w:val="nil"/>' for side in ("top", "left", "bottom", "right", "insideH", "insideV"))
    margins = "".join(f'<w:{side} w:w="0" w:type="dxa"/>' for side in ("top", "left", "bottom", "right"))
    return parse_xml(
        f'<w:tbl {nsdecls("w")}><w:tblPr><w:tblW w:w="{width}" w:type="dxa"/><w:jc w:val="center"/>'
        f'<w:tblBorders>{borders}</w:tblBorders><w:tblLayout w:type="fixed"/><w:tblCellMar>{margins}</w:tblCellMar>'
        f'</w:tblPr><w:tblGrid><w:gridCol w:w="{width}"/></w:tblGrid></w:tbl>'
    )


def _figure_row(doc: Document, waveforms: Waveforms, block, width: int, images: dict, next_id: int):
    """一根桩一行：复制原格子的内容，按版心宽同比例缩小，图片换成报告中的关系编号。"""
    src = block.element
    if src.tag == W_TC:
        src_tr = src.getparent()
        src_w = _twips(src.find(f"{qn('w:tcPr')}/{qn('w:tcW')}"), default=width)
        content = [copy.deepcopy(el) for el in src if el.tag != qn("w:tcPr")]
        tc_pr = copy.deepcopy(src.find(qn("w:tcPr")))
        tr_pr = copy.deepcopy(src_tr.find(qn("w:trPr")))
    else:  # 图片不在表格里：只有图片所在的段落
        src_w = max(width, _drawing_twips(src))
        content, tc_pr, tr_pr = [copy.deepcopy(src)], None, None
    factor = min(1.0, width / src_w) if src_w else 1.0

    tr = OxmlElement("w:tr")
    if tr_pr is None:
        tr_pr = OxmlElement("w:trPr")
    for el in tr_pr.findall(qn("w:wBefore")) + tr_pr.findall(qn("w:wAfter")):
        tr_pr.remove(el)
    tr.append(tr_pr)
    wr.set_row_props(tr)  # 一根桩的格子不跨页
    tc = OxmlElement("w:tc")
    tr.append(tc)
    if tc_pr is None:
        tc_pr = parse_xml(f'<w:tcPr {nsdecls("w")}><w:tcW w:w="{width}" w:type="dxa"/></w:tcPr>')
    tc.append(tc_pr)
    for el in content:
        tc.append(el)
    _scale(tr, factor)
    tc_pr.find(qn("w:tcW")).set(qn("w:w"), str(width))
    tc_pr.find(qn("w:tcW")).set(qn("w:type"), "dxa")
    if content[-1].tag != W_P:  # 单元格必须以段落结尾
        tc.append(OxmlElement("w:p"))

    for el in tr.iter():
        for attr in (f"{{{_W14}}}paraId", f"{{{_W14}}}textId"):
            el.attrib.pop(attr, None)
    for doc_pr in tr.iter(qn("wp:docPr"), qn("pic:cNvPr")):
        doc_pr.set("id", str(next_id))
        if doc_pr.tag == qn("pic:cNvPr"):
            next_id += 1
    for blip in tr.iter(qn("a:blip")):
        blip.set(qn("r:embed"), _copy_image(doc, waveforms, blip.get(qn("r:embed")), images))
    for p in tr.iter(W_P):
        _neutral_paragraph(p)
    return tr, next_id


def _copy_image(doc: Document, waveforms: Waveforms, rid: str, images: dict) -> str:
    """把波形图文件中的图片原样（EMF 等）放进报告，返回报告中的关系编号。"""
    src = waveforms.document.part.related_parts[rid]
    digest = hashlib.sha1(src.blob).hexdigest()
    if digest not in images:
        ext = src.partname.ext or "bin"
        partname = doc.part.package.next_partname(f"/word/media/image%d.{ext}")
        part = ImagePart(partname, src.content_type, src.blob)
        images[digest] = doc.part.relate_to(part, RT.IMAGE)
    return images[digest]


def _twips(el: etree._Element | None, default: int) -> int:
    if el is None or el.get(qn("w:type"), "dxa") != "dxa":
        return default
    return int(el.get(qn("w:w")))


def _drawing_twips(el: etree._Element) -> int:
    extents = [int(e.get("cx")) for e in el.iter(qn("wp:extent"))]
    return max(extents, default=0) // 635


def _scale(root: etree._Element, factor: float) -> None:
    """宽度、行高、图片尺寸按同一比例缩小（字号不变）。"""
    if factor >= 1:
        return

    def scaled(value: str) -> str:
        return str(round(int(value) * factor))

    for tag in ("w:tblW", "w:tcW", "w:tblInd", "w:gridCol"):
        for el in root.iter(qn(tag)):
            if el.get(qn("w:type"), "dxa") == "dxa" and el.get(qn("w:w")):
                el.set(qn("w:w"), scaled(el.get(qn("w:w"))))
    for el in root.iter(qn("w:trHeight")):
        el.set(qn("w:val"), scaled(el.get(qn("w:val"))))
    for el in root.iter(qn("wp:extent"), qn("a:ext")):
        el.set("cx", scaled(el.get("cx")))
        el.set("cy", scaled(el.get("cy")))
    _sync_grid(root)


def _sync_grid(root: etree._Element) -> None:
    """嵌套表格的列宽（tblGrid）按第一行各格的宽度重写：仪器软件导出的两者不一致，
    缩小后按列宽排版时“强度等级: C30”等标注会折行。"""
    for tbl in root.iter(qn("w:tbl")):
        grid = tbl.find(qn("w:tblGrid"))
        first = tbl.find(W_TR)
        if grid is None or first is None:
            continue
        cols = grid.findall(qn("w:gridCol"))
        tcs = first.findall(W_TC)
        if len(cols) != len(tcs) or any(tc.find(f"{qn('w:tcPr')}/{qn('w:gridSpan')}") is not None for tc in tcs):
            continue
        widths = [tc.find(f"{qn('w:tcPr')}/{qn('w:tcW')}") for tc in tcs]
        if all(w is not None and w.get(qn("w:type"), "dxa") == "dxa" for w in widths):
            for col, w in zip(cols, widths):
                col.set(qn("w:w"), w.get(qn("w:w")))


def _neutral_paragraph(p: etree._Element) -> None:
    """复制来的段落不用原文件的样式（报告里没有这些样式），首行缩进、段前段后为 0，不对齐网格，
    避免套用报告正文的首行缩进和行距后挤乱格子。"""
    ppr = p.find(qn("w:pPr"))
    if ppr is None:
        ppr = OxmlElement("w:pPr")
        p.insert(0, ppr)
    style = ppr.find(qn("w:pStyle"))
    if style is not None:
        ppr.remove(style)
    fmt = Paragraph(p, None).paragraph_format
    if fmt.first_line_indent is None:
        fmt.first_line_indent = 0
    ind = ppr.find(qn("w:ind"))
    for attr in ("firstLineChars", "leftChars", "hangingChars"):
        ind.attrib.pop(qn(f"w:{attr}"), None)
    if fmt.space_before is None:
        fmt.space_before = 0
    if fmt.space_after is None:
        fmt.space_after = 0
    if ppr.find(qn("w:snapToGrid")) is None:
        snap = OxmlElement("w:snapToGrid")
        snap.set(qn("w:val"), "0")
        ppr.append(snap)
    _sort_ppr(ppr)


# w:pPr 子元素的规定顺序（Word 对顺序敏感）
_PPR_ORDER = [qn(f"w:{t}") for t in (
    "pStyle", "keepNext", "keepLines", "pageBreakBefore", "framePr", "widowControl", "numPr", "suppressLineNumbers",
    "pBdr", "shd", "tabs", "suppressAutoHyphens", "kinsoku", "wordWrap", "overflowPunct", "topLinePunct",
    "autoSpaceDE", "autoSpaceDN", "bidi", "adjustRightInd", "snapToGrid", "spacing", "ind", "contextualSpacing",
    "mirrorIndents", "suppressOverlap", "jc", "textDirection", "textAlignment", "textboxTightWrap",
    "outlineLvl", "divId", "cnfStyle", "rPr", "sectPr", "pPrChange",
)]


def _sort_ppr(ppr: etree._Element) -> None:
    children = list(ppr)
    children.sort(key=lambda el: _PPR_ORDER.index(el.tag) if el.tag in _PPR_ORDER else len(_PPR_ORDER))
    for el in children:
        ppr.append(el)
