"""检验检测报告输出：占位符、数值、工程类别、结果表行数与合并、抽样数量、模拟项目、超标警告、本机设置。"""

import struct
import zlib
from datetime import date
from decimal import Decimal as D

import docx
import docx.text.paragraph
import pytest
from docx.enum.text import WD_TAB_ALIGNMENT
from docx.oxml.ns import qn

from reportgen.common.settings import Settings, load_settings, save_settings
from reportgen.report_types.indoor_air import calc, report
from reportgen.common.docx_report import BLANK_DATE
from reportgen.report_types.indoor_air.models import Instrument, ValidationError, pending_dates
from reportgen.report_types.indoor_air.sampling import Room, sampling_summary
from reportgen.report_types.indoor_air.standards import BuildingClass

from .factory import make_project


def fake_png(path, width=40, height=10, rgb=(30, 90, 200)):
    """程序生成的假 Logo（纯色 PNG），不用真实公司 Logo。"""
    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    return path


def make_settings(**kwargs) -> Settings:
    settings = Settings(
        company="示例检测公司",
        company_address="示例省示例市示例路1号",
        company_address_short="示例市示例路1号",
        company_postcode="000000",
        company_phone="0000-1111111",
        company_fax="0000-2222222",
        **kwargs,
    )
    report.set_report_instruments(settings, sampler="CY-01", balance="TP-02", barometer="QY-03")
    return settings


def with_serials(project):
    for key in ("benzene", "toluene", "xylene", "tvoc"):
        project.params[key].instrument = Instrument("GC", "GC-001")
        project.params[key].desorber = Instrument("TD", "TD-001")
    for key in ("formaldehyde", "ammonia"):
        project.params[key].instrument = Instrument("SP", "SP-001")
    project.params["radon"].instrument = Instrument("RN", "RN-001")
    return project


def _build(project, settings=None, **kwargs):
    return report.build_report(project, calc.calculate(project), settings or make_settings(), **kwargs)


def _project(**kwargs):
    return with_serials(make_project(**kwargs))


def _project_17():
    """在样例后加一个 1500㎡ 的房间（手动设置 6 点），共 17 点。"""
    project = _project()
    room = Room("房间D", "ge1000", points_override=6)
    room.readings = {k: (v * 2)[:6] for k, v in project.rooms[0].readings.items()}
    project.rooms.append(room)
    project.sampling_bands = ["lt50", "50-100", "500-1000", "ge1000"]
    return project


def _text(el) -> str:
    return "".join(t.text or "" for t in el.iter(qn("w:t")))


def _all_parts_text(doc) -> str:
    parts = [doc.part] + [p for p in doc.part.package.iter_parts() if "header" in str(p.partname) or "footer" in str(p.partname)]
    return "\n".join(_text(p.element) for p in parts)


def _table(doc, first_cell: str):
    return next(t for t in doc.tables if t.rows[0].cells[0].text.strip().startswith(first_cell))


def _rows(tbl):
    return tbl._tbl.findall(qn("w:tr"))


def _cell_texts(tr):
    return [_text(tc).strip() for tc in tr.findall(qn("w:tc"))]


def _vmerge(tc):
    vm = tc.find(qn("w:tcPr") + "/" + qn("w:vMerge"))
    return None if vm is None else (vm.get(qn("w:val")) or "continue")


def _body_paragraphs(doc):
    return [_text(p).strip() for p in doc.element.body.iter(qn("w:p"))]


@pytest.fixture(scope="module")
def out_11():
    return _build(_project())


@pytest.fixture(scope="module")
def doc_11(out_11):
    return out_11.document


# ---------------------------------------------------------------- 占位符、固定修正


def test_no_placeholder_left(doc_11):
    text = _all_parts_text(doc_11)
    assert "{{" not in text and "}}" not in text


def test_project_and_company_fields(doc_11):
    body = _all_parts_text(doc_11)
    for expected in (
        "报告编号：SN2026-001",
        "示例委托单位",
        "示例检测公司检测鉴定中心对示例工程",
        "地\xa0\xa0址：示例省示例市示例路1号",
        "示例市示例路1号[000000]",
        "传真：0000-2222222",
        "建设单位：示例建设单位",
        "设计单位：/",  # 参建单位未填写时填"/"
        "施工单位：示例施工单位",
        "检测员甲、检测员乙",
        "2026年11月20日",
        "报告日期：2026年11月25日",
    ):
        assert expected in body, expected
    instruments = [_cell_texts(tr)[2] for tr in _rows(_table(doc_11, "序号"))[1:]]
    assert instruments == ["CY-01", "TP-02", "GC-001", "TD-001", "SP-001", "QY-03", "RN-001", "/"]


