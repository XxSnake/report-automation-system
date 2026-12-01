"""室内空气检测：输出检验检测报告（Word）。

版式依据 `assets/report_reference.docx`（现行报告的脱敏副本，indoor-air.md §7.1）：直接以它为模板，
替换 {{占位符}}，按项目重建抽样数量表和结果表，再做几处固定修正。原始记录表（Excel）在 `render.py`。

- 只填数、不计算（design.md §7）：数字全部来自 `calc.calculate`，按各检测项目的保留位数用
  `round_to`（GB/T 8170）修约后写入；抽样数量来自 `sampling.sampling_summary`，限值来自 `standards`。
- 占位符可能跨多个 run，替换时整段拼接后再写回，保留第一个 run 的格式；输出中不得残留 "{{"。
- 公司信息（名称、地址、邮编、电话、传真、Logo）和项目数据里没有的仪器编号来自本机设置（不入库）。
  缺少时报错（`models.ValidationError`，逐条中文提示）；Logo 未配置时保留模板占位图，只给提示。
- 结论固定为"符合"（indoor-air.md §4）；按限值核对的超标项作为警告返回给调用方，不改写结论。
- 模拟项目：页眉中加斜向文字水印"模拟数据·仅供培训"（每页都打印），报告编号加 MN- 前缀。
"""

from __future__ import annotations

import copy
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

import docx
from docx.document import Document
from docx.image.exceptions import UnrecognizedImageError
from docx.oxml import parse_xml
from docx.oxml.ns import qn
from docx.parts.hdrftr import FooterPart, HeaderPart
from docx.shared import Emu, Twips
from docx.text.paragraph import Paragraph
from lxml import etree

from reportgen.common.rounding import round_to
from reportgen.common.settings import LOGO_FIELDS, Settings
from reportgen.common.storage import DEFAULT_DATA_DIR

from .calc import ProjectResult, exceedances
from .models import REPORT_TYPE, IndoorAirProject, ValidationError, default_params
from .render import WATERMARK_TEXT
from .sampling import BandCount, sampling_summary
from .standards import POLLUTANTS, BuildingClass

TEMPLATE = Path(__file__).parent / "assets" / "report_reference.docx"

# 项目数据里没有、长期固定的仪器编号，放在本机设置 report_types.indoor_air.report_instruments 中
REPORT_INSTRUMENTS: tuple[tuple[str, str], ...] = (
    ("sampler", "双气路恒流大气采样仪"),
    ("balance", "电子分析天平"),
    ("barometer", "空盒气压表"),
)
# 取自项目参数的仪器编号：(占位符, 仪器名称, 检测项目, 取 instrument 还是 desorber)
_PROJECT_INSTRUMENTS: tuple[tuple[str, str, tuple[str, ...], str], ...] = (
    ("serial_gc", "气相色谱仪", ("benzene", "toluene", "xylene", "tvoc"), "instrument"),
    ("serial_desorber", "全自动热解析仪", ("benzene", "toluene", "xylene", "tvoc"), "desorber"),
    ("serial_spectro", "可见分光光度计", ("formaldehyde", "ammonia"), "instrument"),
    ("serial_radon", "测氡仪", ("radon",), "instrument"),
)

# 封面"工程名称"两行下划线：名称从"工程名称："之后开始（距版心左边 1396 + 5 字 × 280 缇），
# 下划线用带下划线的制表符画到固定位置（与"检测类别"一行的下划线右端对齐）
_COVER_NAME_START = 1396 + 1400  # 缇
_COVER_NAME_TAB = 8180  # 缇
_COVER_CHAR_TWIPS = 280  # 四号字（14 磅）一个汉字宽
_COVER_LINE_EM = (_COVER_NAME_TAB - _COVER_NAME_START) / _COVER_CHAR_TWIPS - 0.7  # 每行可容纳的汉字数，留一点余量
_COVER_MIN_LINES = 2  # 模板为两行；名称更长时增加行，并去掉封面下方同样高度的空行
_COVER_BLANKS_PER_LINE = 2  # 一行名称（14 磅、1.5 倍行距）约等于 2 个空段落（10.5 磅）

W_P, W_R, W_T, W_TC, W_TR, W_TBL = (qn(f"w:{t}") for t in ("p", "r", "t", "tc", "tr", "tbl"))


# ---------------------------------------------------------------- 对外接口


@dataclass
class ReportOutput:
    document: Document
    warnings: list[str] = field(default_factory=list)  # 超标项（结论仍为"符合"），界面上提示检测人员核查
    notices: list[str] = field(default_factory=list)  # 其他提示，如 Logo 未配置
    path: Path | None = None  # write_report 保存的文件


