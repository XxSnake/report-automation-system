"""静载项目：保存/读取、逐根桩的 Ra 与桩型、读取上传文件（排序、重复桩号）、校验。"""

from decimal import Decimal as D

from reportgen.report_types.pile_static_load import models

from .factory import FIXTURES, add_file, sample_project, sample_settings


def test_round_trip(tmp_path):
    project = sample_project(tmp_path)
    project.piles["76#"] = models.PileSetting(ra=D("3000"), failed=True, ultimate=D("4500"), settlement=D("18.50"))
    project.piles["115#"] = models.PileSetting()  # 默认值不保存
    store = models.project_store(tmp_path)
    store.save(project)
    loaded = store.load(project.id)
    assert loaded.ra == D("2500") and loaded.total_piles == 400
    assert loaded.piles == {"76#": project.piles["76#"]}
    assert [f.filename for f in loaded.files] == [f.filename for f in project.files]
    assert loaded.dial_gauges == project.dial_gauges and loaded.jack_sets == project.jack_sets
    assert "fixed_instruments" not in models.to_dict(loaded)  # 固定文字已去掉（用户 2026-12-07）
    assert loaded.info == project.info


def test_new_project_instruments_not_ticked():
    """百分表、千斤顶及压力表每份报告勾选，新建项目默认不勾。"""
    project = models.new_project(sample_settings())
    assert project.dial_gauges == [] and project.jack_sets == []


def test_instrument_settings_round_trip():
    from .factory import GAUGES, JACKS
    s = sample_settings()
    assert models.dial_gauges(s) == GAUGES and models.jack_sets(s) == JACKS
    assert "instruments" not in s.report_types[models.REPORT_TYPE]


def test_old_instrument_text_is_ignored():
    """旧版的“检测仪器清单”（instruments）和“固定文字”（fixed_instruments）已不用：读取时忽略，
    保存设置时去掉（用户 2026-12-07：报告中没有静载荷测试仪）。"""
    from reportgen.common.settings import Settings
    from .factory import GAUGES, JACKS
    s = Settings(report_types={models.REPORT_TYPE: {"instruments": "旧写法", "fixed_instruments": "静载荷测试仪：旧"}})
    assert models.dial_gauges(s) == []
    models.set_instruments(s, GAUGES, JACKS)
    assert not {"instruments", "fixed_instruments"} & set(s.report_types[models.REPORT_TYPE])
    d = models.to_dict(models.StaticLoadProject())
    d["instruments"], d["fixed_instruments"] = "旧写法", "静载荷测试仪：旧"
    loaded = models.from_dict(d)
    assert loaded.dial_gauges == [] and loaded.jack_sets == []


def test_merge_old_serials():
    """旧版每套有千斤顶、压力表两个编号，合成一个（用户 2026-12-07 改为共用一个编号）。"""
    assert models.merge_serials("QJD-01", "QJD-01") == "QJD-01"
    assert models.merge_serials("QJD-01", "") == "QJD-01"
    assert models.merge_serials("", " YLB-01 ") == "YLB-01"
    assert models.merge_serials("QJD-01", "YLB-01") == "QJD-01、YLB-01"  # 不同时都保留，不丢信息
    assert models.merge_serials("", "") == ""


def test_old_jack_sets_with_two_serials():
    """本机设置和项目文件中旧版的千斤顶及压力表（jack_serial、gauge_serial）读取时合成一个编号；保存后是新写法。"""
    from reportgen.common.settings import Settings
    old = [
        {"jack_spec": "320t", "jack_serial": "QJD-01", "gauge_spec": "0～100MPa", "gauge_serial": "QJD-01"},
        {"jack_spec": "500t", "jack_serial": "QJD-02", "gauge_spec": "0～60MPa", "gauge_serial": "YLB-02"},
        {"jack_spec": "630t", "jack_serial": "", "gauge_spec": "", "gauge_serial": "YLB-03"},
        {"jack_spec": "", "jack_serial": "", "gauge_spec": "", "gauge_serial": ""},  # 空的忽略
    ]
    expected = [models.JackSet("320t", "0～100MPa", "QJD-01"), models.JackSet("500t", "0～60MPa", "QJD-02、YLB-02"),
                models.JackSet("630t", "", "YLB-03")]
    s = Settings(report_types={models.REPORT_TYPE: {"jack_sets": old}})
    assert models.jack_sets(s) == expected
    models.set_instruments(s, [], models.jack_sets(s))
    assert s.report_types[models.REPORT_TYPE]["jack_sets"][1] == {"jack_spec": "500t", "gauge_spec": "0～60MPa", "serial": "QJD-02、YLB-02"}

    d = models.to_dict(models.StaticLoadProject())
    d["jack_sets"] = old[:2]
    loaded = models.from_dict(d)
    assert loaded.jack_sets == expected[:2]
    assert models.to_dict(loaded)["jack_sets"][0] == {"jack_spec": "320t", "gauge_spec": "0～100MPa", "serial": "QJD-01"}