def test_date_format_without_zero_padding():
    assert report.fmt_date(date(2026, 8, 4)) == "2026年8月4日"


def test_dates_can_be_left_blank():
    """确定不了日期时可以先出报告：检测日期、报告日期留空（用户 2026-12-21）。"""
    project = _project()
    project.info.test_date = project.info.report_date = None
    assert pending_dates(project) == ["检测日期", "报告日期"]
    errors, _ = report.report_problems(project, make_settings())
    assert not [e for e in errors if "日期" in e]
    text = _text(_build(project).document.element.body)
    assert "检测日期" + BLANK_DATE in text and "报告日期：" + BLANK_DATE in text


def test_known_template_errors_fixed(doc_11):
    text = _all_parts_text(doc_11)
    assert "靛酚蓝分光光度法" in text and "靛粉蓝" not in text
    paragraphs = [p for p in _body_paragraphs(doc_11) if p]
    assert paragraphs[-1] == "（此页以下无正文）"
    assert "（此页以下正文）" not in paragraphs


def test_page_count_is_a_field(doc_11):
    """封面不计页数（用户 2026-12-01 确定）：封面单独一节，正文一节从第 1 页编起，“共 N 页”为本节页数。"""
    assert len(doc_11.sections) == 2
    header = doc_11.sections[-1].header._element
    instr = [t.text.strip() for t in header.iter(qn("w:instrText"))]
    assert instr == ["PAGE", "SECTIONPAGES"]
    body = doc_11.sections[-1]._sectPr
    assert body.find(qn("w:pgNumType")).get(qn("w:start")) == "1" and body.find(qn("w:titlePg")) is None
    assert report.estimated_pages(11) == 5 and report.estimated_pages(17) == 5


def test_template_metadata_removed(doc_11):
    assert doc_11.settings.element.find(qn("w:docVars")) is None
    reltypes = [r.reltype for r in doc_11.part.package.rels.values()]
    assert not any(t.endswith("/custom-properties") for t in reltypes)


# ---------------------------------------------------------------- 结果表


def test_result_values_match_calc(doc_11):
    rows = _rows(_table(doc_11, "测点编号"))
    assert len(rows) == 2 + 11 + 1
    # 房间取值写在每个房间的第一行：房间A 第 1 点、房间B 第 6 点、房间C 第 7 点
    hcho = [_cell_texts(rows[i])[3] for i in (2, 7, 8)]
    assert hcho == ["0.0191", "0.0182", "0.0185"]
    assert _cell_texts(rows[-1])[:4] == ["12", "室外", "/", "0.0019"]


def test_every_value_is_rounded_calc_result():
    project = _project()
    result = calc.calculate(project)
    doc = report.build_report(project, result, make_settings()).document
    rows = _rows(_table(doc, "测点编号"))
    firsts = {0: 2, 1: 7, 2: 8}
    for col, pr in enumerate(result.pollutants.values(), start=2):
        decimals = pr.pollutant.decimals
        for room_index, row in firsts.items():
            assert _cell_texts(rows[row])[col] == str(round_to(pr.room_values[room_index], decimals))
        if pr.outdoor_value is not None:
            assert _cell_texts(rows[-1])[col] == str(round_to(pr.outdoor_value, decimals))


def round_to(value, decimals):
    from reportgen.common.rounding import round_to as r

    return r(value, decimals)


def test_rows_merged_by_room(doc_11):
    rows = _rows(_table(doc_11, "测点编号"))
    merges = [_vmerge(rows[i].findall(qn("w:tc"))[2]) for i in range(2, 13)]
    assert merges == ["restart"] + ["continue"] * 4 + [None] + ["restart"] + ["continue"] * 4
    labels = [_cell_texts(rows[i])[:2] for i in (2, 3, 7)]
    assert labels == [["1", "房间A1号点"], ["2", "房间A2号点"], ["6", "房间B"]]
    for i in range(3, 7):  # 合并区下方的格子是空的
        assert _cell_texts(rows[i])[2:] == [""] * 7


