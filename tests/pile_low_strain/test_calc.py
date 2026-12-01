"""统计与报告文字：百分比修约（GB/T 8170，两位小数）、设计参数、检测日期写法、段落、补充结论。"""

from datetime import date
from decimal import Decimal as D

import pytest

from reportgen.report_types.pile_low_strain import calc
from reportgen.report_types.pile_low_strain.readers import read_summary

from .factory import Row, sample_rows, summary_bytes


def piles(rows):
    return read_summary(summary_bytes(rows)).piles


def test_sample_statistics():
    """样例：6 根，Ⅰ类 5 根 83.33%，Ⅱ类 1 根 16.67%；施工 30 根，抽检比例 20%（整数不写小数）。"""
    stats = calc.statistics(piles(sample_rows()), 30)
    assert stats.tested == 6 and stats.total == 30
    assert [(c.category.value, c.count, calc.percent_text(c.percent)) for c in stats.categories] == [
        ("Ⅰ", 5, "83.33%"), ("Ⅱ", 1, "16.67%"),
    ]
    assert calc.percent_text(stats.ratio) == "20%"
    assert not stats.has_severe


@pytest.mark.parametrize("count, base, text", [
    (1, 1, "100%"),  # 修约后是整数的不写小数（用户 2026-12-01 确定）
    (1, 2, "50%"),
    (2, 3, "66.67%"),
    (1, 10, "10%"),
    (1, 20, "5%"),
    (199999, 200000, "100%"),  # 99.9995 修约为 100.00，写“100%”
    (1, 8, "12.50%"),  # 不是整数的保留两位小数，末尾 0 不去掉
    (1, 32, "3.12%"),  # 3.125 → 五成双，修约为 3.12（GB/T 8170），不是四舍五入的 3.13
    (3, 32, "9.38%"),  # 9.375 → 9.38
    (1, 7, "14.29%"),
])
def test_percent_rounding_gbt8170(count, base, text):
    assert calc.percent_text(calc.percent(count, base)) == text


def test_only_present_categories_in_order():
    rows = [Row("A1", category="Ⅲ", integrity="桩身有明显缺陷"), Row("A2"), Row("A3", category="Ⅳ", integrity="桩身存在严重缺陷")]
    stats = calc.statistics(piles(rows), 3)
    assert [c.category.value for c in stats.categories] == ["Ⅰ", "Ⅲ", "Ⅳ"]
    assert stats.has_severe


def test_design_values_distinct_in_order():
    rows = [Row("A1", diameter="1000", length="40.5"), Row("A2", length="37.0"), Row("A3", diameter="1000", length="40.50"),
            Row("A4", strength="C35")]
    design = calc.design_values(piles(rows))
    # 40.5 与 40.50 数值相同，算一个，保留第一次出现的写法
    assert design == {"diameter": "1000mm、800mm", "length": "40.5m、37.0m", "strength": "C30、C35"}
    assert calc.design_values(piles(sample_rows())) == {"diameter": "800mm", "length": "37.0m", "strength": "C30"}


@pytest.mark.parametrize("dates, header, sentence", [
    ([date(2026, 10, 13)], "2026.10.13", "2026年10月13日"),
    ([date(2026, 10, 15), date(2026, 10, 13), date(2026, 10, 14)], "2026.10.13～2026.10.15", "2026年10月13日至15日"),
    ([date(2026, 10, 30), date(2026, 10, 31), date(2026, 11, 1), date(2026, 11, 2)],
     "2026.10.30～2026.11.02", "2026年10月30日至11月2日"),
    ([date(2026, 12, 31), date(2027, 1, 1)], "2026.12.31～2027.01.01", "2026年12月31日至2027年1月1日"),
    ([date(2026, 10, 13), date(2026, 10, 15), date(2026, 10, 18)],
     "2026.10.13、2026.10.15、2026.10.18", "2026年10月13日、15日、18日"),
    ([date(2026, 10, 30), date(2026, 11, 2)], "2026.10.30、2026.11.02", "2026年10月30日、11月2日"),
    ([date(2026, 12, 30), date(2027, 1, 2)], "2026.12.30、2027.01.02", "2026年12月30日、2027年1月2日"),
    ([date(2026, 10, 13), date(2026, 10, 13)], "2026.10.13", "2026年10月13日"),  # 去重
])
def test_date_texts(dates, header, sentence):
    """检测日期跨多天（用户 2026-12-01 确定）：连续写起止，不连续每天都列出。"""
    assert calc.date_header_text(dates) == header
    assert calc.date_sentence_text(dates) == sentence


PARTIES = {"owner": "示例建设单位", "designer": "示例设计单位一、示例设计单位二", "supervisor": "/", "contractor": "示例施工单位"}


