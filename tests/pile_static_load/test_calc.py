"""静载判定与报告文字：未破坏/破坏的极限承载力、可能破坏的提示、Ra 核对、按 Ra 分组的结论、标点。"""

from dataclasses import replace
from datetime import date
from decimal import Decimal as D

from reportgen.report_types.pile_static_load import calc
from reportgen.report_types.pile_static_load.readers import LoadRow, read_pile

from .factory import FIXTURES

PARTIES = {"owner": "甲建设", "designer": "乙设计院", "supervisor": "丙监理", "contractor": "丁施工"}


def sample(name="pile_76.docx"):
    return read_pile((FIXTURES / name).read_bytes(), name)


def samples():
    return [sample(n) for n in ("pile_76.docx", "pile_115.docx", "pile_255.docx", "pile_324.docx")]


def result(t, ra="2500", failed=False, ultimate=None, settlement=None, pile_type="旋挖钻孔灌注桩"):
    return calc.pile_result(calc.PileInput(t, D(ra), pile_type, failed,
                                           D(ultimate) if ultimate else None, D(settlement) if settlement else None))


def failed_test():
    """76# 改成在 5000kN 破坏：最后一级本级沉降 20.00（> 前一级 3.91 的 5 倍），累计 38.50 + … > 40。"""
    t = sample()
    rows = list(t.loading)
    rows[-1] = LoadRow("9", D("5000"), D("120"), D("1080"), D("25.00"), D("43.50"))
    return replace(t, rows=rows, loading_count=len(rows))


def test_not_failed():
    """未破坏：极限承载力“≥最大试验荷载”，相应沉降量 = 最大沉降量（JGJ 106-2014 第 4.4.2 条第 5 款）；设计值 = 2Ra。"""
    r = result(sample())
    assert r.design_ultimate == D("5000") and r.design_text == "≥5000"
    assert r.ultimate_text == "≥5000" and str(r.settlement) == "24.55" and r.remark == "未破坏"
    assert r.satisfied and calc.pile_warnings(r) == []


def test_failed_takes_previous_level():
    """破坏：极限承载力取前一级荷载，相应沉降量取前一级累计沉降（用户 2026-12-01 确定）。"""
    r = result(failed_test(), failed=True)
    assert r.ultimate == D("4500") and r.ultimate_text == "4500" and str(r.settlement) == "18.50"
    assert r.remark == "破坏" and not r.satisfied


def test_failed_manual_values():
    """缓变型等情况手动填写极限承载力和相应沉降量。"""
    r = result(failed_test(), failed=True, ultimate="4800", settlement="40.00")
    assert r.ultimate_text == "4800" and str(r.settlement) == "40.00" and not r.satisfied


def test_possible_failure_rules():
    """可能破坏：最后一级本级沉降 > 前一级 5 倍且累计 > 40mm；或最大试验荷载 < 2Ra（§3.3）。"""
    assert calc.possible_failure(sample(), D("2500")) == []
    reasons = calc.possible_failure(failed_test(), D("2500"))
    assert len(reasons) == 1 and "5 倍" in reasons[0] and "40mm" in reasons[0]
    reasons = calc.possible_failure(sample(), D("3000"))
    assert reasons == ["最大试验荷载 5000kN 小于 2Ra = 6000kN（没有加载到设计要求）"]


def test_five_times_needs_40mm():
    """沉降比超过 5 倍但累计不超过 40mm 时不提示（两个条件同时满足）。"""
    t = sample()
    rows = list(t.loading)
    rows[-1] = LoadRow("9", D("5000"), D("120"), D("1080"), D("20.00"), D("38.50"))
    assert calc.possible_failure(replace(t, rows=rows, loading_count=10), D("2500")) == []


def test_ra_checks_only_warn():
    """未破坏的桩：最大试验荷载 ≠ 2Ra、分级荷载 ≠ 2Ra/10 时提示，不改数（§3.2）。"""
    r = result(sample(), ra="2000")
    assert calc.pile_warnings(r) == [
        "76#：最大试验荷载 5000kN，与录入的 Ra 2000kN 的 2 倍 4000kN 不一致，请核对",
        "76#：分级荷载 500kN，不是 2Ra = 4000kN 的 1/10（400kN），请核对（JGJ 106-2014 第 4.3.3 条）",
    ]
    assert r.ultimate_text == "≥5000"
    assert calc.pile_warnings(result(failed_test(), failed=True)) == []  # 破坏桩不核对加载量


def paragraphs(results, total=400, dates=(date(2023, 9, 1), date(2023, 9, 8), date(2023, 9, 11), date(2023, 9, 12))):
    return calc.paragraphs(results=results, total=total, project_name="示例工程", project_address="示例路 2 号",
                           client="甲建设", company="示例检测有限公司", participants=PARTIES, dates=list(dates))


