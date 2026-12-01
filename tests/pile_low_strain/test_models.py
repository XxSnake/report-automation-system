"""录入数据：JSON 互转、本机设置、读取上传的原文件、校验（桩数与图片数、施工总根数等）。"""

from datetime import date
from decimal import Decimal as D

from reportgen.common.settings import Settings, load_settings, save_settings
from reportgen.report_types.indoor_air import models as indoor_models
from reportgen.report_types.pile_low_strain import models

from .factory import Row, make_project, sample_rows


def test_json_round_trip(tmp_path):
    project = make_project(tmp_path)
    project.info.test_dates = [date(2026, 10, 13), date(2026, 10, 15)]
    project.strength_percent = D("95.0")
    project.supplement = "补充结论"
    store = models.project_store(tmp_path)
    store.save(project)
    loaded = store.load(project.id)
    assert loaded == project
    assert str(loaded.strength_percent) == "95.0"  # 保留录入的写法


def test_pile_and_indoor_projects_share_data_dir(tmp_path):
    """两种报告的项目都在 data/ 下，靠 report_type 区分；数据版本各自编号。"""
    pile = make_project(tmp_path)
    models.project_store(tmp_path).save(pile)
    indoor = indoor_models.new_project()
    indoor_models.project_store(tmp_path).save(indoor)
    assert models.project_store(tmp_path).list_ids() == [pile.id]
    assert indoor_models.project_store(tmp_path).list_ids() == [indoor.id]
    import json
    doc = json.loads((tmp_path / f"{pile.id}.json").read_text(encoding="utf-8"))
    assert doc["report_type"] == "pile_low_strain" and doc["schema_version"] == models.SCHEMA_VERSION


def test_settings_sections(tmp_path):
    """前缀、仪器按报告类型分开保存；室内空气原有的设置不受影响。"""
    settings = Settings(company="示例检测公司")
    indoor_models.set_report_no_prefix(settings, "XX-KQHJ-")
    models.set_report_no_prefix(settings, "XX-DJJC-")
    models.set_instrument(settings, "RSM-PRT(T)", "SB-001")
    save_settings(settings, tmp_path)
    loaded = load_settings(tmp_path)
    assert indoor_models.report_no_prefix(loaded) == "XX-KQHJ-"
    assert models.report_no_prefix(loaded) == "XX-DJJC-"
    assert models.instrument(loaded) == ("RSM-PRT(T)", "SB-001")
    assert models.type_setup_problems(loaded) == []
    assert models.type_setup_problems(Settings()) == ["报告编号前缀", "检测仪器型号", "检测仪器设备编号"]


def test_load_inputs_and_validate_ok(tmp_path):
    project = make_project(tmp_path)
    inputs = models.load_inputs(project, tmp_path)
    assert len(inputs.summary.piles) == 6 and len(inputs.waveforms.blocks) == 6
    assert models.validate(project, inputs) == []
    assert models.input_warnings(project, inputs) == []
    assert models.detection_dates(project, inputs) == [date(2026, 10, 13)]
    project.info.test_dates = [date(2026, 10, 14)]  # 填写了就用填写的
    assert models.detection_dates(project, inputs) == [date(2026, 10, 14)]


def test_pile_count_must_equal_image_count(tmp_path):
    project = make_project(tmp_path, labels=[f"JZ{i}" for i in range(1, 6)])  # 6 根桩、5 张图
    errors = models.validate(project, models.load_inputs(project, tmp_path))
    assert errors == ["导入数据：结果汇总表有 6 根桩，波形图有 5 张图，数量不一致（波形图按顺序与桩对应）"]


def test_waveform_label_mismatch_is_a_warning(tmp_path):
    """按顺序对应；图中标注的桩号与汇总表不同时提示核对，不阻止输出。"""
    project = make_project(tmp_path, labels=["JZ1", "JZ2", "JZ4", "JZ3", "JZ5", "JZ6"])
    inputs = models.load_inputs(project, tmp_path)
    assert models.validate(project, inputs) == []
    warnings = models.input_warnings(project, inputs)
    assert len(warnings) == 2 and warnings[0].startswith("第 3 张波形图标注的桩号是“JZ4”，汇总表第 3 根桩是“JZ3”")


def test_validate_missing_inputs(tmp_path):
    project = models.new_project()
    errors = models.validate(project, models.load_inputs(project, tmp_path))
    assert errors == [
        "导入数据：还没有上传结果汇总表",
        "导入数据：还没有上传波形图",
        "项目信息未填写桩型",
        "项目信息未填写施工总根数",
    ]


def test_total_piles_not_less_than_tested(tmp_path):
    project = make_project(tmp_path, total_piles=5)
    errors = models.validate(project, models.load_inputs(project, tmp_path))
    assert errors == ["项目信息：施工总根数（5）小于检测根数（6）"]


def test_missing_stored_file(tmp_path):
    project = make_project(tmp_path)
    models.stored_path(tmp_path, project, "waveforms").unlink()
    inputs = models.load_inputs(project, tmp_path)
    assert inputs.waveforms is None
    assert any("波形图原文件不见了" in e for e in models.validate(project, inputs))


def test_broken_stored_file(tmp_path):
    project = make_project(tmp_path, rows=sample_rows() + [Row("JZ7", length="x")], labels=[f"JZ{i}" for i in range(1, 8)])
    errors = models.validate(project, models.load_inputs(project, tmp_path))
    assert errors == ["导入数据：结果汇总表：第 7 行（桩号 JZ7）桩长“x”不是数字"]
