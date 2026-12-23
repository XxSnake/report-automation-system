"""基桩低应变检测的页面：项目信息、导入数据（上传仪器软件导出的两个文件）、预览与导出。

只做“表单 ↔ 录入数据”的转换和页面组织；读取文件、校验、统计、输出全部调用 report_types.pile_low_strain
（readers、models.validate、calc、report），不在这里另写规则。上传的原文件保存在 data/<项目编号>/。
"""

from __future__ import annotations

import copy
import posixpath
import re
import shutil
import uuid
from pathlib import Path
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from starlette.datastructures import UploadFile

from reportgen.common import end_note
from reportgen.common.report_no import join_report_no, split_report_no
from reportgen.report_types.pile_low_strain import calc, models, report
from reportgen.report_types.pile_low_strain.models import FILE_KINDS, FILE_NAMES, PARTICIPANT_ROLES, PileProject
from reportgen.report_types.pile_low_strain.readers import MAX_UPLOAD_BYTES, FileFormatError
from reportgen.report_types.pile_low_strain.standards import CATEGORY_ORDER

from . import pdf_preview
from .forms import FieldError, FormReader, fmt, normalize, parse_date, split_names
from .templating import data_dir, download_headers, output_dir, render, settings_of

router = APIRouter()

PREFIX = "/pile-low-strain"
# 项目内的页面：(路径, 名称)。顺序即页面顶部步骤条的顺序。
PAGES: tuple[tuple[str, str], ...] = (
    ("info", "项目信息"),
    ("data", "导入数据"),
    ("preview", "预览与导出"),
)


def store(request: Request):
    return models.project_store(data_dir(request))


def load_project(request: Request, project_id: str) -> PileProject:
    try:
        return store(request).load(project_id)
    except FileNotFoundError:
        raise HTTPException(404, "找不到这个项目，可能已被删除") from None
    except ValueError as e:
        raise HTTPException(400, f"无法打开项目：{e}") from None


def page_of_error(message: str) -> str:
    """校验提示 → 应去修改的页面。"""
    if message.startswith("本机设置") or "Logo" in message:
        return "settings"
    if message.startswith("导入数据"):
        return "data"
    return "info"


def project_page(request: Request, project: PileProject, page: str, template: str, inputs=None, status_code=200, **ctx):
    """项目内页面的公共上下文：步骤条上每页待处理的问题数。"""
    inputs = inputs if inputs is not None else models.load_inputs(project, data_dir(request))
    counts = {key: 0 for key, _ in PAGES}
    for message in models.validate(project, inputs):
        key = page_of_error(message)
        if key in counts:
            counts[key] += 1
    return render(
        request,
        template,
        status_code=status_code,
        project=project,
        page=page,
        pages=PAGES,
        problem_counts=counts,
        base=f"{PREFIX}/{project.id}",
        saved=request.query_params.get("saved") == "1",
        inputs=inputs,
        pending_dates=models.pending_dates(project),
        **ctx,
    )


def saved_redirect(project: PileProject, page: str) -> RedirectResponse:
    return RedirectResponse(f"{PREFIX}/{project.id}/{page}?saved=1", status_code=303)


# ---------------------------------------------------------------- 新建、复制、删除（项目列表在 home.py）


@router.post(f"{PREFIX}/new")
def create_project(request: Request):
    project = models.new_project()
    store(request).save(project)
    return RedirectResponse(f"{PREFIX}/{project.id}/info", status_code=303)


def copy_project(source: PileProject) -> PileProject:
    """复制为新项目（同一工程分批检测等）：保留工程与单位信息、检测人员、桩型、施工总根数、强度百分比；
    清空报告编号、日期、上传的文件和补充结论，工程名称加“（副本）”。"""
    project = copy.deepcopy(source)
    project.id = uuid.uuid4().hex
    info = project.info
    info.report_no = ""
    info.project_name = f"{info.project_name}（副本）" if info.project_name else ""
    info.test_dates = []
    info.report_date = None
    project.files = {}
    project.supplement = ""
    return project