def test_pile_ra_and_type():
    project = models.StaticLoadProject(ra=D("2500"), pile_types=["灌注桩", "管桩"])
    project.piles["2#"] = models.PileSetting(ra=D("3000"), pile_type="管桩")
    project.piles["3#"] = models.PileSetting(pile_type="已删除的桩型")
    assert project.pile_ra("1#") == D("2500") and project.pile_ra("2#") == D("3000")
    assert project.pile_type("1#") == "灌注桩" and project.pile_type("2#") == "管桩" and project.pile_type("3#") == "灌注桩"


def test_inputs_sorted_by_pile_number(tmp_path):
    project = sample_project(tmp_path)
    inputs = models.load_inputs(project, tmp_path)
    assert inputs.errors == []
    assert [p.test.pile_no for p in inputs.piles] == ["76#", "115#", "255#", "324#"]
    assert [d.day for d in inputs.dates] == [1, 8, 11, 12]


def test_duplicate_pile_is_error(tmp_path):
    project = sample_project(tmp_path)
    add_file(tmp_path, project, (FIXTURES / "pile_76.docx").read_bytes(), "又一个76.docx")
    inputs = models.load_inputs(project, tmp_path)
    assert len(inputs.piles) == 4
    assert inputs.errors == ["导入数据：桩号 76# 重复（“pile_76.docx”和“又一个76.docx”），请删除其中一个"]
    assert inputs.errors[0] in models.validate(project, inputs)


def test_missing_file_and_bad_stored_name(tmp_path):
    project = sample_project(tmp_path, files=("pile_76.docx",))
    models.stored_path(tmp_path, project, project.files[0]).unlink()
    project.files.append(models.PileFile("../../etc.docx", "x.docx", ""))
    inputs = models.load_inputs(project, tmp_path)
    assert inputs.piles == []
    assert "原文件不见了" in inputs.errors[0] and "文件名不对" in inputs.errors[1]


def test_validate(tmp_path):
    project = sample_project(tmp_path, ra=None)
    project.total_piles = 3
    project.pile_types = []
    errors = models.validate(project, models.load_inputs(project, tmp_path))
    assert errors == [
        "项目信息未填写桩型",
        "项目信息：施工总根数（3）小于检测根数（4）",
        "项目信息未填写设计单桩竖向抗压承载力特征值 Ra",
    ]
    project.dial_gauges, project.jack_sets = [], []
    errors = models.validate(project, models.load_inputs(project, tmp_path))
    assert errors[-2:] == ["项目信息未勾选百分表", "项目信息未勾选千斤顶及压力表"]
    empty = models.StaticLoadProject()
    assert models.validate(empty, models.Inputs())[0] == "导入数据：还没有上传仪器文件"


def test_manual_values_must_come_in_pairs(tmp_path):
    project = sample_project(tmp_path)
    project.piles["76#"] = models.PileSetting(failed=True, ultimate=D("4500"))
    errors = models.validate(project, models.load_inputs(project, tmp_path))
    assert errors == ["导入数据：76# 手动填写极限承载力时，相应沉降量也要填写（或者两个都不填）"]


def test_setup_problems():
    from reportgen.common.settings import Settings
    assert models.type_setup_problems(Settings()) == ["报告编号前缀", "百分表", "千斤顶及压力表"]
    assert models.type_setup_problems(sample_settings()) == []