def report_filename(project: IndoorAirProject) -> str:
    """输出文件名：报告编号（模拟项目带 MN- 前缀）+ 检验检测报告。"""
    stem = project.output_report_no if project.info.report_no else project.id
    return re.sub(r'[\\/:*?"<>|]', "_", stem) + "_检验检测报告.docx"


def report_instruments(settings: Settings) -> dict[str, str]:
    """本机设置中的固定仪器编号：{"sampler": ..., "balance": ..., "barometer": ...}。"""
    return dict(settings.report_types.get(REPORT_TYPE, {}).get("report_instruments", {}))


def set_report_instruments(settings: Settings, **serials: str) -> None:
    """设置固定仪器编号（之后用 `save_settings` 写入文件），如 set_report_instruments(s, sampler="A-01")。"""
    unknown = set(serials) - {key for key, _ in REPORT_INSTRUMENTS}
    if unknown:
        raise ValueError(f"未知的仪器：{'、'.join(sorted(unknown))}")
    settings.section(REPORT_TYPE).setdefault("report_instruments", {}).update(serials)


def setup_problems(settings: Settings, data_root: Path | str = DEFAULT_DATA_DIR) -> list[str]:
    """本机设置还缺哪些长期固定的信息（项目列表页的首次使用提示）：公司信息、固定仪器编号、
    各检测项目的仪器编号、Logo。全部填好后为空列表。"""
    problems = list(settings.missing_company_fields())
    fixed = report_instruments(settings)
    problems += [f"{name}编号" for key, name in REPORT_INSTRUMENTS if not fixed.get(key, "").strip()]
    params = default_params(settings)
    for _, name, keys, attr in _PROJECT_INSTRUMENTS:
        if not any(getattr(params[key], attr).serial.strip() for key in keys):
            problems.append(f"{name}编号")
    for name, label in LOGO_FIELDS:
        path = settings.logo_path(name, data_root)
        if path is None or not path.is_file():
            problems.append(label)
    return problems


def report_problems(
    project: IndoorAirProject, settings: Settings, data_root: Path | str = DEFAULT_DATA_DIR
) -> tuple[list[str], list[str]]:
    """输出报告前的检查（不生成文档）：(错误, 提示)。

    错误为输出报告必需而缺少的公司信息、项目信息、仪器编号，Logo 文件不存在等（与 `build_report` 报的相同）；
    提示为 Logo 未配置等不影响输出的问题。录入数据本身的校验见 `models.validate`。界面的"预览与导出"页用。
    """
    errors: list[str] = []
    notices: list[str] = []
    try:
        _placeholders(project, settings)
    except ValidationError as e:
        errors += e.errors
    try:
        notices += _logos(settings, data_root)[1]
    except ValidationError as e:
        errors += e.errors
    return errors, notices


def build_report(
    project: IndoorAirProject,
    result: ProjectResult,
    settings: Settings,
    data_root: Path | str = DEFAULT_DATA_DIR,
    template: Path | str = TEMPLATE,
) -> ReportOutput:
    """生成检验检测报告。`result` 为 `calc.calculate(project)` 的结果；Logo 的相对路径相对于 data_root。

    公司信息、项目信息、仪器编号缺少时抛出 `models.ValidationError`（逐条中文提示）。
    """
    if len(result.points) != len(project.sample_points()):
        raise ValueError("计算结果与项目的测点不一致，请重新计算")
    values = _placeholders(project, settings)  # 缺少信息时报错
    logos, notices = _logos(settings, data_root)
    try:
        summary = sampling_summary(project.rooms, project.sampling_bands)
    except ValueError as e:
        raise ValidationError([str(e)]) from None
    building_class = project.info.building_class

    doc = docx.Document(str(template))
    body = doc.element.body
    _fill_cover_name(body, project.info.project_name)
    _fix_template(body, building_class)
    _fill_sampling_table(_table_starting_with(body, "抽样数量"), summary, len(result.points))
    _fill_result_table(_table_starting_with(body, "测点编号"), project, result)

    parts = _story_parts(doc)
    for part in parts:
        for p in list(part.element.iter(W_P)):
            _replace_placeholders(p, values)
    header = doc.sections[0].header.part
    _use_numpages(header.element)
    for key, path in logos.items():
        _replace_logo(doc.part if key == "cover_logo" else header, path)
    if project.simulated:
        for i, hdr in enumerate((doc.sections[0].header, doc.sections[0].first_page_header)):
            _add_watermark(hdr.part.element, shape_id=i + 1)
    _clean_metadata(doc, project)

    for part in parts:
        leftover = re.search(r"\{\{\s*\w*\s*\}?\}?", _all_text(part.element))
        if leftover:
            raise RuntimeError(f"报告中残留占位符 {leftover.group(0)}（{part.partname}）")
    return ReportOutput(doc, warnings=exceedances(project, result), notices=notices)