def test_sample_paragraphs():
    """样例 4 根桩、Ra 相同、都未破坏（§4 的例子）。"""
    t = paragraphs([result(x) for x in samples()])
    assert t.overview_parties == "该工程位于示例路 2 号，由甲建设建设；乙设计院设计；丙监理监理；丁施工施工。"
    assert t.overview_piles == ("本工程受检桩桩型为旋挖钻孔灌注桩，设计桩径为800mm，设计桩长为15m，"
                                "设计单桩竖向抗压承载力特征值Ra为2500kN。")
    assert t.overview_commission == (
        "受甲建设委托，示例检测有限公司于2023年9月1日、8日、11日、12日对示例工程4根工程桩（旋挖钻孔灌注桩，"
        "桩号76#、115#、255#、324#）进行单桩竖向抗压静载试验。该项目工程桩共施工400根，抽检比例为1%。")
    head = "示例工程，乙设计院设计单桩竖向抗压承载力特征值Ra≥2500kN的4根工程桩（旋挖钻孔灌注桩，桩号76#、115#、255#、324#）经检测："
    assert t.conclusion_summary == head and t.conclusion_final == head
    assert t.conclusion_summary_result == "76#、115#、255#、324#工程桩单桩竖向抗压极限承载力均≥5000kN，满足设计要求。"
    assert t.conclusion_final_result == ("76#、115#、255#、324#工程桩单桩竖向抗压极限承载力均≥5000kN，"
                                         "单桩竖向抗压承载力特征值Ra均≥2500kN，满足设计要求。")
    assert t.results[0] == ("1、76#工程桩设计单桩竖向抗压极限承载力≥5000kN，分级荷载取500kN，加载至5000kN，"
                            "沉降量为24.55mm，未破坏，停止加载；")
    assert t.results[-1].endswith("沉降量为29.79mm，未破坏，停止加载。")


def test_single_pile_has_no_jun():
    """只有 1 根桩时不写“均”。"""
    t = paragraphs([result(sample())], total=10, dates=[date(2023, 9, 12)])
    assert t.conclusion_final_result == "76#工程桩单桩竖向抗压极限承载力≥5000kN，单桩竖向抗压承载力特征值Ra≥2500kN，满足设计要求。"
    assert "抽检比例为10%" in t.overview_commission
    assert t.results == ["1、76#工程桩设计单桩竖向抗压极限承载力≥5000kN，分级荷载取500kN，加载至5000kN，"
                         "沉降量为24.55mm，未破坏，停止加载。"]


def test_groups_by_ra_and_failed_pile():
    """Ra 不同时按 Ra 分组；每组一句，句间分号；破坏桩单独一句“不满足设计要求”（用户 2026-12-02 同意）。"""
    t76, t115, t255, t324 = samples()
    results = [result(t76), result(t115), result(t255), result(t324, ra="3000")]
    results[1] = result(replace(failed_test(), pile_no="115#"), failed=True)
    t = paragraphs(results)
    assert t.conclusion_summary == (
        "示例工程，乙设计院设计单桩竖向抗压承载力特征值Ra≥2500kN的3根工程桩（旋挖钻孔灌注桩，桩号76#、115#、255#）、"
        "Ra≥3000kN的1根工程桩（旋挖钻孔灌注桩，桩号324#）经检测：")
    assert t.conclusion_summary_result == (
        "76#、255#工程桩单桩竖向抗压极限承载力均≥5000kN，满足设计要求；324#工程桩单桩竖向抗压极限承载力≥6000kN，满足设计要求。"
        "115#工程桩单桩竖向抗压极限承载力为4500kN，不满足设计要求。")
    assert t.conclusion_final_result.startswith(
        "76#、255#工程桩单桩竖向抗压极限承载力均≥5000kN，单桩竖向抗压承载力特征值Ra均≥2500kN，满足设计要求；")
    assert "设计单桩竖向抗压承载力特征值Ra为2500kN、3000kN" in t.overview_piles
    assert "沉降量为43.50mm，破坏，停止加载；" in t.results[1]


def test_design_values_distinct():
    """桩长、桩径、Ra 不同时按桩号顺序去重，用“、”连接（同低应变）。"""
    a, b = samples()[:2]
    t = paragraphs([result(a), result(replace(b, length=D("18"), diameter=D("1000")), ra="3000")])
    assert "设计桩径为800mm、1000mm，设计桩长为15m、18m" in t.overview_piles


def test_two_pile_types():
    a, b = samples()[:2]
    t = paragraphs([result(a), result(b, pile_type="预应力管桩")])
    assert "（旋挖钻孔灌注桩、预应力管桩，桩号76#、115#）" in t.overview_commission
    assert "（旋挖钻孔灌注桩、预应力管桩，桩号76#、115#）经检测" in t.conclusion_final


def test_percent_rounding_same_as_low_strain():
    """抽检比例：GB/T 8170 修约到 2 位小数，修约后是整数的不写小数。"""
    stats = calc.statistics([result(x) for x in samples()], 300)
    assert calc.percent_text(stats.ratio) == "1.33%"
    assert calc.percent_text(calc.statistics([result(sample())], 8).ratio) == "12.50%"


def test_num_has_no_exponent():
    assert calc.num(D("2.5E+3") * 2) == "5000"
    assert calc.num(D("24.50")) == "24.50"


def test_instrument_lines():
    """检测仪器（用户 2026-12-03 确定）：同规格百分表合并一行，编号按勾选顺序用“、”连接；千斤顶及压力表每套一行；
    最后是固定文字。没有规格时不写括号。"""
    from reportgen.report_types.pile_static_load.models import DialGauge, JackSet
    gauges = [DialGauge("0～50mm", "BF-01"), DialGauge("0～30mm", "BF-09"), DialGauge("0～50mm", "BF-02"), DialGauge("", "BF-X")]
    jacks = [JackSet("320t", "QJD-01", "0～100MPa", "YLB-01"), JackSet("", "QJD-02", "", "YLB-02")]
    assert calc.instrument_lines(gauges, jacks, " 主机：A\n\n位移计：B ") == [
        "百分表（0～50mm）：BF-01、BF-02",
        "百分表（0～30mm）：BF-09",
        "百分表：BF-X",
        "千斤顶（320t）及压力表（0～100MPa）：QJD-01、YLB-01",
        "千斤顶及压力表：QJD-02、YLB-02",
        "主机：A",
        "位移计：B",
    ]
