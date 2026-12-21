"""静载检验检测报告（Word）：占位符、§6 的修正、九节与结果表、附件复制汇总表和原始 EMF、封面单独一节。"""

from decimal import Decimal as D

import docx
import pytest
from docx.oxml.ns import qn

from reportgen.common import docx_report as wr
from reportgen.report_types.pile_static_load import models, report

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
    project, out, doc = built
    assert out.path.name == "SL-2026-001.docx"
    assert out.warnings == []
    texts = body_texts(doc)
    joined = "\n".join(texts)
    assert "{{" not in joined
    # 九、检测结果：按桩号排序，桩号取文件（原报告“225#”“115#试桩”不再出现）
    results = [t for t in texts if t[:2] in ("1、", "2、", "3、", "4、") and "工程桩设计" in t]
    assert [r.split("工程桩")[0] for r in results] == ["1、76#", "2、115#", "3、255#", "4、324#"]
    assert results[-1].endswith("停止加载。")
    assert "225#" not in joined and "试桩设计" not in joined
    # §6 的写法修正
    assert "（JGJ 106-2014）" in joined and "（GB 50007-2011）" in joined and "JGJ106" not in joined
    assert "极限承载力统计值" in joined and "标准值" not in joined and "s-lgQ和s-lgt" in joined
    assert "5．不满足上述第1～4款情况时，桩的竖向抗压极限承载力宜取最大加载值。" in texts
    assert "单位工程同一条件下的单桩竖向抗压承载力特征值Ra应按单桩竖向抗压极限承载力统计值的一半取值。" in texts
    assert "终止加载条件：当出现下列情况之一时，可终止加载：" in texts
    assert not any(t.startswith("当出现下列情况之一时") for t in texts)
    assert "抽检桩位置由监理、设计单位提供" in joined
    assert "6.委托方应对其提供的工程技术资料" in joined  # 声明第 6 条同低应变
    # 结论
    assert "76#、115#、255#、324#工程桩单桩竖向抗压极限承载力均≥5000kN，单桩竖向抗压承载力特征值Ra均≥2500kN，满足设计要求。" in texts


def test_first_page_table(built):
    _, _, doc = built
    table = wr.table_starting_with(doc.element.body, "委托单位")
    texts = [wr.text(p) for p in table.iter(qn("w:p"))]
    i = texts.index("百分表（0～50mm）：BF-01、BF-02、BF-03、BF-04")
    assert texts[i + 1] == "千斤顶（320t）及压力表（0～100MPa）：QJD-01"  # 一套一个编号（用户 2026-12-07）
    assert not any("静载荷测试仪" in t for t in texts)  # 用户 2026-12-07：报告中没有这个设备
    i = texts.index("《建筑基桩检测技术规范》JGJ 106-2014")
    assert texts[i + 1] == "《建筑地基基础设计规范》GB 50007-2011"
    assert "2023.09.01、2023.09.08、2023.09.11、2023.09.12" in texts
    assert "4根" in texts


def test_result_table(built):
    _, _, doc = built
    tbl = wr.table_starting_with(doc.element.body, "桩号")
    rows = [[wr.text(tc) for tc in tr.findall(qn("w:tc"))] for tr in tbl.findall(qn("w:tr"))]
    assert tuple(rows[0]) == report.RESULT_COLUMNS
    assert rows[1] == ["76#", "15", "800", "≥5000", "5000", "24.55", "≥5000", "24.55", "旋挖钻孔灌注桩", "未破坏"]
    assert [r[0] for r in rows[1:]] == ["76#", "115#", "255#", "324#"]
    assert tbl.find(qn("w:tr")).find(f"{qn('w:trPr')}/{qn('w:tblHeader')}") is not None


