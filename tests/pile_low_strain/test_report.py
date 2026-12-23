"""检验检测报告输出：占位符、段落、结果表、附图（原始 EMF、每页 5 张）、版式修改与原报告问题修正、Logo、页数域。"""

import docx
import pytest
from docx.enum.text import WD_TAB_ALIGNMENT
from docx.oxml.ns import qn

from reportgen.common.docx_report import BLANK_DATE, STATEMENT_1_NEW
from reportgen.report_types.pile_low_strain import models, report
from reportgen.report_types.pile_low_strain.models import ValidationError

from ..indoor_air.test_report import fake_png
from .factory import WAVEFORMS, Row, make_project, make_settings, sample_rows


def build(tmp_path, project=None, settings=None):
    project = project or make_project(tmp_path)
    return report.build_report(project, models.load_inputs(project, tmp_path), settings or make_settings(), tmp_path)


def all_text(doc) -> str:
    parts = [doc.part] + [p for p in doc.part.package.iter_parts() if p.partname.startswith("/word/header")
                          or p.partname.startswith("/word/footer")]
    return "".join(t.text or "" for part in parts for t in part.element.iter(qn("w:t")))


def body_texts(doc) -> list[str]:
    return ["".join(t.text or "" for t in p.iter(qn("w:t"))) for p in doc.element.body.iter(qn("w:p"))]


def test_sample_report(tmp_path):
    output = build(tmp_path)
    doc = output.document
    text = all_text(doc)
    assert "{{" not in text
    for expected in (
        "XX-DJJC-2026-001", "示例工程", "示例委托单位", "0000-0000000", "2026.10.13", "6根", "检测员甲、检测员乙",
        "建设单位：示例建设单位", "RSM-PRT(T)", "SB-001", "报告日期：2026年10月22日",
        "示例检测公司", "示例市示例路1号",
    ):
        assert expected in text, expected
    texts = body_texts(doc)
    assert "该工程位于示例市示例路1号，由示例建设单位建设；示例设计单位设计；示例监理单位监理；示例施工单位施工。" in texts
    assert any(t.startswith("依据《建筑基桩检测技术规范》（JGJ 106-2014）对示例工程6根工程桩") for t in texts)
    assert "本次低应变试验共检测6根工程桩，其中 Ⅰ 类桩5根，占所测桩数的83.33%， Ⅱ 类桩1根，占所测桩数的16.67%。" in texts
    assert output.warnings == []
    assert output.notices == ["本机设置未配置封面 Logo，报告中保留灰色占位图", "本机设置未配置页眉 Logo，报告中保留灰色占位图"]
    assert doc.core_properties.title == "XX-DJJC-2026-001 检验检测报告"


def result_rows(doc):
    tbl = next(t for t in doc.tables if t.rows[0].cells[0].text.strip() == "序号")
    return [[c.text for c in row.cells] for row in tbl.rows]


def test_result_table_rows(tmp_path):
    rows = [Row(f"ZH{i}", length="40.50" if i == 3 else "37.0") for i in range(1, 13)]
    rows[5] = Row("ZH6", category="III", integrity="桩身有明显缺陷")
    doc = build(tmp_path, make_project(tmp_path, rows)).document
    table = result_rows(doc)
    assert table[0] == ["序号", "桩号", "测试日期", "桩长(m)", "桩径(mm)", "强度", "波速(m/s)", "桩身完整性", "类别"]
    assert len(table) == 13
    assert table[3] == ["3", "ZH3", "2026-10-13", "40.50", "800", "C30", "3800", "桩身完整", "Ⅰ"]  # 原写法
    assert table[6][-1] == "Ⅲ"  # 字母写法统一为罗马数字
    tbl = next(t for t in doc.tables if t.rows[0].cells[0].text.strip() == "序号")
    assert tbl.rows[0]._tr.find(f"{qn('w:trPr')}/{qn('w:tblHeader')}") is not None  # 表头跨页重复


def figure_tables(doc):
    """附图：每个 5×1 表格的各行中图片的数量。"""
    body = doc.element.body
    heading = next(p for p in body.iter(qn("w:p")) if "".join(t.text or "" for t in p.iter(qn("w:t"))).startswith("九、附图表"))
    tables = []
    el = heading.getnext()
    while el is not None:
        if el.tag == qn("w:tbl"):
            tables.append(el)
        el = el.getnext()
    return heading, tables


