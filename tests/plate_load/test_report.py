"""平板载荷检验检测报告（Word）：占位符、§6 的修正、仪器表、七节、表1、附件、页眉页数、封面单独一节。"""

import docx
import pytest
from docx.oxml.ns import qn

from reportgen.common import docx_report as wr
from reportgen.report_types.plate_load import models, report

from .factory import sample_project, sample_settings


def body_texts(doc) -> list[str]:
    return [wr.text(p) for p in doc.element.body.iter(qn("w:p"))]


@pytest.fixture
def built(tmp_path):
    project = sample_project(tmp_path)
    inputs = models.load_inputs(project, tmp_path)
    out = report.write_report(project, inputs, sample_settings(), tmp_path / "out", tmp_path)
    return project, out, docx.Document(str(out.path))


def test_sample_report(built):
    _, out, doc = built
    assert out.path.name == "PL-2026-001.docx" and out.warnings == []
    texts = body_texts(doc)
    joined = "\n".join(texts)
    assert "{{" not in joined
    # §6 的修正
    assert "通过浅层平板载荷试验，测试其地基承载力值，为工程验收提供依据。" in texts
    assert "桩端" not in joined and "平板地基载荷" not in joined and "JGJ340" not in joined
    assert "“检测机构资质专用章”" in joined and "资料专用章" not in joined
    assert "设计地基承载力特征值≥180kPa，进行了浅层平板载荷试验" in joined
    assert "我公司于2025年4月1日至2日对该项目的5个试验点" in joined
    # 七节：按测试日期排序，第10级
    process = [t for t in texts if "试验点：设计地基极限荷载" in t]
    assert [t.split("试验点")[0] for t in process] == ["2-F轴", "12-E轴", "12-F轴", "A-B-1轴", "11-12-A轴"]
    assert all("当加压至第10级360kPa荷载时" in t for t in process) and process[-1].endswith("。")
    # 附件：标题改为规范用语，工程名称用项目信息，压板面积写法统一
    assert texts.count("浅层平板载荷试验汇总表") == 5 and "压板静载试验汇总表" not in joined
    assert "压板面积：0.5㎡" in texts and "压板面积：0.5 ㎡" not in texts
    assert len(list(doc.element.body.iter(qn("a:blip")))) == 2 + 5 * 3  # 封面 Logo、示意图、每点 3 张曲线


def _rows(tbl):
    return [[wr.text(tc).strip() for tc in wr.cells(tr)] for tr in tbl.findall(qn("w:tr"))]


def test_tables(built):
    _, _, doc = built
    body = doc.element.body
    first = _rows(wr.table_starting_with(body, "*工程名称"))
    assert ["检测人员", "检测员甲、检测员乙", "检测日期", "2025.04.01～2025.04.02"] in first
    assert ["仪器设备", "百分表（0～50mm）：BF-01、BF-02、BF-03、BF-04千斤顶（320t）及压力表（0～100MPa）：QJD-01"] in first
    instruments = _rows(report._instrument_table(body))
    assert instruments[1:] == [["1", "千斤顶及压力表", "千斤顶320t、压力表0～100MPa", "QJD-01", "/"],
                               ["2", "大量程百分表", "0～50mm", "BF-01、BF-02、BF-03、BF-04", "/"]]
    result = _rows(report._result_table(body))
    assert result[0][0] == "试验点号"
    assert result[1] == ["2-F轴", "0.5", "180", "14.47", "≥360", "14.47", "≥180"]
    assert len(result) == 6


def test_signature_has_no_indent(built):
    """签字行没有首行缩进：原段落缩进 3 字时“签字：”越过第一个制表位，三条横线错位（用户 2026-12-08 WPS 实测）。"""
    _, _, doc = built
    sign = wr.find_paragraph(doc.element.body, lambda t: t.startswith("签字："), "签字行")
    assert sign.find(qn("w:pPr") + "/" + qn("w:ind")) is None
    assert [t.get(qn("w:pos")) for t in sign.iter(qn("w:tab")) if t.get(qn("w:pos"))][0] == "1238"
    # 签字行上面空一行（用户 2026-12-08），结论一行的最小高度相应减小，首页不超页
    assert sign.find(qn("w:pPr") + "/" + qn("w:spacing")).get(qn("w:before")) == "480"