def test_appendix(built):
    """附件：每根桩复制汇总表和曲线表（12 张 EMF，相同图片只存一份），不放详测表；标题、工程名称、单位修正。"""
    _, _, doc = built
    body = doc.element.body
    texts = body_texts(doc)
    assert texts.count(report.APPENDIX_TITLE) == 4  # 每根桩一张汇总表
    assert "单桩竖向静载试验汇总表" not in texts and "单桩竖向静载试验详测表" not in "\n".join(texts)
    assert "桩长：15m桩径：800mm" in texts
    assert "试验桩号：255#测试日期：2023-09-08" in texts
    emfs = [rel for rel in doc.part.rels.values() if rel.reltype.endswith("/image") and rel.target_part.content_type == "image/x-emf"]
    assert len(emfs) == 12
    curve_tables = [t for t in body.iter(qn("w:tbl")) if wr.text(t).startswith("工程名称：示例工程")]
    assert len(curve_tables) == 4
    assert "桩长：15m" in wr.text(curve_tables[0]) and "桩径：800mm" in wr.text(curve_tables[0])
    assert not list(body.iter(qn("w:tblStyle"))) or all(
        s.get(qn("w:val")) != "3" for s in body.iter(qn("w:tblStyle")))
    ids = [x.get("id") for x in body.iter(qn("wp:docPr"))]
    assert len(ids) == len(set(ids))


def test_cover_section_and_page_count(built):
    """封面单独一节、正文从第 1 页编起；“共 N 页”用 SECTIONPAGES。"""
    _, _, doc = built
    assert len(doc.sections) == 2
    header = doc.sections[-1].header.part.element
    assert "SECTIONPAGES" in wr.all_text(header)
    assert doc.core_properties.title == "SL-2026-001 检验检测报告"


def test_failed_pile_and_ra_groups(tmp_path):
    project = sample_project(tmp_path)
    project.piles["324#"] = models.PileSetting(ra=D("3000"))
    project.piles["115#"] = models.PileSetting(failed=True)
    inputs = models.load_inputs(project, tmp_path)
    out = report.build_report(project, inputs, sample_settings(), tmp_path)
    texts = body_texts(out.document)
    tbl = wr.table_starting_with(out.document.element.body, "桩号")
    row = [wr.text(tc) for tc in tbl.findall(qn("w:tr"))[2].findall(qn("w:tc"))]
    assert row == ["115#", "15", "800", "≥5000", "5000", "27.27", "4500", "18.98", "旋挖钻孔灌注桩", "破坏"]
    assert any(t.endswith("115#工程桩单桩竖向抗压极限承载力为4500kN，不满足设计要求。") for t in texts)
    assert any("Ra≥3000kN的1根工程桩（旋挖钻孔灌注桩，桩号324#）经检测：" in t for t in texts)
    # 324# 的 Ra 3000 → 2Ra 6000 > 最大试验荷载 5000：提示可能破坏和加载量不一致
    assert any(w.startswith("324#：可能破坏") for w in out.warnings)


def test_missing_info_is_reported(tmp_path):
    project = sample_project(tmp_path)
    project.info.project_name = ""
    inputs = models.load_inputs(project, tmp_path)
    errors, notices = report.report_problems(project, inputs, sample_settings(), tmp_path)
    assert errors == ["项目信息未填写工程名称"]
    assert len(notices) == 2  # Logo 未配置
    with pytest.raises(models.ValidationError) as e:
        report.build_report(project, inputs, sample_settings(), tmp_path)
    assert e.value.errors == errors


def test_report_date_can_be_left_blank(tmp_path):
    """确定不了报告日期时可以先出报告，日期处留空（用户 2026-12-21）。"""
    project = sample_project(tmp_path)
    project.info.report_date = None
    assert models.pending_dates(project) == ["报告日期"]
    inputs = models.load_inputs(project, tmp_path)
    assert report.report_problems(project, inputs, sample_settings(), tmp_path)[0] == []
    out = report.build_report(project, inputs, sample_settings(), tmp_path)
    assert "报告日期：" + wr.BLANK_DATE in "".join(body_texts(out.document))


def test_preview(tmp_path):
    project = sample_project(tmp_path)
    p = report.preview(project, models.load_inputs(project, tmp_path), sample_settings())
    assert p.test_date == "2023.09.01、2023.09.08、2023.09.11、2023.09.12"
    assert [r.pile_no for r in p.results] == ["76#", "115#", "255#", "324#"]
    project.ra = None
    assert report.preview(project, models.load_inputs(project, tmp_path), sample_settings()) is None