@router.post(PREFIX + "/{project_id}/copy")
def copy_route(request: Request, project_id: str):
    project = copy_project(load_project(request, project_id))
    store(request).save(project)
    return RedirectResponse(f"{PREFIX}/{project.id}/info", status_code=303)


@router.post(PREFIX + "/{project_id}/delete")
def delete_project(request: Request, project_id: str):
    s = store(request)
    try:
        path = s.path_for(project_id)  # 编号只能是字母、数字、下划线和连字符，不会删到 data/ 之外
    except ValueError:
        raise HTTPException(404, "找不到这个项目，可能已被删除") from None
    if not path.exists():
        raise HTTPException(404, "找不到这个项目，可能已被删除")
    pdf_preview.remove_previews(request, project_id)  # 编号已由 path_for 核对
    try:
        project = s.load(project_id)
        name = project.info.project_name or project.info.report_no or "未命名项目"
    except ValueError:
        name = "无法读取的项目"
    s.delete(project_id)
    folder = models.files_dir(data_dir(request), project_id)
    if folder.is_dir():
        shutil.rmtree(folder)  # 上传的原文件一起删除
    return RedirectResponse(f"/?deleted={quote(name)}", status_code=303)


@router.get(PREFIX + "/{project_id}")
def open_project(project_id: str):
    return RedirectResponse(f"{PREFIX}/{project_id}/info", status_code=303)


# ---------------------------------------------------------------- 项目信息


_DATE_RANGE = re.compile(r"^(.+?)\s*(?:～|~|至|--)\s*(.+)$")
MAX_DATE_RANGE_DAYS = 62


def parse_test_dates(text: str) -> list[date]:
    """检测日期：多个日期用“、”、逗号或空格分开；连续多天可写起止“2026-10-13～2026-10-15”。空为 []。"""
    dates: set[date] = set()
    s = normalize(text).replace("~", "～")
    for token in re.split(r"[、,，;；\s]+", s):
        if not token:
            continue
        m = _DATE_RANGE.match(token)
        if m:
            start, end = parse_date(m.group(1)), parse_date(m.group(2))
            if end < start:
                raise FieldError(f"“{token}”的结束日期早于开始日期")
            if (end - start).days > MAX_DATE_RANGE_DAYS:
                raise FieldError(f"“{token}”跨度超过 {MAX_DATE_RANGE_DAYS} 天，请检查")
            dates.update(start + timedelta(days=i) for i in range((end - start).days + 1))
        else:
            dates.add(parse_date(token))
    return sorted(dates)


def info_values(project: PileProject, prefix: str) -> dict[str, str]:
    info = project.info
    values = {
        "report_no": split_report_no(prefix, info.report_no),
        "project_name": info.project_name,
        "project_address": info.project_address,
        "client": info.client,
        "client_phone": info.client_phone,
        "inspectors": "、".join(info.inspectors),
        "test_dates": "、".join(d.isoformat() for d in info.test_dates),
        "report_date": fmt(info.report_date),
        "pile_type_1": project.pile_types[0] if project.pile_types else "",
        "pile_type_2": project.pile_types[1] if len(project.pile_types) > 1 else "",
        "total_piles": fmt(project.total_piles),
        "strength_percent": fmt(project.strength_percent),
        "supplement": project.supplement,
    }
    for attr, _ in PARTICIPANT_ROLES:
        values[f"participant_{attr}"] = getattr(info.participants, attr)
    return values


def _info_page(request, project, values, errors, status_code=200):
    inputs = models.load_inputs(project, data_dir(request))
    severe = [p for p in inputs.summary.piles if p.category.severe] if inputs.summary else []
    return project_page(
        request, project, "info", "pile_info.html", inputs=inputs, status_code=status_code,
        values=values, errors=errors, participant_roles=PARTICIPANT_ROLES,
        report_no_prefix=models.report_no_prefix(settings_of(request)),
        summary_dates=calc.date_header_text(inputs.summary.dates) if inputs.summary else "",
        severe_piles=severe,
    )


@router.get(PREFIX + "/{project_id}/info")
def info_page(request: Request, project_id: str):
    project = load_project(request, project_id)
    return _info_page(request, project, info_values(project, models.report_no_prefix(settings_of(request))), {})