@pytest.mark.parametrize("count, pages", [(6, [5, 1]), (5, [5]), (12, [5, 5, 2])])
def test_figures_five_per_page(tmp_path, count, pages):
    rows = [Row(f"P{i}") for i in range(1, count + 1)]
    doc = build(tmp_path, make_project(tmp_path, rows)).document
    heading, tables = figure_tables(doc)
    assert [len(t.findall(qn("w:tr"))) for t in tables] == pages
    for t in tables:
        for tr in t.findall(qn("w:tr")):
            assert len(list(tr.iter(qn("a:blip")))) == 1
    # 各表格之间是段前分页的段落；附图标题段前分页；最后接“（此页以下无正文）”
    for t in tables[1:]:
        assert t.getprevious().find(f"{qn('w:pPr')}/{qn('w:pageBreakBefore')}") is not None
    assert heading.find(f"{qn('w:pPr')}/{qn('w:pageBreakBefore')}") is not None
    end = tables[-1].getnext()
    assert "".join(x.text or "" for x in end.iter(qn("w:t"))) == "（此页以下无正文）"
    # 按顺序对应：第 n 个格子是第 n 根桩（格子里软件写的桩号标注）
    labels = ["".join(x.text or "" for x in tr.iter(qn("w:t"))) for t in tables for tr in t.findall(qn("w:tr"))]
    assert [s.split("桩长")[0] for s in labels] == [f"桩号:P{i}" for i in range(1, count + 1)]


def test_figures_are_original_emf(tmp_path):
    """直接插入原始 EMF（不截图、不转换），按顺序：第 n 张图是波形图文件中的第 n 张；替换模板的两张截图占位图。"""
    project = make_project(tmp_path)
    models.stored_path(tmp_path, project, "waveforms").write_bytes(WAVEFORMS.read_bytes())  # 用原样例（6 张图各不相同）
    doc = build(tmp_path, project).document
    source = docx.Document(str(WAVEFORMS))
    expected = [source.part.related_parts[b.get(qn("r:embed"))].blob for b in source.element.body.iter(qn("a:blip"))]
    assert len(set(expected)) == 6
    _, tables = figure_tables(doc)
    parts = [doc.part.related_parts[b.get(qn("r:embed"))] for t in tables for b in t.iter(qn("a:blip"))]
    assert [p.blob for p in parts] == expected
    assert {p.content_type for p in parts} == {"image/x-emf"}
    # 模板中附图的两张截图占位图（“九、附图表”后面那段里的两张）不再出现
    template = docx.Document(str(report.TEMPLATE))
    t_heading, _ = figure_tables(template)
    placeholders = {template.part.related_parts[b.get(qn("r:embed"))].blob for b in t_heading.getnext().iter(qn("a:blip"))}
    assert len(placeholders) == 2
    used = {doc.part.related_parts[b.get(qn("r:embed"))].blob for b in doc.element.body.iter(qn("a:blip"))}
    assert not (placeholders & used)
    ids = [int(x.get("id")) for x in doc.element.body.iter(qn("wp:docPr"))]
    assert len(ids) == len(set(ids))  # 图片编号不重复


def test_figures_scaled_to_text_width(tmp_path):
    doc = build(tmp_path).document
    section = doc.sections[-1]
    width = section.page_width.twips - section.left_margin.twips - section.right_margin.twips
    _, tables = figure_tables(doc)
    for t in tables:
        for tc_w in t.iter(qn("w:tcW")):
            assert int(tc_w.get(qn("w:w"))) <= width
        for extent in t.iter(qn("wp:extent")):
            assert int(extent.get("cx")) / 635 <= width


def test_layout_fixes(tmp_path):
    """与室内空气一致的版式修改、原报告问题的修正（pile-low-strain.md §5）。"""
    doc = build(tmp_path).document
    texts = body_texts(doc)
    text = "".join(texts)
    i = texts.index("声明")
    # 第 1、4 条与室内空气相同；第 6 条为用户 2026-12-01 提供的写法
    assert texts[i + 1] == "1.本检验检测报告无我公司“检测机构资质专用章”、“检测专用章”及“骑缝章”无效；"
    assert texts[i + 1] == "1.本检验检测报告无我公司" + STATEMENT_1_NEW
    assert texts[i + 4] == "4.未经本公司书面批准，不得部分复制检验检测报告（完整复制除外）；"
    assert texts[i + 6] == (
        "6.委托方应对其提供的工程技术资料的真实性、准确性负责，本公司对检测数据及检测结果的真实性、准确性负责，"
        "检测结果仅适用于本次实际受检对象及所检项目。"
    )
    assert "JGJ106" not in text and "－2014" not in text and "(JGJ" not in text
    assert "《建筑基桩检测技术规范》JGJ 106-2014" in texts
    assert "1、《建筑基桩检测技术规范》（JGJ 106-2014）；" in texts
    assert "I类桩" not in text and "选取不少于5根Ⅰ类桩的桩身波速值" in text
    assert "|Ci−Cm|/Cm" in text and "Ci—Cm" not in text
    headings = [t[:2] for t in texts if t[:2] in ("1、", "2、", "3、", "4、", "5、") and t.endswith(("：", "流程"))]
    assert headings == ["1、", "2、", "3、", "4、", "5、"]
    assert "工程名称：示例工程" in texts and "工程名称:示例工程" not in texts
    conclusion = next(p for p in doc.paragraphs if p.text.startswith("八、结论"))
    assert conclusion.text == "八、结论"  # 多余的制表符去掉


