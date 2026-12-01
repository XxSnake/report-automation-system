"""读取仪器软件导出的结果汇总表、波形图：按表头找列、保留原写法、类别统一、校验、安全检查。"""

import io
import zipfile
from datetime import date
from decimal import Decimal as D

import pytest

from reportgen.report_types.pile_low_strain import readers
from reportgen.report_types.pile_low_strain.readers import FileFormatError, read_summary, read_waveforms
from reportgen.report_types.pile_low_strain.standards import Category, parse_category

from .factory import HEADERS, SUMMARY, WAVEFORMS, Row, sample_rows, summary_bytes, waveforms_bytes


def test_sample_summary():
    """脱敏样例：6 根桩，数值保留原写法（37.0 不变成 37），用 Decimal 读取。"""
    s = read_summary(SUMMARY.read_bytes())
    assert [p.pile_no for p in s.piles] == ["JZ1", "JZ2", "JZ3", "JZ4", "JZ5", "JZ6"]
    first = s.piles[0]
    assert first.length == D("37.0") and str(first.length) == "37.0"
    assert first.diameter == D("800") and first.wave_speed == D("3800") and first.strength == "C30"
    assert first.test_date == date(2026, 10, 13) and first.test_date_text == "2026-10-13"
    assert [p.category for p in s.piles] == [Category.I] * 5 + [Category.II]
    assert s.project_name == "示例工程"
    assert s.warnings == []
    assert s.dates == [date(2026, 10, 13)]


def test_sample_waveforms():
    """脱敏样例：6 张 EMF 图，每张在一个格子里；格子里“桩号:”的标注能读出来，供核对。"""
    w = read_waveforms(WAVEFORMS.read_bytes())
    assert len(w.blocks) == 6
    assert {b.content_type for b in w.blocks} == {"image/x-emf"}
    assert w.pile_numbers == ["JZ1", "JZ2", "JZ3", "JZ4", "JZ5", "JZ6"]


def test_column_order_and_header_spelling_do_not_matter():
    """按表头文字找列：列顺序变了、表头换了常见写法也能读。"""
    order = ("桩号", "类别", "波速(m/s)", "序号", "桩身完整性", "测试日期", "强度", "桩径(mm)", "桩长(m)")
    content = summary_bytes(sample_rows(), order, rename={"类别": "完整性类别", "测试日期": "检测日期", "强度": "强度等级"})
    s = read_summary(content)
    assert [(p.pile_no, p.category, str(p.length), str(p.diameter)) for p in s.piles][-1] == ("JZ6", Category.II, "37.0", "800")


def test_missing_column_is_reported():
    with pytest.raises(FileFormatError) as e:
        read_summary(summary_bytes(sample_rows(), tuple(h for h in HEADERS if h != "桩长(m)")))
    assert e.value.errors == ["结果汇总表缺少“桩长”列"]


@pytest.mark.parametrize("text, expected", [
    ("Ⅰ", Category.I), ("Ⅱ类", Category.II), ("III", Category.III), ("IV类桩", Category.IV),
    ("I", Category.I), ("ii", Category.II), ("1", Category.I), ("4", Category.IV), ("Ⅳ", Category.IV), (" Ⅲ ", Category.III),
])
def test_category_spellings(text, expected):
    """类别统一为Ⅰ～Ⅳ：罗马数字、字母、数字写法都认。"""
    assert parse_category(text) is expected


@pytest.mark.parametrize("text", ["V", "5", "A", "", "Ⅰ-Ⅱ"])
def test_unknown_category_is_an_error(text):
    with pytest.raises(ValueError):
        parse_category(text)


def test_letter_categories_in_file():
    rows = [Row("A1", category="I"), Row("A2", category="II", integrity="桩身有轻微缺陷"),
            Row("A3", category="III", integrity="桩身有明显缺陷"), Row("A4", category="IV", integrity="桩身存在严重缺陷")]
    s = read_summary(summary_bytes(rows))
    assert [p.category.value for p in s.piles] == ["Ⅰ", "Ⅱ", "Ⅲ", "Ⅳ"]
    assert s.warnings == []


