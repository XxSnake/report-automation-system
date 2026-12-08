"""平板载荷的项目数据：按测试日期排序、重复点号、逐点 fak、校验、JSON 往返、与静载共用仪器设置。"""

from decimal import Decimal as D

from reportgen.report_types.plate_load import models

from .factory import FIXTURES, add_file, sample_project, sample_settings


def test_sorted_by_date_then_upload_order(tmp_path):
    project = sample_project(tmp_path)
    inputs = models.load_inputs(project, tmp_path)
    assert inputs.errors == []
    # 上传顺序 A-B-1(04-02)、2-F(04-01)、11-12-A(04-02)、12-E(04-01)、12-F(04-01)
    assert [p.test.point_no for p in inputs.points] == ["2-F轴", "12-E轴", "12-F轴", "A-B-1轴", "11-12-A轴"]
    assert [str(d) for d in inputs.dates] == ["2025-04-01", "2025-04-02"]


def test_duplicate_point(tmp_path):
    project = sample_project(tmp_path, files=("point_2-F.docx",))
    add_file(tmp_path, project, (FIXTURES / "point_2-F.docx").read_bytes(), "again.docx")
    inputs = models.load_inputs(project, tmp_path)
    assert len(inputs.points) == 1 and "点号 2-F轴 重复" in inputs.errors[0]


def test_point_fak_and_validate(tmp_path):
    project = sample_project(tmp_path, fak=None)
    inputs = models.load_inputs(project, tmp_path)
    assert "项目信息未填写设计地基承载力特征值 fak" in models.validate(project, inputs)
    project.fak = D(180)
    project.points["12-E轴"] = models.PointSetting(fak=D(200))
    assert project.point_fak("12-E轴") == D(200) and project.point_fak("2-F轴") == D(180)
    project.points["2-F轴"] = models.PointSetting(failed=True, ultimate=D(300))
    assert any("相应沉降量也要填写" in e for e in models.validate(project, inputs))


def test_json_round_trip(tmp_path):
    project = sample_project(tmp_path)
    project.points["12-E轴"] = models.PointSetting(fak=D(200), failed=True, ultimate=D(324), settlement=D("12.39"))
    project.points["2-F轴"] = models.PointSetting()  # 默认值不保存
    d = models.to_dict(project)
    assert list(d["points"]) == ["12-E轴"]
    back = models.from_dict(d)
    assert back.points["12-E轴"] == project.points["12-E轴"]
    assert back.fak == D(180) and back.jack_sets == project.jack_sets and back.info == project.info


def test_instruments_shared_with_static():
    s = sample_settings()
    from reportgen.report_types.pile_static_load import models as static
    assert models.dial_gauges(s) == static.dial_gauges(s) and models.jack_sets(s) == static.jack_sets(s)
    assert models.report_no_prefix(s) == "PL-" and static.report_no_prefix(s) == "SL-"
    assert models.type_setup_problems(s) == []
