"""荷载单位为 kN 的仪器文件（用户 2026-12-16 上传的样例 3-13#，压板 1.000㎡，脱敏）。

kN 的文件，报告中“每级加载值”“最大加载荷载”“极限值”直接写 kN（用户 2026-12-16）；
与 fak（kPa）比较时换算成 kPa = kN ÷ 压板面积。
"""

import io
from dataclasses import replace
from datetime import date
from decimal import Decimal as D

import docx
import pytest

from reportgen.report_types.plate_load import calc, models, report
from reportgen.report_types.plate_load.readers import read_point

from .factory import FIXTURES, sample_project, sample_settings

KN_FILE = "point_kN_3-13.docx"
PARTIES = {"owner": "建设甲", "designer": "设计乙", "supervisor": "监理丙", "contractor": "施工丁"}


def kn_test(area: str | None = None):
    content = (FIXTURES / KN_FILE).read_bytes()
    if area is not None:  # 改压板面积（换算用）
        doc = docx.Document(io.BytesIO(content))
        for p in doc.paragraphs:
            for r in p.runs:
                r.text = r.text.replace("1.000", area)
        buf = io.BytesIO()
        doc.save(buf)
        content = buf.getvalue()
    return read_point(content, KN_FILE)


def test_reader_reads_unit():
    t = kn_test()
    assert t.load_unit == "kN" and t.area == D("1.000") and t.point_no == "3-13#"
    assert (t.step_load, t.max_load, str(t.max_settlement)) == (D(20), D(200), "14.36")
    assert t.warnings == []  # 累计值、回弹（10.72%）、分级都对得上；提示中用 kN
    assert read_point((FIXTURES / "point_2-F.docx").read_bytes()).load_unit == "kPa"


def test_kn_texts_area_one():
    r = calc.point_result(calc.PointInput(kn_test(), D(100)))
    assert r.unit == "kN" and r.satisfied and calc.point_warnings(r) == []
    assert calc.plain(r.max_force_kn) == "200"  # kN 的文件：最大加载值就是最大荷载
    assert (r.ultimate_text, r.characteristic_text, calc.plain(r.level)) == ("≥200", "≥100", "10")
    p = calc.paragraphs(results=[r], project_name="示例工程", project_address="示例地址", client="委托甲",
                        participants=PARTIES, dates=[date(2026, 9, 17)])
    assert p.process_intro.endswith("每点、每级加载值为20kN，最大加载荷载为200kN。")
    assert p.conclusion_result == ("经试验分析后得出1个试验点的地基承载力极限值≥200kN，地基承载力特征值≥100kPa，"
                                   "满足设计要求，见表1。")
    assert p.process[0].startswith("3-13#试验点：设计地基极限荷载为200kN；当加压至第10级200kN荷载时，累计沉降量为14.36mm，")


def test_kn_compared_in_kpa():
    """压板 0.5㎡：200kN ÷ 0.5 = 400kPa = 2 × 200kPa，没有提示；fak 填 100 时提示，并写明换算值。"""
    t = kn_test("0.500")
    assert calc.point_warnings(calc.point_result(calc.PointInput(t, D(200)))) == []
    assert calc.possible_failure(t, D(200)) == []
    w = calc.point_warnings(calc.point_result(calc.PointInput(t, D(100))))
    assert any("最大荷载 200kN（÷0.500㎡ = 400kPa），与录入的 fak 100kPa 的 2 倍 200kPa 不一致" in s for s in w)
    assert any("小于 2fak = 600kPa" in s for s in calc.possible_failure(t, D(300)))
    r = calc.point_result(calc.PointInput(t, D(200)))
    assert calc.plain(r.design_load) == "200"  # 设计极限荷载换成 kN：2 × 200kPa × 0.5㎡


def test_kn_failed_point():
    """破坏：极限值取前一级 180kN（写 kN），特征值 = 180 ÷ 0.5 ÷ 2 = 180kPa。"""
    r = calc.point_result(calc.PointInput(kn_test("0.500"), D(200), failed=True))
    assert (r.ultimate_text, r.characteristic_text, r.satisfied) == ("180", "180", False)
    p = calc.paragraphs(results=[r], project_name="示例工程", project_address="示例地址", client="委托甲",
                        participants=PARTIES, dates=[date(2026, 9, 17)])
    assert "3-13#试验点的地基承载力极限值为180kN，地基承载力特征值为180kPa，不满足设计要求" in p.conclusion_result


def test_report_with_kn_file(tmp_path):
    project = sample_project(tmp_path, files=(KN_FILE,), fak="100")
    inputs = models.load_inputs(project, tmp_path)
    out = report.build_report(project, inputs, sample_settings(), tmp_path)
    texts = [p.text for p in out.document.paragraphs]
    assert any("每点、每级加载值为20kN，最大加载荷载为200kN" in t for t in texts)
    result = [[c.text.strip() for c in row.cells] for row in report_table(out.document)]
    assert "(kN)" in result[0][4] and result[1] == ["3-13#", "1.000", "200", "14.36", "≥200", "14.36", "≥100"]


def report_table(document):
    return next(t for t in document.tables if "压板" in t.rows[0].cells[1].text).rows


def test_mixed_units_rejected(tmp_path):
    project = sample_project(tmp_path, files=("point_2-F.docx", KN_FILE))
    inputs = models.load_inputs(project, tmp_path)
    assert any("荷载单位不一致：2-F轴（kPa）、3-13#（kN）" in e for e in models.validate(project, inputs))
    with pytest.raises(models.ValidationError):
        report.build_report(project, inputs, sample_settings(), tmp_path)


def test_kpa_unchanged():
    """原来的 kPa 文件写法不变。"""
    t = read_point((FIXTURES / "point_2-F.docx").read_bytes())
    r = calc.point_result(calc.PointInput(t, D(180)))
    assert (r.unit, calc.plain(r.design_load), calc.plain(r.max_force_kn)) == ("kPa", "360", "180")
    assert replace(r, failed=True, ultimate=D(324)).characteristic_text == "162"