@router.post(PREFIX + "/{project_id}/info")
async def save_info(request: Request, project_id: str):
    project = load_project(request, project_id)
    f = FormReader(await request.form())
    report_date = f.date("report_date")
    try:
        test_dates = parse_test_dates(f.text("test_dates"))
    except FieldError as e:
        f.errors["test_dates"], test_dates = str(e), []
    total = f.integer("total_piles", minimum=1)
    strength = f.decimal("strength_percent", positive=True)
    if f.errors:
        return _info_page(request, project, f.raw(), f.errors, status_code=400)

    info = project.info
    info.report_no = join_report_no(models.report_no_prefix(settings_of(request)), f.text("report_no"))
    info.project_name = f.text("project_name")
    info.project_address = f.text("project_address")
    info.client = f.text("client")
    info.client_phone = f.text("client_phone")
    for attr, _ in PARTICIPANT_ROLES:
        setattr(info.participants, attr, f.text(f"participant_{attr}"))
    info.inspectors = split_names(f.text("inspectors"))
    info.test_dates = test_dates
    info.report_date = report_date
    project.pile_types = [t for t in (f.text("pile_type_1"), f.text("pile_type_2")) if t]
    project.total_piles = total
    project.strength_percent = strength
    if "supplement" in f.form:  # 只有出现Ⅲ、Ⅳ类桩时页面上才有这个输入框；没有时保留原来填的
        project.supplement = f.text("supplement")
    store(request).save(project)
    return saved_redirect(project, "info")


# ---------------------------------------------------------------- 导入数据


@dataclass
class FigureRow:
    number: int  # 第 n 张图
    pile_no: str  # 汇总表第 n 根桩
    label: str | None  # 图中标注的桩号
    mismatch: bool


def figure_rows(inputs: models.Inputs) -> list[FigureRow]:
    """“第 n 张图 → 桩号”对应关系（按顺序）。两边数量不同时，多出的一边桩号或标注为空。"""
    piles = inputs.summary.piles if inputs.summary else []
    labels = inputs.waveforms.pile_numbers if inputs.waveforms else []
    rows = []
    for i in range(max(len(piles), len(labels))):
        pile_no = piles[i].pile_no if i < len(piles) else ""
        label = labels[i] if i < len(labels) else None
        rows.append(FigureRow(i + 1, pile_no, label, bool(pile_no and label and label != pile_no)))
    return rows


def _data_page(request, project, upload_errors=None, status_code=200):
    inputs = models.load_inputs(project, data_dir(request))
    problems = [m.removeprefix("导入数据：") for m in models.validate(project, inputs) if m.startswith("导入数据")]
    stats = None
    if inputs.summary:
        stats = [(c, sum(1 for p in inputs.summary.piles if p.category is c)) for c in CATEGORY_ORDER]
    return project_page(
        request, project, "data", "pile_data.html", inputs=inputs, status_code=status_code,
        file_kinds=FILE_KINDS, file_names=FILE_NAMES, upload_errors=upload_errors or {}, problems=problems,
        warnings=models.input_warnings(project, inputs), figures=figure_rows(inputs), category_counts=stats,
        max_mb=MAX_UPLOAD_BYTES // 1024 // 1024,
    )


@router.get(PREFIX + "/{project_id}/data")
def data_page(request: Request, project_id: str):
    return _data_page(request, load_project(request, project_id))


