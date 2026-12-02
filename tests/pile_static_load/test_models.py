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
    assert loaded.instruments.startswith("百分表")
    assert loaded.info == project.info


def test_new_project_takes_instruments_from_settings():
    assert models.new_project(sample_settings()).instruments == models.instruments(sample_settings())
    assert models.new_project().instruments == ""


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
    empty = models.StaticLoadProject()
    assert models.validate(empty, models.Inputs())[0] == "导入数据：还没有上传仪器文件"


def test_manual_values_must_come_in_pairs(tmp_path):
    project = sample_project(tmp_path)
    project.piles["76#"] = models.PileSetting(failed=True, ultimate=D("4500"))
    errors = models.validate(project, models.load_inputs(project, tmp_path))
    assert errors == ["导入数据：76# 手动填写极限承载力时，相应沉降量也要填写（或者两个都不填）"]


def test_setup_problems():
    from reportgen.common.settings import Settings
    assert models.type_setup_problems(Settings()) == ["报告编号前缀", "检测仪器清单"]
    assert models.type_setup_problems(sample_settings()) == []