def test_header_rows_repeat(doc_11):
    rows = _rows(_table(doc_11, "测点编号"))
    assert [r.find(qn("w:trPr") + "/" + qn("w:tblHeader")) is not None for r in rows[:3]] == [True, True, False]


def test_header_rows_kept_with_first_room(doc_11):
    """表头、标准行与第一个房间排在同一页：页末放不下时整体移到下一页，表头不会单独留在上一页末尾
    （用户 2026-12-07 反馈）。"""
    rows = _rows(_table(doc_11, "测点编号"))

    def kept(tr):
        return all(p.find(f"{qn('w:pPr')}/{qn('w:keepNext')}") is not None for p in tr.iter(qn("w:p")))

    assert kept(rows[0]) and kept(rows[1])  # 表头、标准行
    assert all(kept(rows[i]) for i in range(2, 6))  # 房间A 的 1～4 号点与下一行在同一页


def test_rows_follow_point_count():
    doc = _build(_project_17()).document
    rows = _rows(_table(doc, "测点编号"))
    assert len(rows) == 2 + 17 + 1
    merges = [_vmerge(rows[i].findall(qn("w:tc"))[2]) for i in range(13, 19)]
    assert merges == ["restart"] + ["continue"] * 5
    assert _cell_texts(rows[13])[:2] == ["12", "房间D1号点"]
    assert _cell_texts(rows[-1])[:2] == ["18", "室外"]


def test_fewer_points_than_template():
    project = _project()
    project.rooms = [project.rooms[1]]  # 只剩 1 个单点房间
    rows = _rows(_table(_build(project).document, "测点编号"))
    assert len(rows) == 2 + 1 + 1
    assert _cell_texts(rows[2])[:2] == ["1", "房间B"]
    assert _cell_texts(rows[3])[:2] == ["2", "室外"]


# ---------------------------------------------------------------- 工程类别


@pytest.mark.parametrize(
    "building_class, label, limits",
    [
        (BuildingClass.CLASS_I, "Ⅰ类", ["≤150", "≤0.07", "≤0.15", "≤0.06", "≤0.15", "≤0.20", "≤0.45"]),
        (BuildingClass.CLASS_II, "Ⅱ类", ["≤150", "≤0.08", "≤0.20", "≤0.09", "≤0.20", "≤0.20", "≤0.50"]),
    ],
)
def test_building_class(building_class, label, limits):
    project = _project()
    project.info.building_class = building_class
    doc = _build(project).document
    paragraphs = _body_paragraphs(doc)
    assert f"{label}民用建筑工程室内环境污染物浓度值" in paragraphs
    conclusion = _cell_texts(_rows(_table(doc, "*工程名称"))[10])[0]
    assert f"检测结果均符合{label}民用建筑工程室内环境污染物控制标准的要求" in conclusion
    other = "Ⅱ类" if label == "Ⅰ类" else "Ⅰ类"
    assert other not in _all_parts_text(doc)
    standard = _cell_texts(_rows(_table(doc, "测点编号"))[1])
    assert standard == ["标准", label] + limits


# ---------------------------------------------------------------- 抽样数量


def test_sampling_summary_selected_bands():
    project = make_project()
    bands = sampling_summary(project.rooms, ["lt50", "50-100", "500-1000"])
    assert [(b.label, b.rooms, b.points_per_room, b.points) for b in bands] == [
        ("＜50㎡", 1, (1,), 1),
        ("50～100㎡", 0, (), 0),
        ("500～1000㎡", 2, (5,), 10),
    ]


def test_sampling_summary_default_bands():
    rooms = [Room("甲", "lt50"), Room("乙", "100-500")]
    assert [(b.label, b.rooms) for b in sampling_summary(rooms)] == [("＜50㎡", 1), ("50～100㎡", 0), ("100～500㎡", 1)]


def test_sampling_summary_unselected_band_with_rooms():
    with pytest.raises(ValueError, match="未勾选面积档：500～1000㎡（房间“房间A”“房间C”）"):
        sampling_summary(make_project().rooms)  # 默认三档不含 500～1000㎡


def test_sampling_summary_large_rooms():
    rooms = [Room("甲", "ge1000", points_override=6), Room("乙", "ge1000", points_override=7)]
    (band,) = sampling_summary(rooms, ["ge1000"])
    assert (band.label, band.rooms, band.points_per_room, band.points) == ("≥1000㎡", 2, (6, 7), 13)