def test_first_page_and_signature(tmp_path):
    """首页信息表不再浮动（“签字：”跟在表格后面），新的一页开始；签字区三条横线；报告日期靠右。"""
    doc = build(tmp_path).document
    body = doc.element.body
    table = next(t for t in doc.tables if t.rows[0].cells[0].text.strip() == "工程名称")
    assert table._tbl.find(f"{qn('w:tblPr')}/{qn('w:tblpPr')}") is None
    first_p = table.rows[0].cells[0].paragraphs[0]
    assert first_p.paragraph_format.page_break_before
    nxt = table._tbl.getnext()
    assert "".join(t.text or "" for t in nxt.iter(qn("w:t"))).startswith("签字：")
    sign = next(p for p in doc.paragraphs if p.text.startswith("签字："))
    assert [bool(r.font.underline) for r in sign.runs] == [False] + [False, True] * 3
    date_p = next(p for p in doc.paragraphs if p.text.startswith("报告日期："))
    assert date_p.alignment == 2  # 靠右
    overview = next(p for p in doc.paragraphs if p.text.strip() == "一、工程概况")
    assert overview.paragraph_format.page_break_before
    assert body is not None


def test_cover(tmp_path):
    """封面三栏：下划线起止对齐，长名称换行；封面不要页眉横线。"""
    project = make_project(tmp_path, project_name="示例" * 15)
    doc = build(tmp_path, project).document
    fields = [p for p in doc.paragraphs[:20] if p.paragraph_format.tab_stops
              and p.runs and p.runs[-1]._r.find(qn("w:tab")) is not None]
    assert fields[0].text.startswith("工程名称：示例")
    assert len(fields) == 4  # 工程名称 2 行 + 委托单位 + 检测类别
    assert fields[-1].text.replace("\t", "") == "检测类别：桩身完整性检测（低应变法）"
    assert {p.paragraph_format.tab_stops[-1].position.twips for p in fields} == {report.COVER.line_end}
    # 换行的工程名称左对齐（只有右端制表位）；一行放得下的委托单位、检测类别居中（多一个居中制表位）
    assert [len(p.paragraph_format.tab_stops) for p in fields] == [1, 1, 2, 2]
    assert fields[-1].paragraph_format.tab_stops[0].alignment == WD_TAB_ALIGNMENT.CENTER
    for p in doc.sections[0].header.paragraphs:
        bottom = p._p.find(f"{qn('w:pPr')}/{qn('w:pBdr')}/{qn('w:bottom')}")
        assert bottom is not None and bottom.get(qn("w:val")) == "nil"


def test_page_count_field(tmp_path):
    """“共 N 页”：本节页数域（封面单独一节，不计入，与原报告一致）；缓存值为估计页数。"""
    doc = build(tmp_path, make_project(tmp_path, [Row(f"P{i}") for i in range(1, 13)])).document
    header = doc.sections[-1].header.part.element
    instr = [t.text.strip() for t in header.iter(qn("w:instrText"))]
    assert "SECTIONPAGES" in instr and "PAGE" in instr
    assert report.estimated_pages(12) == 9 and report.estimated_pages(6) == 8


def test_logos(tmp_path):
    fake_png(tmp_path / "cover.png", 400, 85)
    fake_png(tmp_path / "header.png", 400, 30, rgb=(255, 0, 0))
    output = build(tmp_path, settings=make_settings(cover_logo="cover.png", header_logo="header.png"))
    doc = output.document
    assert output.notices == []
    header_blobs = [doc.sections[-1].header.part.related_parts[b.get(qn("r:embed"))].blob
                    for b in doc.sections[-1].header.part.element.iter(qn("a:blip"))]
    assert header_blobs == [(tmp_path / "header.png").read_bytes()]
    cover_blip = next(doc.element.body.iter(qn("a:blip")))
    assert doc.part.related_parts[cover_blip.get(qn("r:embed"))].blob == (tmp_path / "cover.png").read_bytes()