def write_report(
    project: IndoorAirProject,
    result: ProjectResult,
    settings: Settings,
    out_dir: Path | str,
    data_root: Path | str = DEFAULT_DATA_DIR,
) -> ReportOutput:
    """生成并保存到 out_dir（建议用不入库的 output/），返回值的 path 为文件路径。"""
    output = build_report(project, result, settings, data_root)
    path = Path(out_dir) / report_filename(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    output.document.save(str(path))
    output.path = path
    return output


# ---------------------------------------------------------------- 占位符的值


def fmt_date(d: date) -> str:
    """报告中的日期写法：2026年8月4日（不补零）。"""
    return f"{d.year}年{d.month}月{d.day}日"


def _placeholders(project: IndoorAirProject, settings: Settings) -> dict[str, str]:
    errors = [f"本机设置未填写{label}" for label in settings.missing_company_fields()]
    info = project.info
    for label, value in (
        ("报告编号", info.report_no),
        ("工程名称", info.project_name),
        ("工程地址", info.project_address),
        ("委托单位", info.client),
    ):
        if not value.strip():
            errors.append(f"项目信息未填写{label}")
    inspectors = [name.strip() for name in info.inspectors if name.strip()]
    if not inspectors:
        errors.append("项目信息未填写检测人员")
    for label, value in (("检测日期", info.test_date), ("报告日期", info.report_date)):
        if value is None:
            errors.append(f"项目信息未填写{label}")
    if info.building_class is None:
        errors.append("未选择工程类别（Ⅰ类/Ⅱ类）")

    serials: dict[str, str] = {}
    fixed = report_instruments(settings)
    for key, name in REPORT_INSTRUMENTS:
        serials[f"serial_{key}"] = fixed.get(key, "").strip()
        if not serials[f"serial_{key}"]:
            errors.append(f"本机设置未填写{name}编号")
    for placeholder, name, keys, attr in _PROJECT_INSTRUMENTS:
        found = []  # 几个检测项目的仪器编号不同时都列出
        for key in keys:
            serial = getattr(project.params[key], attr).serial.strip()
            if serial and serial not in found:
                found.append(serial)
        serials[placeholder] = "、".join(found)
        if not found:
            errors.append(f"仪器参数未填写{name}编号")
    if errors:
        raise ValidationError(errors)

    participants = {role: (getattr(info.participants, attr).strip() or "/") for role, attr in (
        ("builder", "owner"),
        ("designer", "designer"),
        ("supervisor", "supervisor"),
        ("constructor", "contractor"),
    )}
    return {
        "company": settings.company,
        "company_address": settings.company_address,
        "company_address_short": settings.company_address_short,
        "company_postcode": settings.company_postcode,
        "company_phone": settings.company_phone,
        "company_fax": settings.company_fax,
        "report_no": project.output_report_no,
        "project_name": info.project_name,
        "project_address": info.project_address,
        "client": info.client,
        **participants,
        "inspectors": "、".join(inspectors),
        "test_date": fmt_date(info.test_date),
        "report_date": fmt_date(info.report_date),
        **serials,
    }


def _logos(settings: Settings, data_root: Path | str) -> tuple[dict[str, Path], list[str]]:
    """已配置的 Logo 文件；未配置时给出提示，配置了但文件不存在时报错。"""
    logos: dict[str, Path] = {}
    notices: list[str] = []
    errors: list[str] = []
    for name, label in (("cover_logo", "封面 Logo"), ("header_logo", "页眉 Logo")):
        path = settings.logo_path(name, data_root)
        if path is None:
            notices.append(f"本机设置未配置{label}，报告中保留灰色占位图")
        elif not path.is_file():
            errors.append(f"{label}图片不存在：{path}")
        else:
            logos[name] = path
    if errors:
        raise ValidationError(errors)
    return logos, notices


# ---------------------------------------------------------------- 文本替换（保留格式，可跨 run）


def _own_texts(p: etree._Element) -> list[etree._Element]:
    """段落自己的 w:t（不含文本框里嵌套段落的文字）。"""
    return [t for t in p.iter(W_T) if next(t.iterancestors(W_P)) is p]


def _set_t(t: etree._Element, text: str) -> None:
    t.text = text
    t.set(qn("xml:space"), "preserve")


def _sub(p: etree._Element, pattern: re.Pattern, repl) -> int:
    """在段落中按正则替换（匹配可以跨多个 run），替换文字放在匹配开头所在的 run 中。返回替换次数。"""
    ts = _own_texts(p)
    texts = [t.text or "" for t in ts]
    starts, pos = [], 0
    for text in texts:
        starts.append(pos)
        pos += len(text)
    matches = list(pattern.finditer("".join(texts)))
    for m in reversed(matches):
        s, e = m.span()
        i = max(k for k in range(len(ts)) if starts[k] <= s and (starts[k] < e or s == e))
        j = max(k for k in range(len(ts)) if starts[k] < e) if e > s else i
        new = repl(m)
        if i == j:
            texts[i] = texts[i][: s - starts[i]] + new + texts[i][e - starts[i] :]
        else:
            texts[i] = texts[i][: s - starts[i]] + new
            for k in range(i + 1, j):
                texts[k] = ""
            texts[j] = texts[j][e - starts[j] :]
    if matches:
        for t, text in zip(ts, texts):
            if text != (t.text or ""):
                _set_t(t, text)
    return len(matches)


_PLACEHOLDER = re.compile(r"\{\{\s*(\w+)\s*\}\}")


def _replace_placeholders(p: etree._Element, values: dict[str, str]) -> None:
    def repl(m: re.Match) -> str:
        if m.group(1) not in values:
            raise RuntimeError(f"报告模板中有未知的占位符 {m.group(0)}")
        return values[m.group(1)]

    _sub(p, _PLACEHOLDER, repl)


def _replace_literal(p: etree._Element, old: str, new: str) -> int:
    return _sub(p, re.compile(re.escape(old)), lambda m: new)


def _text(el: etree._Element) -> str:
    return "".join(t.text or "" for t in el.iter(W_T))


def _all_text(el: etree._Element) -> str:
    return "".join(t.text or "" for t in el.iter(W_T, qn("w:instrText")))


def _story_parts(doc: Document) -> list:
    """正文、页眉、页脚。"""
    return [doc.part] + [p for p in doc.part.package.iter_parts() if isinstance(p, (HeaderPart, FooterPart))]


def _paragraph(body: etree._Element, predicate, what: str) -> etree._Element:
    for p in body.iter(W_P):
        if predicate(_text(p)):
            return p
    raise RuntimeError(f"报告模板与预期不符：找不到{what}")


# ---------------------------------------------------------------- 模板中的固定修正


def _fix_template(body: etree._Element, building_class: BuildingClass) -> None:
    label = building_class.label  # "Ⅰ类" / "Ⅱ类"
    replacements = [
        # 结论、结果表标题中的工程类别（模板写死为Ⅱ类）；结果表"标准"行在 _fill_result_table 中处理
        (lambda t: "检测结果均符合" in t, "Ⅱ类", label, "结论"),
        (lambda t: t.strip() == "Ⅱ类民用建筑工程室内环境污染物浓度值", "Ⅱ类", label, "结果表标题"),
        # 原报告的已知问题（indoor-air.md §5）
        (lambda t: "靛粉蓝" in t, "靛粉蓝", "靛酚蓝", "氨的检测方法"),
        (lambda t: t.strip() == "（此页以下正文）", "（此页以下正文）", "（此页以下无正文）", "末页结束语"),
    ]
    for predicate, old, new, what in replacements:
        p = _paragraph(body, predicate, what)
        if not _replace_literal(p, old, new):
            raise RuntimeError(f"报告模板与预期不符：{what}中没有“{old}”")

    # 结果表标题与表格在同一页
    title = _paragraph(body, lambda t: t.strip().endswith("民用建筑工程室内环境污染物浓度值"), "结果表标题")
    Paragraph(title, None).paragraph_format.keep_with_next = True

    # 第 2 页原来靠封面末尾的空段落把"声明"挤到下一页，封面高度一变（工程名称多一行）就会错位：
    # 改为紧挨"声明"的空段落段前分页（模板排版时这个空段落正好落在第 2 页顶部），去掉其余空段落
    statement = _paragraph(body, lambda t: t.strip() == "声明", "“声明”标题")
    spacer = statement.getprevious()
    if spacer is None or spacer.tag != W_P or not _is_blank(spacer):
        raise RuntimeError("报告模板与预期不符：“声明”前面没有空段落")
    prev = spacer.getprevious()
    while prev is not None and prev.tag == W_P and _is_blank(prev):
        body.remove(prev)
        prev = spacer.getprevious()
    Paragraph(spacer, None).paragraph_format.page_break_before = True

    # 第 5 页原来靠空段落把"检测方法及抽样数量"挤到下一页，工程概况变长时会错位；改为段前分页
    heading = _paragraph(body, lambda t: t.strip() == "检测方法及抽样数量", "“检测方法及抽样数量”标题")
    prev = heading.getprevious()
    while prev is not None and prev.tag == W_P and _is_blank(prev):
        body.remove(prev)
        prev = heading.getprevious()
    Paragraph(heading, None).paragraph_format.page_break_before = True


def _is_blank(p: etree._Element) -> bool:
    """没有文字、图片、分页符、分节符的空段落。"""
    if _text(p).strip():
        return False
    return not any(p.iter(qn("w:drawing"), qn("w:pict"), qn("w:br"), qn("w:sectPr")))


# ---------------------------------------------------------------- 封面工程名称


def _em_width(text: str) -> float:
    """按汉字宽度计的文字宽度：全角字符 1，半角字符 0.5。"""
    return sum(1 if unicodedata.east_asian_width(c) in "WF" else 0.5 for c in text)


_ASCII_WORD = re.compile(r"[0-9A-Za-z#\-.]")


def split_cover_name(name: str, capacity: float = _COVER_LINE_EM) -> list[str]:
    """把工程名称按行宽分行，至少两行（短名称第二行为空）。"""
    lines, line = [], ""
    for c in name.strip():
        if line and _em_width(line + c) > capacity:
            # 不在字母、数字、"#"连写的中间断行（如"3#楼"），整段移到下一行
            keep = len(line)
            if _ASCII_WORD.fullmatch(c):
                while keep and _ASCII_WORD.fullmatch(line[keep - 1]):
                    keep -= 1
            if keep == 0:
                keep = len(line)
            lines.append(line[:keep])
            line = line[keep:]
        line += c
    lines.append(line)
    return lines + [""] * (_COVER_MIN_LINES - len(lines))


def _fill_cover_name(body: etree._Element, name: str) -> None:
    """封面"工程名称"：每行一段，带下划线的制表符把下划线画到固定位置；短名称时第二行为空下划线。"""
    first = _paragraph(body, lambda t: t.startswith("工程名称：{{project_name}}"), "封面工程名称")
    second = first.getnext()
    lines = split_cover_name(name)

    run = next(r for r in first.iter(W_R) if _text(r) == "{{project_name}}")
    _set_run_text_with_tab(run, lines[0])
    blank_run = next((r for r in second.iter(W_R) if _text(r) and not _text(r).strip()), None)
    if blank_run is None:
        raise RuntimeError("报告模板与预期不符：封面工程名称第二行不是空格下划线")
    for p in (first, second):
        Paragraph(p, None).paragraph_format.tab_stops.add_tab_stop(Twips(_COVER_NAME_TAB))

    prev = second
    for text in lines[2:]:  # 超过两行：复制第二行
        extra = copy.deepcopy(second)
        prev.addnext(extra)
        prev = extra
        extra_run = next(r for r in extra.iter(W_R) if _text(r) and not _text(r).strip())
        _set_run_text_with_tab(extra_run, text)
    _set_run_text_with_tab(blank_run, lines[1])

    # 每多一行，去掉"检测类别"与 Logo 之间相应的空段落，封面总高度不变（第 2 页"声明"的位置也不变）
    to_remove = (len(lines) - _COVER_MIN_LINES) * _COVER_BLANKS_PER_LINE
    category = _paragraph(body, lambda t: t.startswith("检测类别"), "封面检测类别")
    p = category.getnext()
    while to_remove and p is not None and p.tag == W_P and not any(p.iter(qn("w:drawing"))):
        nxt = p.getnext()
        if _is_blank(p) and not _text(p):
            body.remove(p)
            to_remove -= 1
        p = nxt


def _set_run_text_with_tab(run: etree._Element, text: str) -> None:
    for child in list(run):
        if child.tag != qn("w:rPr"):
            run.remove(child)
    t = etree.SubElement(run, W_T)
    _set_t(t, text)
    etree.SubElement(run, qn("w:tab"))


# ---------------------------------------------------------------- 表格


def _table_starting_with(body: etree._Element, prefix: str) -> etree._Element:
    for tbl in body.iter(W_TBL):
        first_cell = tbl.find(W_TR).find(W_TC)
        if _text(first_cell).strip().startswith(prefix):
            return tbl
    raise RuntimeError(f"报告模板与预期不符：找不到以“{prefix}”开头的表格")


def _cells(tr: etree._Element) -> list[etree._Element]:
    return tr.findall(W_TC)


def _set_cell_text(tc: etree._Element, text: str) -> None:
    """单元格只保留第一段、第一个 run（沿用其格式），写入文字。"""
    ps = tc.findall(W_P)
    for extra in ps[1:]:
        tc.remove(extra)
    p = ps[0]
    runs = [r for r in p.findall(W_R)]
    if not runs:
        run = etree.SubElement(p, W_R)
        mark = p.find(qn("w:pPr") + "/" + qn("w:rPr"))
        if mark is not None:
            run.append(copy.deepcopy(mark))
        runs = [run]
    for extra in runs[1:]:
        p.remove(extra)
    run = runs[0]
    for child in list(run):
        if child.tag != qn("w:rPr"):
            run.remove(child)
    if text:
        _set_t(etree.SubElement(run, W_T), text)


def _set_width(tc: etree._Element, twips: int, span: int | None = None) -> None:
    tc_pr = tc.find(qn("w:tcPr"))
    tc_pr.find(qn("w:tcW")).set(qn("w:w"), str(twips))
    grid_span = tc_pr.find(qn("w:gridSpan"))
    if span is not None and span > 1:
        if grid_span is None:
            grid_span = etree.Element(qn("w:gridSpan"))
            tc_pr.find(qn("w:tcW")).addnext(grid_span)
        grid_span.set(qn("w:val"), str(span))
    elif grid_span is not None:
        tc_pr.remove(grid_span)


def _vmerge(tc: etree._Element) -> str | None:
    """"restart"、"continue" 或 None（不合并）。"""
    vm = tc.find(qn("w:tcPr") + "/" + qn("w:vMerge"))
    if vm is None:
        return None
    return vm.get(qn("w:val")) or "continue"


def _set_row_props(tr: etree._Element, *, header: bool = False) -> None:
    """行不跨页断开；header=True 时为跨页重复的表头行。"""
    tr_pr = tr.find(qn("w:trPr"))
    if tr_pr is None:
        tr_pr = etree.Element(qn("w:trPr"))
        tr.insert(1 if tr.find(qn("w:tblPrEx")) is not None else 0, tr_pr)
    if tr_pr.find(qn("w:cantSplit")) is None:
        tr_pr.insert(0, etree.Element(qn("w:cantSplit")))  # 顺序：cantSplit 在 trHeight 之前
    if header and tr_pr.find(qn("w:tblHeader")) is None:
        height = tr_pr.find(qn("w:trHeight"))
        if height is not None:
            height.addnext(etree.Element(qn("w:tblHeader")))
        else:
            tr_pr.append(etree.Element(qn("w:tblHeader")))


def _number(value: Decimal, decimals: int) -> str:
    """修约后的数值文字（GB/T 8170），保留末尾 0；不出现"-0.000"。"""
    rounded = round_to(value, decimals)
    if rounded == 0:
        rounded = abs(rounded)
    return format(rounded, "f")


def _fill_result_table(tbl: etree._Element, project: IndoorAirProject, result: ProjectResult) -> None:
    """结果表：表头、标准行、每个测点一行（数值按房间纵向合并）、室外行。跨页时重复表头和标准行。"""
    rows = tbl.findall(W_TR)
    header, standard, data_rows = rows[0], rows[1], rows[2:]
    if len(_cells(header)) != 2 + len(POLLUTANTS):
        raise RuntimeError("报告模板与预期不符：结果表列数不对")
    proto_restart = next(r for r in data_rows if _vmerge(_cells(r)[2]) == "restart")
    proto_continue = next(r for r in data_rows if _vmerge(_cells(r)[2]) == "continue")
    proto_single = next(r for r in data_rows[:-1] if _vmerge(_cells(r)[2]) is None)
    proto_outdoor = data_rows[-1]
    if _text(_cells(proto_outdoor)[1]).strip() != "室外":
        raise RuntimeError("报告模板与预期不符：结果表最后一行不是室外")

    # 标准行：工程类别和限值
    building_class = project.info.building_class
    std_cells = _cells(standard)
    _set_cell_text(std_cells[1], building_class.label)
    for tc, pollutant in zip(std_cells[2:], POLLUTANTS):
        _set_cell_text(tc, f"≤{pollutant.limits[building_class]}")
    for tr in (header, standard):
        _set_row_props(tr, header=True)

    for tr in data_rows:
        tbl.remove(tr)
    pollutant_results = [result.pollutants[p.key] for p in POLLUTANTS]
    points_by_room: dict[int, list] = {}
    for point in result.points:
        points_by_room.setdefault(point.room_index, []).append(point)

    for room_index, points in points_by_room.items():
        for k, point in enumerate(points):
            if len(points) == 1:
                tr = copy.deepcopy(proto_single)
            else:
                tr = copy.deepcopy(proto_restart if k == 0 else proto_continue)
            cells = _cells(tr)
            _set_cell_text(cells[0], str(point.number))
            _set_cell_text(cells[1], point.label)
            for tc, pr in zip(cells[2:], pollutant_results):
                text = _number(pr.room_values[room_index], pr.pollutant.decimals) if k == 0 else ""
                _set_cell_text(tc, text)
            _set_row_props(tr)
            if k < len(points) - 1:  # 同一房间的各行尽量不分在两页
                for p in tr.iter(W_P):
                    Paragraph(p, None).paragraph_format.keep_with_next = True
            tbl.append(tr)

    tr = copy.deepcopy(proto_outdoor)
    cells = _cells(tr)
    _set_cell_text(cells[0], str(len(result.points) + 1))
    _set_cell_text(cells[1], "室外")
    for tc, pr in zip(cells[2:], pollutant_results):
        _set_cell_text(tc, "/" if pr.outdoor_value is None else _number(pr.outdoor_value, pr.pollutant.decimals))
    _set_row_props(tr)
    tbl.append(tr)


def _fill_sampling_table(tbl: etree._Element, bands: list[BandCount], point_count: int) -> None:
    """抽样数量表：每个面积档一列（自然间数、设置点数、小计点数），室外点数、总点数。"""
    rows = tbl.findall(W_TR)
    if len(rows) != 7:
        raise RuntimeError("报告模板与预期不符：抽样数量表应为 7 行")
    grid = tbl.find(qn("w:tblGrid"))
    cols = grid.findall(qn("w:gridCol"))
    label_w = int(cols[0].get(qn("w:w")))
    total_w = sum(int(c.get(qn("w:w"))) for c in cols)
    n = len(bands)
    band_widths = [(total_w - label_w) // n] * n
    band_widths[-1] += total_w - label_w - sum(band_widths)
    for c in cols:
        grid.remove(c)
    for w in [label_w] + band_widths:
        etree.SubElement(grid, qn("w:gridCol")).set(qn("w:w"), str(w))

    _set_width(_cells(rows[0])[0], total_w, span=n + 1)  # "抽样数量："
    texts = [
        [b.label for b in bands],
        [str(b.rooms) if b.rooms else "/" for b in bands],
        ["、".join(map(str, b.points_per_room)) if b.rooms else "/" for b in bands],
        [str(b.points) if b.rooms else "/" for b in bands],
    ]
    for tr, row_texts in zip(rows[1:5], texts):
        cells = _cells(tr)
        proto = cells[1]
        for tc in cells[1:]:
            tr.remove(tc)
        for text, width in zip(row_texts, band_widths):
            tc = copy.deepcopy(proto)
            _set_width(tc, width)
            _set_cell_text(tc, text)
            tr.append(tc)
    for tr in rows[5:7]:  # 室外点数、总点数
        _set_width(_cells(tr)[1], total_w - label_w, span=n)
    if not _replace_literal(_cells(rows[6])[1].find(W_P), "12", str(point_count + 1)):
        raise RuntimeError("报告模板与预期不符：总点数一栏应为“12（含1个室外）”")


# ---------------------------------------------------------------- 页眉：总页数、Logo、水印


def _use_numpages(header: etree._Element) -> None:
    """页眉"共 6 页"的 6 是写死的文字，改为 NUMPAGES 域（结果表变长时总页数随之变化）。"""
    seen_total = False
    for run in header.iter(W_R):
        text = _text(run)
        if text == "共":
            seen_total = True
        elif seen_total and text.strip():
            if text.strip() != "6":
                raise RuntimeError("报告模板与预期不符：页眉“共”后面不是页数")
            rpr = run.find(qn("w:rPr"))

            def field_run(child: etree._Element) -> etree._Element:
                r = etree.Element(W_R)
                if rpr is not None:
                    r.append(copy.deepcopy(rpr))
                r.append(child)
                return r

            def fld_char(kind: str) -> etree._Element:
                el = etree.Element(qn("w:fldChar"))
                el.set(qn("w:fldCharType"), kind)
                return el

            instr = etree.Element(qn("w:instrText"))
            instr.text = " NUMPAGES "
            instr.set(qn("xml:space"), "preserve")
            cached = etree.Element(W_T)
            cached.text = "6"
            new_runs = [field_run(fld_char("begin")), field_run(instr), field_run(fld_char("separate")),
                        field_run(cached), field_run(fld_char("end"))]
            for r in reversed(new_runs):
                run.addnext(r)
            run.getparent().remove(run)
            return
    raise RuntimeError("报告模板与预期不符：页眉中找不到“共 6 页”")


def _replace_logo(part, path: Path) -> None:
    """把模板的灰色占位图换成 Logo 图片，保持图片原比例，缩放到能放进模板图片框（宽、高都不超过原框）。

    图片比框扁或窄时，缩小后少出的高度平均加到段前、段后，原框占的高度不变，下面的内容不挪位；
    水平方向沿用段落原来的对齐（封面居中、页眉靠左）。
    """
    blips = list(part.element.iter(qn("a:blip")))
    if len(blips) != 1:
        raise RuntimeError(f"报告模板与预期不符：{part.partname} 中应只有一张 Logo 占位图")
    blip = blips[0]
    old = blip.get(qn("r:embed"))
    try:
        rid, image = part.get_or_add_image(str(path))
    except UnrecognizedImageError:
        raise ValidationError([f"Logo 图片格式无法识别：{path}"]) from None
    blip.set(qn("r:embed"), rid)
    part.drop_rel(old)

    # 模板占位图带有原 Logo 的微量裁剪，换成新图片后不再裁剪
    src_rect = blip.getparent().find(qn("a:srcRect"))
    if src_rect is not None:
        src_rect.getparent().remove(src_rect)

    inline = next(blip.iterancestors(qn("wp:inline")))
    extent = inline.find(qn("wp:extent"))
    box_w, box_h = int(extent.get("cx")), int(extent.get("cy"))
    scale = min(box_w / image.px_width, box_h / image.px_height)
    cx, cy = round(image.px_width * scale), round(image.px_height * scale)
    for el in (extent, next(inline.iter(qn("a:ext")))):
        el.set("cx", str(cx))
        el.set("cy", str(cy))
    if cy < box_h:
        pf = Paragraph(next(inline.iterancestors(W_P)), None).paragraph_format
        half = Emu((box_h - cy) // 2)
        pf.space_before = Emu((pf.space_before or 0) + half)
        pf.space_after = Emu((pf.space_after or 0) + half)


_VML_NS = (
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:v="urn:schemas-microsoft-com:vml" '
    'xmlns:o="urn:schemas-microsoft-com:office:office" '
    'xmlns:w10="urn:schemas-microsoft-com:office:word"'
)
# Word"自定义水印"的写法：页眉中一个相对版心居中、旋转 315° 的艺术字（VML textpath），每页都显示、打印
_WATERMARK_SHAPETYPE = """<v:shapetype id="_x0000_t136" coordsize="21600,21600" o:spt="136" adj="10800"
 path="m@7,l@8,m@5,21600l@6,21600e">
<v:formulas><v:f eqn="sum #0 0 10800"/><v:f eqn="prod #0 2 1"/><v:f eqn="sum 21600 0 @1"/><v:f eqn="sum 0 0 @2"/>
<v:f eqn="sum 21600 0 @3"/><v:f eqn="if @0 @3 0"/><v:f eqn="if @0 21600 @1"/><v:f eqn="if @0 0 @2"/>
<v:f eqn="if @0 @4 21600"/><v:f eqn="mid @5 @6"/><v:f eqn="mid @8 @5"/><v:f eqn="mid @7 @8"/><v:f eqn="mid @6 @7"/>
<v:f eqn="sum @6 0 @5"/></v:formulas>
<v:path textpathok="t" o:connecttype="custom" o:connectlocs="@9,0;@10,10800;@11,21600;@12,10800"
 o:connectangles="270,180,90,0"/>
<v:textpath on="t" fitshape="t"/><v:handles><v:h position="#0,bottomRight" xrange="6629,14971"/></v:handles>
<o:lock v:ext="edit" text="t" shapetype="t"/></v:shapetype>"""


def _add_watermark(header: etree._Element, shape_id: int) -> None:
    """在页眉第一段加水印。每个页眉部件各自带一份 shapetype 定义（与 Word 的写法相同）。"""
    run = parse_xml(
        f"""<w:r {_VML_NS}><w:rPr><w:noProof/></w:rPr><w:pict>{_WATERMARK_SHAPETYPE}
<v:shape id="PowerPlusWaterMarkObject{shape_id}" o:spid="_x0000_s{2048 + shape_id}" type="#_x0000_t136"
 style="position:absolute;margin-left:0;margin-top:0;width:460pt;height:56pt;rotation:315;z-index:-251654144;
mso-position-horizontal:center;mso-position-horizontal-relative:margin;
mso-position-vertical:center;mso-position-vertical-relative:margin"
 o:allowincell="f" fillcolor="#ff0000" stroked="f">
<v:fill opacity=".3"/>
<v:textpath style="font-family:&quot;宋体&quot;;font-size:1pt" string="{WATERMARK_TEXT}"/>
<w10:wrap anchorx="margin" anchory="margin"/></v:shape></w:pict></w:r>"""
    )
    header.find(W_P).append(run)


def _clean_metadata(doc: Document, project: IndoorAirProject) -> None:
    """文档属性：标题为报告编号；去掉模板里 WPS 留下的自定义属性和文档变量（设备、用户标识）。"""
    props = doc.core_properties
    props.title = f"{project.output_report_no} 检验检测报告"
    props.subject = WATERMARK_TEXT if project.simulated else ""
    props.author = "reportgen"
    props.last_modified_by = ""
    props.comments = ""
    package_rels = doc.part.package.rels
    for rid, rel in list(package_rels.items()):
        if rel.reltype.endswith("/custom-properties"):
            package_rels.pop(rid)
    doc_vars = doc.settings.element.find(qn("w:docVars"))
    if doc_vars is not None:
        doc.settings.element.remove(doc_vars)