def test_sampling_table_matches_original_report(doc_11):
    rows = [_cell_texts(tr) for tr in _rows(_table(doc_11, "抽样数量"))]
    assert rows[1] == ["建筑面积", "＜50㎡", "50～100㎡", "500～1000㎡"]
    assert rows[2] == ["抽检自然间数", "1", "/", "2"]
    assert rows[3] == ["设置点数", "1", "/", "5"]
    assert rows[4] == ["小计点数", "1", "/", "10"]
    assert rows[6] == ["总点数", "12（含1个室外）"]


def test_sampling_table_17_points():
    rows = [_cell_texts(tr) for tr in _rows(_table(_build(_project_17()).document, "抽样数量"))]
    assert rows[1] == ["建筑面积", "＜50㎡", "50～100㎡", "500～1000㎡", "≥1000㎡"]
    assert rows[3] == ["设置点数", "1", "/", "5", "6"]
    assert rows[6] == ["总点数", "18（含1个室外）"]


def test_unselected_band_is_a_report_error():
    project = _project()
    project.sampling_bands = ["lt50", "50-100", "100-500"]
    with pytest.raises(ValidationError) as e:
        _build(project)
    assert e.value.errors == ["抽样数量表未勾选面积档：500～1000㎡（房间“房间A”“房间C”）"]


# ---------------------------------------------------------------- 封面工程名称


def test_cover_name_lines():
    assert report.split_cover_name("示例工程") == ["示例工程"]  # 一行放得下只有一行
    long = "示例市示例区示例街道示例小区二期工程3#、5#楼及地下车库室内装饰装修工程（第一标段）"
    lines = report.split_cover_name(long)
    assert "".join(lines) == long and len(lines) == 3
    assert all(line[0] not in "、，。）" for line in lines)  # 标点不放行首
    assert all(not (a[-1:].isdigit() and b[:1] == "#") for a, b in zip(lines, lines[1:]))  # 不拆开"3#""5#"
    assert report.split_cover_name("民用建筑工程室内环境空气污染物浓度检测") == ["民用建筑工程室内环境空气污染物浓度检测"]
    assert report.split_cover_name("示例" * 10 + "，例") == ["示例" * 9 + "示", "例，例"]  # "，"不放行首


def test_cover_name_of_20_chars_stays_on_one_line():
    """一行最多 20 个汉字：20 个字（含全角括号）的工程名称不换行（用户 2026-12-07 反馈），21 个字才换行。"""
    twenty = "示例高原农产品全产业链项目一期（一标段）"
    assert len(twenty) == 20
    assert report.split_cover_name(twenty) == [twenty]
    assert report.split_cover_name(twenty + "示") == [twenty, "示"]
    # 20 个字的末尾（2800 + 20 × 280 = 8400 缇）离下划线右端还有余量，制表符不会被挤到下一行
    assert report._COVER_LINE_END - (report._COVER_VALUE_START + 20 * 280) >= 100


def _cover_fields(doc):
    """封面三栏的段落（含续行），直到 Logo 之前。"""
    out = []
    for p in doc.paragraphs:
        if p.text.startswith("工程名称："):
            out.append(p)
            continue
        if out and p._p.find(".//" + qn("w:drawing")) is not None:
            break
        if out and p.text.strip():
            out.append(p)
    return out


def _underlined_tab_runs(p):
    return [r for r in p.runs if r._r.find(qn("w:tab")) is not None and r.font.underline]


def _plain(p):
    return p.text.replace("\t", "")