def test_supplement_notice_and_text(tmp_path):
    rows = sample_rows()[:5] + [Row("JZ6", category="Ⅳ", integrity="桩身存在严重缺陷")]
    project = make_project(tmp_path, rows)
    output = build(tmp_path, project)
    assert output.notices[-1].startswith("出现Ⅲ类或Ⅳ类桩，还没有填写补充结论")
    project.supplement = "建议对JZ6桩进一步验证。"
    texts = body_texts(build(tmp_path, project).document)
    assert sum(t.endswith(" Ⅳ 类桩1根，占所测桩数的16.67%。建议对JZ6桩进一步验证。") for t in texts) == 1
    assert any(t.endswith("占抽检比例16.67%。建议对JZ6桩进一步验证。") for t in texts)


def test_missing_information_is_reported(tmp_path):
    project = make_project(tmp_path, client_phone="", report_date=None)
    settings = make_settings()
    models.set_instrument(settings, "", "")
    with pytest.raises(ValidationError) as e:
        build(tmp_path, project, settings)
    assert e.value.errors == ["本机设置未填写低应变检测仪器型号", "本机设置未填写低应变检测仪器设备编号"]
    errors, _ = report.report_problems(project, models.load_inputs(project, tmp_path), settings, tmp_path)
    assert errors == e.value.errors


def test_report_date_can_be_left_blank(tmp_path):
    """确定不了报告日期时可以先出报告，日期处留空（用户 2026-12-21）。"""
    project = make_project(tmp_path, report_date=None)
    assert models.pending_dates(project) == ["报告日期"]
    assert "报告日期：" + BLANK_DATE in all_text(build(tmp_path, project).document)
    project.info.report_date = make_project(tmp_path).info.report_date
    assert models.pending_dates(project) == []


def test_mismatched_counts_block_report(tmp_path):
    project = make_project(tmp_path, labels=["JZ1"])
    with pytest.raises(ValidationError, match="数量不一致"):
        build(tmp_path, project)


def test_client_phone_optional(tmp_path):
    """联系电话可以不填，报告中填“/”（用户 2026-12-01 确定）。"""
    doc = build(tmp_path, make_project(tmp_path, client_phone="")).document
    table = next(t for t in doc.tables if t.rows[0].cells[0].text.strip() == "工程名称")
    row = next(r for r in table.rows if r.cells[0].text.strip() == "联系电话")
    assert row.cells[1].text.strip() == "/"


def test_cover_not_counted(tmp_path):
    """封面不计页数：封面单独一节，正文从第 1 页编起（与室内空气相同）。"""
    doc = build(tmp_path).document
    assert len(doc.sections) == 2
    assert doc.sections[-1]._sectPr.find(qn("w:pgNumType")).get(qn("w:start")) == "1"


def test_multi_day_dates_in_report(tmp_path):
    rows = [Row("A1", test_date="2026-10-13"), Row("A2", test_date="2026-10-14"), Row("A3", test_date="2026-10-16")]
    doc = build(tmp_path, make_project(tmp_path, rows)).document
    text = all_text(doc)
    assert "2026.10.13、2026.10.14、2026.10.16" in text
    assert "于2026年10月13日、14日、16日对示例工程的3根工程桩" in text


def test_write_report(tmp_path):
    project = make_project(tmp_path)
    out = report.write_report(project, models.load_inputs(project, tmp_path), make_settings(), tmp_path / "output", tmp_path)
    assert out.path.name == "XX-DJJC-2026-001.docx"
    reopened = docx.Document(str(out.path))
    assert len(list(reopened.element.body.iter(qn("a:blip")))) >= 6


def test_equipment_table_and_spaced_numerals(tmp_path):
    """六、检测设备表“主机”改为“基桩低应变检测仪”；两处结论中罗马数字前后各一个空格（用户 2026-12-01 要求）。"""
    doc = build(tmp_path).document
    table = next(t for t in doc.tables if t.rows[0].cells[0].text.strip() == "检测设备")
    assert [c.text.strip() for c in table.rows[1].cells] == ["基桩低应变检测仪", "RSM-PRT(T)", "SB-001", "/"]
    assert "主机" not in all_text(doc)
    grid = [int(g.get(qn("w:w"))) for g in table._tbl.find(qn("w:tblGrid"))]
    assert grid == [2400, 2235, 2370, 2505]  # 第一列放得下 8 个字，总宽不变
    assert all(int(tc.find(f"{qn('w:tcPr')}/{qn('w:tcW')}").get(qn("w:w"))) == 2400
               for tc in (row.cells[0]._tc for row in table.rows))
    texts = body_texts(doc)
    assert any("其中 Ⅰ 类桩5根，占抽检比例83.33%， Ⅱ 类桩1根，占抽检比例16.67%。" in t for t in texts)
    assert "本次低应变试验共检测6根工程桩，其中 Ⅰ 类桩5根，占所测桩数的83.33%， Ⅱ 类桩1根，占所测桩数的16.67%。" in texts
