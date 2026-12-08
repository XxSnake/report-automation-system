"""平板载荷的判定与报告文字（plate-load.md §3、§4），用 5 个点的真实读数（脱敏）。"""

from dataclasses import replace
from datetime import date
from decimal import Decimal as D

from reportgen.report_types.plate_load import calc
from reportgen.report_types.plate_load.readers import LoadRow

from .test_readers import read

PARTIES = {"owner": "建设甲", "designer": "设计乙", "supervisor": "监理丙", "contractor": "施工丁"}
DATES = [date(2025, 4, 1), date(2025, 4, 2)]


def result(name="point_2-F.docx", fak="180", **kw):
    return calc.point_result(calc.PointInput(read(name), D(fak), **kw))


def test_unfailed_point():
    r = result()
    assert (r.design_ultimate, r.step_load, r.max_load, r.max_settlement) == (D(360), D(36), D(360), D("14.47"))
    assert calc.plain(r.level) == "10"  # 第一级两级一起加：360 ÷ 36 = 10（用户 2026-12-08）
    assert calc.plain(r.max_force_kn) == "180"  # 360kPa × 0.5㎡ = 180kN（用户 2026-12-08）
    assert (r.ultimate_text, r.characteristic_text, str(r.settlement)) == ("≥360", "≥180", "14.47")
    assert r.satisfied and calc.point_warnings(r) == []


def test_failed_point_takes_previous_level():
    r = result(failed=True)
    assert (r.ultimate, r.settlement) == (D(324), D("9.67"))  # 前一级（GB 50007-2011 第 C.0.7 条）
    assert (r.ultimate_text, r.characteristic_text) == ("324", "162")
    assert not r.satisfied
    manual = result(failed=True, ultimate=D("300"), settlement=D("8.00"))
    assert (manual.ultimate, manual.settlement) == (D(300), D("8.00"))


def test_plain_and_width():
    assert calc.plain(D("180.0")) == "180" and calc.plain(D("112.50")) == "112.5"
    assert calc.plate_width_mm(D("0.25")) == D(500)


def test_possible_failure():
    t = read("point_2-F.docx")
    assert calc.possible_failure(t, D(180)) == []
    assert any("小于 2fak = 400kPa" in s for s in calc.possible_failure(t, D(200)))
    rows = list(t.rows[:10])
    rows[-1] = LoadRow("9", D(360), D(120), D(1080), D("45.00"), D("54.67"))  # 本级 45 > 3.09 × 5，54.67 ≥ 707 × 6%
    reasons = calc.possible_failure(replace(t, rows=rows, loading_count=10), D(180))
    assert any("5 倍" in s for s in reasons) and any("边宽 707mm 的 6%" in s for s in reasons)


def test_fak_mismatch_warned():
    w = calc.point_warnings(result(fak="200"))
    assert any("与录入的 fak 200kPa 的 2 倍 400kPa 不一致" in s for s in w)
    assert any("不是 2fak = 400kPa 的 1/10（40kPa）" in s for s in w)


def test_instrument_rows():
    from tests.pile_static_load.factory import GAUGES, JACKS
    rows = calc.instrument_rows(GAUGES[:3], JACKS[:1])
    assert rows[0] == calc.InstrumentRow("千斤顶及压力表", "千斤顶320t、压力表0～100MPa", "QJD-01")
    assert rows[1] == calc.InstrumentRow("大量程百分表", "0～50mm", "BF-01、BF-02、BF-03")


def all_results(fak=None, failed=()):
    names = ("point_2-F.docx", "point_12-E.docx", "point_12-F.docx", "point_11-12-A.docx", "point_A-B-1.docx")
    return [result(n, (fak or {}).get(n, "180"), failed=n in failed) for n in names]


def paragraphs(results):
    return calc.paragraphs(results=results, project_name="示例工程", project_address="示例地址", client="委托甲",
                           participants=PARTIES, dates=DATES)


def test_paragraphs_match_original_report():
    """与原报告的写法一致（§6 的修正：句号改逗号、日期写法）。"""
    p = paragraphs(all_results())
    points = "2-F轴、12-E轴、12-F轴、11-12-A轴、A-B-1轴"
    assert p.conclusion_summary == (f"本次对示例工程的5个试验点（{points}），设计地基承载力特征值≥180kPa，"
                                    "进行了浅层平板载荷试验，承压板采用面积为0.5㎡的刚性压板。")
    assert p.conclusion_result == ("经试验分析后得出5个试验点的地基承载力极限值≥360kPa，地基承载力特征值≥180kPa，"
                                   "满足设计要求，见表1。")
    assert p.overview_parties == ("本项目为示例工程，位于示例地址。建设单位为建设甲，设计单位为设计乙，"
                                  "施工单位为施工丁，监理单位为监理丙。")
    assert p.overview_commission == ("受委托甲的委托，依据相关检测试验规范以及设计图纸要求，跟随工程进度，"
                                     f"我公司于2025年4月1日至2日对该项目的5个试验点（{points}）进行浅层平板载荷试验。")
    assert p.process_intro.endswith("每点、每级加载值为36kPa，最大加载荷载为360kPa。")
    assert p.process[0] == ("2-F轴试验点：设计地基极限荷载为360kPa；当加压至第10级360kPa荷载时，累计沉降量为14.47mm，"
                            "已加载至设计要求最大试验荷载，且承压板沉降量达到相对稳定标准，达到规范终止试验条件终止试验；")
    assert p.process[-1].endswith("终止试验。")


def test_paragraphs_groups_and_failed():
    """fak 不同时分组，破坏点单独一句（用户 2026-12-08 同意按静载的做法）。"""
    p = paragraphs(all_results(fak={"point_12-F.docx": "170"}, failed=("point_A-B-1.docx",)))
    assert "设计地基承载力特征值：2-F轴、12-E轴、11-12-A轴、A-B-1轴试验点≥180kPa，12-F轴试验点≥170kPa，" in p.conclusion_summary
    assert p.conclusion_result == (
        "经试验分析后得出2-F轴、12-E轴、11-12-A轴试验点的地基承载力极限值≥360kPa，地基承载力特征值≥180kPa，满足设计要求；"
        "12-F轴试验点的地基承载力极限值≥340kPa，地基承载力特征值≥170kPa，满足设计要求；"
        "A-B-1轴试验点的地基承载力极限值为324kPa，地基承载力特征值为162kPa，不满足设计要求，见表1。")
    assert p.process[-1] == ("A-B-1轴试验点：设计地基极限荷载为360kPa；当加压至第10级360kPa荷载时，累计沉降量为17.77mm，"
                             "达到规范终止试验条件终止试验。")  # 按原报告写法，去掉“已加载至设计要求……”（用户 2026-12-08）