def test_row_errors_name_row_and_column():
    rows = [Row("A1", length="3a"), Row("A2", category="Ⅴ"), Row("A3", test_date="10月13日"), Row("", diameter="800")]
    with pytest.raises(FileFormatError) as e:
        read_summary(summary_bytes(rows))
    errors = e.value.errors
    assert "第 1 行（桩号 A1）桩长“3a”不是数字" in errors
    assert any(m.startswith("第 2 行（桩号 A2）类别“Ⅴ”无法识别") for m in errors)
    assert any(m.startswith("第 3 行（桩号 A3）测试日期“10月13日”无法识别") for m in errors)
    assert "第 4 行没有桩号" in errors


def test_duplicate_pile_numbers_are_an_error():
    with pytest.raises(FileFormatError) as e:
        read_summary(summary_bytes([Row("A1"), Row("A2"), Row("A1")]))
    assert e.value.errors == ["桩号重复：A1"]


def test_integrity_mismatch_and_sequence_gap_are_warnings():
    """完整性与类别不一致、序号不连续：只提示，以文件为准。"""
    rows = [Row("A1", seq="1"), Row("A2", seq="3", integrity="桩身完整", category="Ⅱ")]
    s = read_summary(summary_bytes(rows))
    assert len(s.piles) == 2 and s.piles[1].integrity == "桩身完整"
    assert any("桩身完整性“桩身完整”与类别“Ⅱ”不对应" in w for w in s.warnings)
    assert any(w.startswith("序号不连续（1、3）") for w in s.warnings)


def test_date_spellings():
    rows = [Row("A1", test_date="2026.10.13"), Row("A2", test_date="2026/10/14"), Row("A3", test_date="2026年10月15日")]
    s = read_summary(summary_bytes(rows))
    assert s.dates == [date(2026, 10, 13), date(2026, 10, 14), date(2026, 10, 15)]
    assert s.piles[2].test_date_text == "2026年10月15日"  # 结果表照抄原写法


def test_waveforms_multi_page_order():
    labels = [f"P{i}" for i in range(1, 13)]
    w = read_waveforms(waveforms_bytes(labels))
    assert w.pile_numbers == labels  # 跨页（3 个表格）仍按文件顺序


def _zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def test_rejects_non_docx_files():
    """上传的文件只当数据读取：旧版 .doc、带宏的 .docm、不是 Word 的文件都拒绝。"""
    with pytest.raises(FileFormatError, match="旧版 .doc"):
        read_summary(b"\xd0\xcf\x11\xe0" + b"\0" * 100)
    with pytest.raises(FileFormatError, match="不是 .docx"):
        read_summary(b"hello")
    with pytest.raises(FileFormatError, match="空的"):
        read_waveforms(b"")
    docm = _zip({"[Content_Types].xml": b'<Types><Override ContentType="application/vnd.ms-word.document.macroEnabled.main+xml"/></Types>',
                 "word/vbaProject.bin": b"x"})
    with pytest.raises(FileFormatError, match="带宏"):
        read_summary(docm)
    xlsx = _zip({"[Content_Types].xml": b"<Types/>", "xl/workbook.xml": b"<x/>"})
    with pytest.raises(FileFormatError, match="不是 Word 文档"):
        read_summary(xlsx)


def test_rejects_oversized_files(monkeypatch):
    monkeypatch.setattr(readers, "MAX_UPLOAD_BYTES", 1000)
    with pytest.raises(FileFormatError, match="超过"):
        read_summary(SUMMARY.read_bytes())


def test_summary_file_given_as_waveforms():
    """把汇总表当成波形图上传：没有图片，报错。"""
    with pytest.raises(FileFormatError, match="没有图片"):
        read_waveforms(SUMMARY.read_bytes())
    with pytest.raises(FileFormatError, match="没有找到桩数据表"):
        read_summary(WAVEFORMS.read_bytes())
