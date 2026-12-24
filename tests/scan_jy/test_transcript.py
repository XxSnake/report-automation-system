"""识别结果的核对与生成 .JY（docs/scan-to-jy.md §3、§4）。

transcript_3-13.json 是用 prepare 切图后、逐格识别用户 3-13# 手写记录（5 页）得到的结果（工程名称已脱敏）。
按它生成的 .JY 与用户用 RS 软件保存的文件只差测试时间的秒（手写记录没有秒），各级读数完全相同。
"""

import copy
import json
from decimal import Decimal as D
from pathlib import Path

import pytest

from reportgen.common.rsjyc_jy import read_jy
from reportgen.scan_jy import build, checks, transcript
from reportgen.scan_jy.__main__ import DEFAULT_TEMPLATE, main

HERE = Path(__file__).parent
DATA = json.loads((HERE / "transcript_3-13.json").read_text(encoding="utf-8"))


def load(d=DATA):
    return transcript.from_dict(d)


def test_sample_passes_checks():
    t = load()
    assert len(t.stages) == 14 and t.stages[8].load == 200 and not t.stages[9].loading
    assert checks.check(t) == []


def test_build_matches_rs_file():
    """生成的读数与 RS 软件保存的文件相同（模板即那个文件的脱敏副本）。"""
    template = read_jy(DEFAULT_TEMPLATE.read_bytes())
    out = read_jy(build.build(load(), template))
    assert out.records == template.records
    assert out.raw[64:] == template.raw[64:]  # 只有测试时间不同（秒）


def test_summary_matches_exported_word():
    """各级累计沉降与 RS 软件导出的汇总表一致（14.36、回弹后 12.82）。"""
    rows = build.summary(load())
    assert rows[8][1:] == (200, D("5.10"), D("14.36"))
    assert rows[-1][1:] == (0, D("-0.67"), D("12.82"))


def edited(fn):
    d = copy.deepcopy(DATA)
    fn(d)
    return checks.check(load(d))


def test_average_mismatch_flagged():
    """把 9 认成 8（这份记录的 9 写得像 P）：平均值对不上。"""
    issues = edited(lambda d: d["stages"][1]["readings"][2].__setitem__("avg", "0.58"))
    assert any("0.59" in str(i) and "0.58" in str(i) for i in issues)


def test_gauge_going_backwards_flagged():
    issues = edited(lambda d: d["stages"][2]["readings"][4]["gauges"].__setitem__(2, "1.05"))
    assert any("3号表 1.05 比上一次 1.15 减小了" in str(i) for i in issues)


def test_time_sequence_flagged():
    issues = edited(lambda d: d["stages"][0]["readings"][3].__setitem__("time", 40))
    assert any("读数时间" in str(i) for i in issues)


def test_unreadable_cell_flagged_and_blocks_build(tmp_path):
    d = copy.deepcopy(DATA)
    d["stages"][3]["readings"][0]["avg"] = None
    d["stages"][3]["readings"][0]["note"] = "平均值被涂改"
    issues = checks.check(load(d))
    assert any("看不清" in str(i) and "涂改" in str(i) for i in issues)
    path = tmp_path / "t.json"
    path.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    assert main(["build", str(path), "-o", str(tmp_path / "x.JY")]) == 1
    assert not (tmp_path / "x.JY").exists()


def test_load_steps_flagged():
    issues = edited(lambda d: d["stages"][3].__setitem__("load", 110))
    assert any("不是分级荷载" in str(i) for i in issues)


def test_cli_build(tmp_path, capsys):
    out = tmp_path / "3-13.JY"
    assert main(["build", str(HERE / "transcript_3-13.json"), "-o", str(out)]) == 0
    assert read_jy(out.read_bytes()).point_no == "3-13#"
    assert "14.36" in capsys.readouterr().out


def test_recorder_arithmetic_needs_confirmation():
    """样例中 80kN 30、45min 两行：手写平均值比四块表平均大 0.01（RS 软件中录入的是手写值）。
    未确认时提示，确认（confirmed）后不再提示。"""
    def unconfirm(d):
        for r in d["stages"][2]["readings"]:
            r.pop("confirmed", None)
    issues = edited(unconfirm)
    assert [(i.load, i.time) for i in issues] == [(80, 30), (80, 45)]
    assert "1.05, 1.08, 1.14, 1.17 的平均为 1.11，与手写的平均值 1.12 不符" in str(issues[0])


def test_plate_area_default_and_written():
    """记录表头的承压板面积写入 .JY；不写按 1 ㎡（模板）。荷载照记录抄，不随面积变。"""
    template = read_jy(DEFAULT_TEMPLATE.read_bytes())
    assert load().plate_area == D(1)
    assert read_jy(build.build(load(), template)).plate_area == 1.0
    half = copy.deepcopy(DATA)
    half["plate_area"] = 0.5
    for s in half["stages"]:
        s["load"] //= 2  # 0.5 ㎡ 压板：设计承载力 × 2 × 0.5，最大 100 kN
    t = load(half)
    assert checks.check(t) == []
    out = read_jy(build.build(t, template))
    assert out.plate_area == 0.5 and out.stage_loads[8] == 100 and out.stage_loads[-1] == 0


def test_plate_area_must_be_positive():
    for bad in (0, -1, "abc"):
        d = copy.deepcopy(DATA)
        d["plate_area"] = bad
        with pytest.raises(transcript.TranscriptError):
            load(d)