def make_paragraphs(rows=None, **kwargs):
    args = dict(
        piles=piles(rows or sample_rows()), total=30, project_name="示例工程", project_address="示例市示例路1号",
        client="示例委托单位", company="示例检测公司", participants=PARTIES, pile_types=["旋挖钻孔灌注桩"],
        strength_percent=D("100"), dates=[date(2026, 10, 13)],
    )
    return calc.paragraphs(**(args | kwargs))


def test_paragraphs_sample():
    p = make_paragraphs()
    assert p.overview_parties == (
        "该工程位于示例市示例路1号，由示例建设单位建设；示例设计单位一、示例设计单位二设计；/监理；示例施工单位施工。"
    )
    assert p.overview_piles == (
        "本工程受检桩基桩型为旋挖钻孔灌注桩，设计桩径为800mm，设计桩长为37.0m，桩身混凝土设计强度等级为C30。"
        "检测时受检桩混凝土强度已达到设计强度的100%，满足低应变法检测的强度要求。"
    )
    assert p.overview_commission == (
        "受示例委托单位委托，示例检测公司检测鉴定中心于2026年10月13日对示例工程的6根工程桩进行桩身完整性检测（低应变法）。"
    )
    assert p.conclusion_summary == (
        "依据《建筑基桩检测技术规范》（JGJ 106-2014）对示例工程6根工程桩进行了桩身完整性检测（低应变法），"
        "该项目工程桩共施工30根，抽检比例为20%。其中 Ⅰ 类桩5根，占抽检比例83.33%， Ⅱ 类桩1根，占抽检比例16.67%。"
    )
    assert p.conclusion_final == (
        "本次低应变试验共检测6根工程桩，其中 Ⅰ 类桩5根，占所测桩数的83.33%， Ⅱ 类桩1根，占所测桩数的16.67%。"
    )


def test_single_category_and_two_pile_types():
    rows = [Row(f"A{i}") for i in range(1, 7)]
    p = make_paragraphs(rows, total=6, pile_types=["旋挖钻孔灌注桩", "人工挖孔灌注桩"],
                        dates=[date(2026, 10, 13), date(2026, 10, 14)])
    assert p.conclusion_final == "本次低应变试验共检测6根工程桩，其中 Ⅰ 类桩6根，占所测桩数的100%。"
    assert "抽检比例为100%" in p.conclusion_summary
    assert "桩型为旋挖钻孔灌注桩、人工挖孔灌注桩，" in p.overview_piles
    assert "于2026年10月13日至14日对示例工程" in p.overview_commission


def test_supplement_only_with_class_iii_or_iv():
    """Ⅲ、Ⅳ类桩的补充结论接在两处结论后面；没有Ⅲ、Ⅳ类桩时不输出（不留下过时的文字）。"""
    extra = "建议对A2桩采用钻芯法验证。"
    severe = [Row("A1"), Row("A2", category="Ⅳ", integrity="桩身存在严重缺陷")]
    p = make_paragraphs(severe, supplement=extra)
    assert p.conclusion_summary.endswith(" Ⅳ 类桩1根，占抽检比例50%。" + extra)
    assert p.conclusion_final.endswith(" Ⅳ 类桩1根，占所测桩数的50%。" + extra)
    p = make_paragraphs(supplement=extra)  # 样例只有Ⅰ、Ⅱ类
    assert extra not in p.conclusion_summary and extra not in p.conclusion_final


def test_summary_roman_numerals_spaced():
    """首页检测结论、八、结论：罗马数字前后各一个空格（字体中会挤在一起，用户 2026-12-01 要求）。"""
    rows = [Row("A1"), Row("A2", category="Ⅱ", integrity="桩身有轻微缺陷"),
            Row("A3", category="Ⅲ", integrity="桩身有明显缺陷"), Row("A4", category="Ⅳ", integrity="桩身存在严重缺陷")]
    p = make_paragraphs(rows, total=4)
    assert p.conclusion_summary.endswith(
        "其中 Ⅰ 类桩1根，占抽检比例25%， Ⅱ 类桩1根，占抽检比例25%， Ⅲ 类桩1根，占抽检比例25%， Ⅳ 类桩1根，占抽检比例25%。"
    )
    assert p.conclusion_final.endswith(
        "其中 Ⅰ 类桩1根，占所测桩数的25%， Ⅱ 类桩1根，占所测桩数的25%， Ⅲ 类桩1根，占所测桩数的25%， Ⅳ 类桩1根，占所测桩数的25%。"
    )


def test_strength_percent_as_entered():
    assert "达到设计强度的85.5%，" in make_paragraphs(strength_percent=D("85.5")).overview_piles