def test_cover_underlines_aligned():
    """工程名称、委托单位、检测类别：标签起点相同、下划线画到同一右端；
    换行的栏值从下划线起点左对齐、续行与值起点对齐；一行放得下的栏值居中。"""
    project = _project()
    project.info.project_name = "示例" * 25  # 3 行
    fields = _cover_fields(_build(project).document)
    assert [_plain(p) for p in fields] == [
        "工程名称：" + "示例" * 10, "示例" * 10, "示例" * 5,  # 一行 20 个字
        "委托单位：示例委托单位", "检测类别：民用建筑工程室内环境空气污染物浓度检测",
    ]
    wrapped, centered = fields[:3], fields[3:]
    for p in fields:
        assert p.paragraph_format.first_line_indent.twips == 0
        assert p.paragraph_format.tab_stops[-1].position.twips == report._COVER_LINE_END
    for p in wrapped:  # 换行的栏：只有右端一个制表位，每行末尾一个带下划线的制表符
        assert [s.position.twips for s in p.paragraph_format.tab_stops] == [report._COVER_LINE_END]
        assert len(_underlined_tab_runs(p)) == 1
    assert not wrapped[0].runs[0].font.underline and wrapped[0].runs[1].font.underline  # 标签无下划线，值有
    assert wrapped[0].runs[1].text.rstrip("\t") == "示例" * 10  # 值前面没有空格
    assert {p.paragraph_format.left_indent.twips for p in wrapped[1:]} == {report._COVER_VALUE_START}
    for p in centered:  # 一行的栏：下划线正中一个居中制表位，值前后各一个带下划线的制表符
        stops = p.paragraph_format.tab_stops
        assert stops[0].position.twips == (report._COVER_VALUE_START + report._COVER_LINE_END) // 2
        assert stops[0].alignment == WD_TAB_ALIGNMENT.CENTER
        assert len(_underlined_tab_runs(p)) == 2
        assert not p.runs[0].font.underline and p.runs[1].text == "\t"
        assert p.runs[2].text.rstrip("\t") == _plain(p).split("：", 1)[1]
    labels = [p for p in fields if "：" in p.text]
    assert {p.paragraph_format.left_indent.twips for p in labels} == {report._COVER_LABEL_START}


def test_cover_short_name_has_one_underline_and_cover_height_kept():
    short_doc = _build(_project()).document
    fields = _cover_fields(short_doc)
    assert [_plain(p) for p in fields] == ["工程名称：示例工程", "委托单位：示例委托单位", "检测类别：民用建筑工程室内环境空气污染物浓度检测"]
    project = _project()
    project.info.project_name = "示例" * 25  # 多 2 行
    long_paragraphs = _body_paragraphs(_build(project).document)
    # 每多一行去掉 2 个空段落，封面总高度不变
    assert len(long_paragraphs) == len(_body_paragraphs(short_doc)) + 2 - 2 * report._COVER_BLANKS_PER_LINE


def test_cover_page_has_no_header_line():
    doc = _build(_project()).document
    for p in doc.sections[0].first_page_header.paragraphs:
        bottom = p._p.find(f"{qn('w:pPr')}/{qn('w:pBdr')}/{qn('w:bottom')}")
        assert bottom is not None and bottom.get(qn("w:val")) == "nil"
    for p in doc.sections[-1].header.paragraphs:  # 正文的页眉保留（样式自带的下边框）
        assert p._p.find(f"{qn('w:pPr')}/{qn('w:pBdr')}") is None


# ---------------------------------------------------------------- 模拟项目


def test_simulated_project(tmp_path):
    project = _project(simulated=True)
    output = report.write_report(project, calc.calculate(project), make_settings(), tmp_path)
    assert output.path.name == "MN-SN2026-001.docx"  # 文件名就是报告编号
    doc = docx.Document(str(output.path))
    text = _all_parts_text(doc)
    assert "报告编号：MN-SN2026-001" in text
    for header in (doc.sections[-1].header, doc.sections[0].first_page_header):
        shapes = header._element.iter("{urn:schemas-microsoft-com:vml}shape")
        strings = [t.get("string") for shape in shapes for t in shape.iter("{urn:schemas-microsoft-com:vml}textpath")]
        assert strings == ["模拟数据·仅供培训"]
    assert doc.core_properties.title == "MN-SN2026-001 检验检测报告"


def test_real_project_has_no_watermark(doc_11):
    for header in (doc_11.sections[-1].header, doc_11.sections[0].first_page_header):
        assert not list(header._element.iter("{urn:schemas-microsoft-com:vml}textpath"))


# ---------------------------------------------------------------- 超标警告


def test_no_warning_for_sample(out_11):
    assert out_11.warnings == []


def test_exceedance_is_warned_but_conclusion_unchanged():
    project = _project()
    project.rooms[1].readings["formaldehyde"] = [D("0.5")]  # 房间B 甲醛明显超标
    output = _build(project)
    assert len(output.warnings) == 1
    assert output.warnings[0].startswith("甲醛：房间“房间B”检测值 ")
    assert "超过Ⅱ类限值 ≤0.08 mg/m³" in output.warnings[0]
    conclusion = _cell_texts(_rows(_table(output.document, "*工程名称"))[10])[0]
    assert "检测结果均符合Ⅱ类" in conclusion