@router.post(PREFIX + "/{project_id}/data")
async def upload_files(request: Request, project_id: str):
    """上传结果汇总表和/或波形图。读得出来才保存（覆盖原来的文件）；读不出来时逐条提示，原来的文件不动。"""
    project = load_project(request, project_id)
    form = await request.form()
    errors: dict[str, list[str]] = {}
    saved = False
    for kind, name, _ in FILE_KINDS:
        upload = form.get(f"{kind}_file")
        if not isinstance(upload, UploadFile) or not upload.filename:
            continue
        content = await upload.read(MAX_UPLOAD_BYTES + 1)
        filename = posixpath.basename(upload.filename.replace("\\", "/"))
        if not filename.lower().endswith(".docx"):
            errors[kind] = [f"{name}应为 .docx 文件（仪器软件导出的 Word 文件），“{filename}”不是"]
            continue
        try:
            data = models.read_file(kind, content)
        except FileFormatError as e:
            errors[kind] = e.errors
            continue
        path = models.stored_path(data_dir(request), project, kind)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        project.files[kind] = models.UploadedFile(filename, datetime.now().isoformat(timespec="seconds"))
        if kind == "summary" and not project.info.project_name and data.project_name:
            project.info.project_name = data.project_name  # 新项目：用汇总表中的工程名称预填
        saved = True
    if saved:
        store(request).save(project)
    if errors:
        return _data_page(request, project, errors, status_code=400)
    if not saved:
        return _data_page(request, project, {"": ["请先选择要上传的文件"]}, status_code=400)
    return saved_redirect(project, "data")


@router.get(PREFIX + "/{project_id}/files/{kind}")
def download_file(request: Request, project_id: str, kind: str):
    """下载已上传的原文件（核对用）。"""
    project = load_project(request, project_id)
    if kind not in FILE_NAMES or kind not in project.files:
        raise HTTPException(404, "还没有上传这个文件")
    path = models.stored_path(data_dir(request), project, kind)
    if not path.is_file():
        raise HTTPException(404, "原文件不见了，请重新上传")
    return FileResponse(path, headers=download_headers(project.files[kind].filename or path.name))


# ---------------------------------------------------------------- 预览与导出


@dataclass
class Problem:
    message: str
    page: str
    link: str
    page_name: str


def _problem(project: PileProject, message: str) -> Problem:
    page = page_of_error(message)
    names = dict(PAGES) | {"settings": "设置"}
    link = "/settings" if page == "settings" else f"{PREFIX}/{project.id}/{page}"
    return Problem(message.removeprefix("导入数据："), page, link, names[page])


def _preview(request, project, export_errors: list[str], status_code=200):
    settings = settings_of(request)
    inputs = models.load_inputs(project, data_dir(request))
    input_errors = models.validate(project, inputs)
    report_errors, notices = report.report_problems(project, inputs, settings, data_dir(request))
    preview = report.preview(project, inputs, settings) if not input_errors else None
    return project_page(
        request, project, "preview", "pile_preview.html", inputs=inputs, status_code=status_code,
        input_errors=[_problem(project, e) for e in input_errors],
        report_errors=[_problem(project, e) for e in report_errors if e not in input_errors],
        warnings=models.input_warnings(project, inputs),
        notices=notices,
        preview=preview,
        percent_text=calc.percent_text,
        export_errors=export_errors,
        report_name=report.report_filename(project),
    )


@router.get(PREFIX + "/{project_id}/preview")
def preview_page(request: Request, project_id: str):
    return _preview(request, load_project(request, project_id), [])


@router.get(PREFIX + "/{project_id}/preview/report.pdf")
def preview_pdf(request: Request, project_id: str):
    """网页预览（用户 2026-12-07）：生成到临时文件夹，用 WPS 转成 PDF 内嵌显示；不保存到 output/。"""
    project = load_project(request, project_id)
    settings = settings_of(request)

    def build(tmp: Path) -> Path:
        inputs = models.load_inputs(project, data_dir(request))
        path = tmp / "report.docx"
        report.build_report(project, inputs, settings, data_dir(request)).document.save(str(path))
        return path

    title = f"{project.info.report_no or '未填写报告编号'} 检验检测报告"
    return pdf_preview.pdf_response(request, project.id, "report", title, build)


@router.get(PREFIX + "/{project_id}/export/report")
def export_report(request: Request, project_id: str):
    """下载检验检测报告（docx），文件同时保存到 output/。"""
    project = load_project(request, project_id)
    inputs = models.load_inputs(project, data_dir(request))
    try:
        out = report.write_report(project, inputs, settings_of(request), output_dir(request), data_dir(request))
    except models.ValidationError as e:
        return _preview(request, project, e.errors, status_code=400)
    end_note.trim(out.path)  # “（此页以下无正文）”按 WPS 排版决定留不留（用户 2026-12-23）
    return FileResponse(out.path, headers=download_headers(out.path.name))