def test_logo_replaced(tmp_path):
    from PIL import Image
    Image.new("RGB", (400, 100), "red").save(tmp_path / "logo.png")
    settings = sample_settings()
    settings.cover_logo = settings.header_logo = "logo.png"
    project = sample_project(tmp_path)
    out = report.build_report(project, models.load_inputs(project, tmp_path), settings, tmp_path)
    assert out.notices == []


def _first_page_rows(doc):
    return wr.table_starting_with(doc.element.body, "委托单位").findall(qn("w:tr"))


def _conclusion_height(doc) -> int:
    rows = _first_page_rows(doc)
    k = next(i for i, tr in enumerate(rows) if wr.text(tr).strip() == "检测结论")
    return int(rows[k + 1].find(qn("w:trPr") + "/" + qn("w:trHeight")).get(qn("w:val")))


def test_first_page_shrinks_when_rows_grow(built, tmp_path):
    """首页表格（用户 2026-12-07，WPS 实测）：检测日期多、仪器多时上面各行变高，“检测结论”一行相应变矮，
    报告日期不会被挤到下一页；检测日期左对齐，折行时“、”不被拉开。"""
    _, _, doc = built  # 4 个检测日期（2 行）、仪器 2 行：比模板多 2 行
    assert _conclusion_height(doc) == 4442 - 2 * report._FIRST_PAGE_LINE - report._FIRST_PAGE_SLACK
    rows = _first_page_rows(doc)
    date_row = next(tr for tr in rows if wr.text(wr.cells(tr)[0]).replace(" ", "") == "检测日期")
    jc = [p.find(f"{qn('w:pPr')}/{qn('w:jc')}") for p in wr.cells(date_row)[1].iter(qn("w:p"))]
    assert jc and all(j is not None and j.get(qn("w:val")) in ("left", "start") for j in jc)

    # 只有一个检测日期的项目：少 1 行，“检测结论”就高 1 行
    project = sample_project(tmp_path / "one", files=("pile_76.docx",))
    project.dial_gauges = project.dial_gauges[:1]
    inputs = models.load_inputs(project, tmp_path / "one")
    one = report.build_report(project, inputs, sample_settings(), tmp_path / "one").document
    assert _conclusion_height(one) == _conclusion_height(doc) + report._FIRST_PAGE_LINE


def test_first_page_never_cuts_conclusion_text():
    """“检测结论”一行再变矮，也不小于结论文字本身需要的高度。"""
    import docx as docx_
    doc = docx_.Document(str(report.TEMPLATE))
    body = doc.element.body
    base = report._first_page_row_lines(body)
    report._fit_first_page(body, [0] * len(base))  # 假装上面每行都多出很多行
    rows = _first_page_rows(doc)
    k = next(i for i, tr in enumerate(rows) if wr.text(tr).strip() == "检测结论")
    needed = report._cell_lines(wr.cells(rows[k + 1])[0]) * report._FIRST_PAGE_LINE + 300
    assert _conclusion_height(doc) == needed


def test_test_dates_wrap_after_comma(built):
    """检测日期不连续、一行放不下时自己分行：行末是“、”，下一行从日期开始（用户 2026-12-07）。"""
    _, _, doc = built
    rows = _first_page_rows(doc)
    date_row = next(tr for tr in rows if wr.text(wr.cells(tr)[0]).replace(" ", "") == "检测日期")
    p = next(wr.cells(date_row)[1].iter(qn("w:p")))
    segments, current = [], ""
    for el in p.iter(qn("w:t"), qn("w:br")):
        if el.tag == qn("w:br"):
            segments.append(current)
            current = ""
        else:
            current += el.text or ""
    segments.append(current)
    assert "".join(segments) == "2023.09.01、2023.09.08、2023.09.11、2023.09.12"
    assert len(segments) == 2
    assert segments[0].endswith("、") and not segments[1].startswith("、")