def test_exceedance_uses_full_value():
    """修约后等于限值、全精度值超过限值时也提示（GB/T 8170 全数值比较法），并给出未修约值。"""
    project = _project()
    result = calc.calculate(project)
    tvoc = result.pollutants["tvoc"]
    tvoc.room_values[0] = D("0.5004")
    warnings = calc.exceedances(project, result)
    assert warnings == ["TVOC：房间“房间A”检测值 0.500（未修约值 0.500400） mg/m³，超过Ⅱ类限值 ≤0.50 mg/m³"]


# ---------------------------------------------------------------- 本机设置、Logo


def test_missing_settings_are_reported():
    with pytest.raises(ValidationError) as e:
        _build(_project(), Settings(company="示例检测公司"))
    errors = e.value.errors
    assert "本机设置未填写公司地址" in errors
    assert "本机设置未填写传真" in errors
    assert "本机设置未填写双气路恒流大气采样仪编号" in errors
    assert "本机设置未填写公司名称" not in errors


def test_missing_project_serial_is_reported():
    project = _project()
    project.params["radon"].instrument = Instrument()
    with pytest.raises(ValidationError) as e:
        _build(project)
    assert e.value.errors == ["仪器参数未填写测氡仪编号"]


def test_logo_not_configured_keeps_placeholder(out_11, doc_11):
    assert out_11.notices == [
        "本机设置未配置封面 Logo，报告中保留灰色占位图",
        "本机设置未配置页眉 Logo，报告中保留灰色占位图",
    ]


def _image_blobs(part):
    blips = list(part.element.iter(qn("a:blip")))
    return [part.related_parts[b.get(qn("r:embed"))].blob for b in blips]


def _logo_frames(part):
    """[(cx, cy, 段前, 段后)]，单位 EMU。"""
    frames = []
    for inline in part.element.iter(qn("wp:inline")):
        extent = inline.find(qn("wp:extent"))
        pf = docx.text.paragraph.Paragraph(next(inline.iterancestors(qn("w:p"))), None).paragraph_format
        frames.append((int(extent.get("cx")), int(extent.get("cy")), pf.space_before or 0, pf.space_after or 0))
    return frames


def test_logos_replaced(tmp_path):
    template = docx.Document(str(report.TEMPLATE))
    (cover_w, cover_h, _, _), = _logo_frames(template.part)
    (header_w, header_h, _, _), = _logo_frames(template.sections[0].header.part)
    # 与模板图片框同比例的 Logo：铺满原框，不加段前段后
    cover = fake_png(tmp_path / "cover.png", width=round(cover_w / 36000), height=round(cover_h / 36000), rgb=(0, 0, 255))
    header = fake_png(tmp_path / "header.png", width=round(header_w / 36000), height=round(header_h / 36000), rgb=(255, 0, 0))
    settings = make_settings(cover_logo="cover.png", header_logo=str(header))  # 相对路径相对于 data 目录
    output = _build(_project(), settings, data_root=tmp_path)
    doc = output.document
    assert output.notices == []
    assert _image_blobs(doc.part) == [cover.read_bytes()]
    assert _image_blobs(doc.sections[-1].header.part) == [header.read_bytes()]
    (w, h, before, after), = _logo_frames(doc.part)
    assert abs(w - cover_w) <= cover_w * 0.01 and abs(h - cover_h) <= cover_h * 0.01
    assert not list(doc.part.element.iter(qn("a:srcRect")))  # 不沿用占位图的裁剪


@pytest.mark.parametrize("width, height", [(100, 100), (1000, 10)])  # 比原框窄（方形）、比原框扁
def test_logo_keeps_ratio_within_frame(tmp_path, width, height):
    template = docx.Document(str(report.TEMPLATE))
    (box_w, box_h, _, _), = _logo_frames(template.part)
    fake_png(tmp_path / "cover.png", width=width, height=height)
    doc = _build(_project(), make_settings(cover_logo="cover.png"), data_root=tmp_path).document
    (w, h, before, after), = _logo_frames(doc.part)
    assert w <= box_w and h <= box_h  # 不超过原框
    assert max(w / box_w, h / box_h) == pytest.approx(1, abs=1e-3)  # 一边贴满原框
    assert w / h == pytest.approx(width / height, rel=1e-3)  # 原比例
    assert h + before + after == pytest.approx(box_h, abs=635 * 2)  # 原框高度不变（段距按缇保存，误差不到 2 缇），下面的内容不挪位