def test_cover_fields_have_no_char_indent(tmp_path):
    """封面三栏不留按字符计的缩进：模板里的 firstLineChars="500" 在 Word、WPS 中优先于 firstLine="0"，
    整栏右移 5 个字，长工程名称第一行放不下，下划线被挤到下一行（用户 2026-12-17 WPS 实测）。"""
    project = sample_project(tmp_path)
    project.info.project_name = "示例" * 9 + "项-示例卫生间毛石换填基础"  # 第一行 19 个汉字加“-”
    inputs = models.load_inputs(project, tmp_path)
    out = report.write_report(project, inputs, sample_settings(), tmp_path / "out", tmp_path)
    body = docx.Document(str(out.path)).element.body
    name_p = wr.find_paragraph(body, lambda t: t.startswith("工程名称："), "封面工程名称")
    fields = [name_p, name_p.getnext()]
    fields += [wr.find_paragraph(body, lambda t, s=s: t.startswith(s), s) for s in ("委托单位：", "检测类别：")]
    assert wr.text(fields[1]).rstrip("\t") == "示例卫生间毛石换填基础"
    for p in fields:
        ind = p.find(qn("w:pPr") + "/" + qn("w:ind"))
        assert not [k for k in ind.attrib if k.endswith("Chars")]
        assert ind.get(qn("w:firstLine")) == "0"


def test_page_count_and_sections(built):
    _, _, doc = built
    assert len(doc.sections) == 2  # 封面一节 + 正文一节
    sect = doc.sections[-1]._sectPr
    assert sect.find(qn("w:pgNumType")).get(qn("w:start")) == "1"
    header = doc.sections[-1].header.part.element
    assert " SECTIONPAGES " in [t.text for t in header.iter(qn("w:instrText"))]
    assert "报告编号：PL-2026-001" in wr.all_text(header)


def test_failed_point_in_report(tmp_path):
    """破坏点：极限值取前一级 324kPa，特征值取一半 162kPa，结论单独一句。"""
    project = sample_project(tmp_path)
    project.points["12-E轴"] = models.PointSetting(failed=True)
    inputs = models.load_inputs(project, tmp_path)
    out = report.build_report(project, inputs, sample_settings(), tmp_path)
    texts = body_texts(out.document)
    assert any("12-E轴试验点的地基承载力极限值为324kPa，地基承载力特征值为162kPa，不满足设计要求" in t for t in texts)
    result = _rows(report._result_table(out.document.element.body))
    assert ["12-E轴", "0.5", "180", "17.05", "324", "12.39", "162"] in result


def test_missing_info_is_error(tmp_path):
    project = sample_project(tmp_path)
    project.info.report_date = None  # 报告日期可以空着，不算错误
    project.dial_gauges = []
    inputs = models.load_inputs(project, tmp_path)
    with pytest.raises(models.ValidationError) as e:
        report.build_report(project, inputs, sample_settings(), tmp_path)
    assert "项目信息未勾选百分表" in e.value.errors
    assert not [m for m in e.value.errors if "日期" in m]


def test_report_date_can_be_left_blank(tmp_path):
    """确定不了报告日期时可以先出报告，日期处留空（用户 2026-12-21）。"""
    project = sample_project(tmp_path)
    project.info.report_date = None
    assert models.pending_dates(project) == ["报告日期"]
    out = report.build_report(project, models.load_inputs(project, tmp_path), sample_settings(), tmp_path)
    assert "报告日期：" + wr.BLANK_DATE in "".join(body_texts(out.document))


def test_template_has_no_real_data():
    """模板是脱敏副本：没有文档作者、自定义属性、docVars。"""
    import zipfile
    z = zipfile.ZipFile(report.TEMPLATE)
    names = z.namelist()
    assert "docProps/custom.xml" not in names and not any(n.startswith("customXml/") for n in names)
    assert b"docVars" not in z.read("word/settings.xml")
    assert b"<dc:creator></dc:creator>" in z.read("docProps/core.xml") or b"<dc:creator/>" in z.read("docProps/core.xml")


def test_instruments_in_songti(built):
    """首页“仪器设备”各行中西文一律宋体（用户 2026-12-17：模板中数字为 Times New Roman）。"""
    _, _, doc = built
    table = wr.table_starting_with(doc.element.body, report.FIRST_PAGE_TABLE)
    first = wr.find_paragraph(table, lambda t: t.startswith("百分表"), "仪器设备第 1 行")
    lines = [first, first.getnext()]
    assert wr.text(lines[1]).startswith("千斤顶")
    for p in lines:
        for r in p.iter(qn("w:r")):
            fonts = r.find(qn("w:rPr") + "/" + qn("w:rFonts"))
            assert {k.split("}")[1]: v for k, v in fonts.attrib.items()} == \
                {"ascii": "宋体", "hAnsi": "宋体", "eastAsia": "宋体", "cs": "宋体"}


def test_end_note_after_result_table(built):
    """表1 后面接“（此页以下无正文）”（用户 2026-12-17），表的最后一行与它不分页。"""
    _, _, doc = built
    tbl = report._result_table(doc.element.body)
    note = tbl.getnext()
    assert wr.text(note) == "（此页以下无正文）"
    assert note.find(qn("w:pPr") + "/" + qn("w:ind")) is None
    assert wr.text(note.getnext()) == ""  # 原来的分页段落仍在后面，附件一另起一页
    last = tbl.findall(qn("w:tr"))[-1]
    assert all(p.find(qn("w:pPr") + "/" + qn("w:keepNext")) is not None for p in last.iter(qn("w:p")))