def test_missing_logo_file_is_an_error(tmp_path):
    with pytest.raises(ValidationError) as e:
        _build(_project(), make_settings(cover_logo="nope.png"), data_root=tmp_path)
    assert e.value.errors[0].startswith("封面 Logo图片不存在")


def test_settings_round_trip(tmp_path):
    settings = make_settings(cover_logo="logo.png")
    save_settings(settings, tmp_path)
    loaded = load_settings(tmp_path)
    assert loaded == settings
    assert report.report_instruments(loaded) == {"sampler": "CY-01", "balance": "TP-02", "barometer": "QY-03"}
    assert loaded.logo_path("cover_logo", tmp_path) == tmp_path / "logo.png"
    assert loaded.logo_path("header_logo", tmp_path) is None


def test_report_problems_without_building_document(tmp_path):
    """预览页用：不生成文档，列出与 build_report 相同的错误和提示。"""
    project = _project()
    project.params["radon"].instrument = Instrument()
    errors, notices = report.report_problems(project, Settings(company="示例检测公司"), tmp_path)
    assert "仪器参数未填写测氡仪编号" in errors
    assert "本机设置未填写公司地址" in errors
    assert notices == [
        "本机设置未配置封面 Logo，报告中保留灰色占位图",
        "本机设置未配置页眉 Logo，报告中保留灰色占位图",
    ]
    errors, _ = report.report_problems(_project(), make_settings(cover_logo="nope.png"), tmp_path)
    assert errors[0].startswith("封面 Logo图片不存在")
    assert report.report_problems(_project(), make_settings(), tmp_path)[0] == []


def test_statement_and_standards_text():
    """声明、检测依据（用户 2026-12-01 确定）：去掉 GB/T16129-1995；声明第 1、4、6 条；声明上方不空行。"""
    doc = _build(_project()).document
    paragraphs = doc.paragraphs
    texts = [p.text for p in paragraphs]
    assert "GB/T16129" not in _all_parts_text(doc)
    i = texts.index("声明")
    # 封面单独一节，“声明”从新的一节（新的一页）开始；前面没有空行
    assert paragraphs[i - 1]._p.find(f"{qn('w:pPr')}/{qn('w:sectPr')}") is not None and texts[i - 1].strip()
    assert texts[i + 1] == "1.本检验检测报告无我公司“检测机构资质专用章”、“检测专用章”及“骑缝章”无效；"
    assert texts[i + 4] == "4.未经本公司书面批准，不得部分复制检验检测报告（完整复制除外）；"
    assert texts[i + 6] == "6." + report.STATEMENT_6
    j = texts.index("三、检测依据")
    assert [t[:2] for t in texts[j + 1 : j + 5]] == ["1.", "2.", "3.", "4."]
    assert texts[j + 4] == "4. 设计图纸及相关技术资料。" and texts[j + 5] == "四、检测仪器"


def test_signature_block():
    """签字区：三条签名横线（带下划线的制表符），标签居中在各自横线下方；报告日期靠右。"""
    doc = _build(_project()).document
    paragraphs = doc.paragraphs
    i = next(k for k, p in enumerate(paragraphs) if p.text.startswith("签字："))
    sign, labels = paragraphs[i], paragraphs[i + 1]
    assert [s.position.twips for s in sign.paragraph_format.tab_stops] == [x for slot in report._SIGN_SLOTS for x in slot]
    assert [bool(r.font.underline) for r in sign.runs] == [False] + [False, True] * 3
    centers = [(a + b) // 2 for a, b in report._SIGN_SLOTS]
    assert [s.position.twips for s in labels.paragraph_format.tab_stops] == centers
    assert labels.text.split("\t")[1:] == list(report._SIGN_LABELS)
    date = next(p for p in paragraphs[i:] if p.text.startswith("报告日期："))
    jc = date._p.find(f"{qn('w:pPr')}/{qn('w:jc')}")
    assert jc is not None and jc.get(qn("w:val")) in ("right", "end")  # 靠右
