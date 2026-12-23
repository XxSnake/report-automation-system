"""基桩静载试验的页面：项目信息、导入数据（一次上传多个仪器文件，每根桩一个；逐根确认 Ra、是否破坏）、预览与导出。

只做“表单 ↔ 录入数据”的转换和页面组织；读取文件、校验、判定、输出全部调用 report_types.pile_static_load
（readers、models.validate、calc、report），不在这里另写规则。上传的原文件保存在 data/<项目编号>/。
"""

from __future__ import annotations

import copy
import posixpath
import shutil
import uuid
from pathlib import Path
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from starlette.datastructures import UploadFile

from reportgen.common import end_note
from reportgen.common.report_no import join_report_no, split_report_no
from reportgen.report_types.pile_static_load import calc, models, report
from reportgen.report_types.pile_static_load.models import PARTICIPANT_ROLES, PileSetting, StaticLoadProject
from reportgen.report_types.pile_static_load.readers import MAX_UPLOAD_BYTES, FileFormatError, read_pile

from . import pdf_preview
from .forms import FormReader, fmt, split_names
from .templating import data_dir, download_headers, output_dir, render, settings_of

router = APIRouter()

PREFIX = "/pile-static-load"
PAGES: tuple[tuple[str, str], ...] = (
    ("info", "项目信息"),
    ("data", "导入数据"),
    ("preview", "预览与导出"),
)
MAX_FILES_PER_UPLOAD = 200


def store(request: Request):
    return models.project_store(data_dir(request))


def load_project(request: Request, project_id: str) -> StaticLoadProject:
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


def project_page(request: Request, project: StaticLoadProject, page: str, template: str, inputs=None,
                 status_code=200, **ctx):
    """项目内页面的公共上下文：步骤条上每页待处理的问题数。"""
    inputs = inputs if inputs is not None else models.load_inputs(project, data_dir(request))
    counts = {key: 0 for key, _ in PAGES}
    for message in models.validate(project, inputs):
        key = page_of_error(message)
        if key in counts:
            counts[key] += 1
    return render(
        request, template, status_code=status_code, project=project, page=page, pages=PAGES,
        problem_counts=counts, base=f"{PREFIX}/{project.id}", saved=request.query_params.get("saved") == "1",
        inputs=inputs, pending_dates=models.pending_dates(project), **ctx,
    )


def saved_redirect(project: StaticLoadProject, page: str) -> RedirectResponse:
    return RedirectResponse(f"{PREFIX}/{project.id}/{page}?saved=1", status_code=303)


# ---------------------------------------------------------------- 新建、复制、删除（项目列表在 home.py）


@router.post(f"{PREFIX}/new")
def create_project(request: Request):
    project = models.new_project(settings_of(request))
    store(request).save(project)
    return RedirectResponse(f"{PREFIX}/{project.id}/info", status_code=303)


def copy_project(source: StaticLoadProject) -> StaticLoadProject:
    """复制为新项目（同一工程分批检测等）：保留工程与单位信息、检测人员、桩型、施工总根数、Ra、仪器；
    清空报告编号、报告日期、上传的文件和逐根桩的设置，工程名称加“（副本）”。"""
    project = copy.deepcopy(source)
    project.id = uuid.uuid4().hex
    info = project.info
    info.report_no = ""
    info.project_name = f"{info.project_name}（副本）" if info.project_name else ""
    info.report_date = None
    project.files = []
    project.piles = {}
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


def info_values(project: StaticLoadProject, prefix: str) -> dict[str, str]:
    info = project.info
    values = {
        "report_no": split_report_no(prefix, info.report_no),
        "project_name": info.project_name,
        "project_address": info.project_address,
        "client": info.client,
        "client_phone": info.client_phone,
        "inspectors": "、".join(info.inspectors),
        "report_date": fmt(info.report_date),
        "pile_type_1": project.pile_types[0] if project.pile_types else "",
        "pile_type_2": project.pile_types[1] if len(project.pile_types) > 1 else "",
        "total_piles": fmt(project.total_piles),
        "ra": fmt(project.ra),
    }
    for attr, _ in PARTICIPANT_ROLES:
        values[f"participant_{attr}"] = getattr(info.participants, attr)
    return values


def instrument_options(project: StaticLoadProject, settings) -> tuple[list, list]:
    """项目信息页可勾选的百分表、千斤顶及压力表：本机设置中的全部，加上本项目已勾选、但设置中已删除或改了的
    （仍显示为勾选，旧项目的仪器不会因为改了设置而丢失）。"""
    gauges = models.dial_gauges(settings)
    gauges += [g for g in project.dial_gauges if g not in gauges]
    jacks = models.jack_sets(settings)
    jacks += [j for j in project.jack_sets if j not in jacks]
    return gauges, jacks


def gauge_groups(gauges: list) -> list[tuple[str, list]]:
    """项目信息页按规格分组列出百分表（按第一次出现的顺序），几十块表时便于整组勾选。"""
    groups: dict[str, list] = {}
    for g in gauges:
        groups.setdefault(g.spec, []).append(g)
    return list(groups.items())


def option_value(item) -> str:
    """勾选框的值：由规格和编号组成（不用序号，设置在两次打开之间变了也不会勾错）。"""
    if isinstance(item, models.DialGauge):
        return f"g|{item.spec}|{item.serial}"
    return f"j|{item.jack_spec}|{item.gauge_spec}|{item.serial}"


def _info_page(request, project, values, errors, status_code=200, checked=None):
    inputs = models.load_inputs(project, data_dir(request))
    settings = settings_of(request)
    gauges, jacks = instrument_options(project, settings)
    return project_page(
        request, project, "info", "static_info.html", inputs=inputs, status_code=status_code,
        values=values, errors=errors, participant_roles=PARTICIPANT_ROLES,
        report_no_prefix=models.report_no_prefix(settings_of(request)),
        test_dates=calc.date_header_text(inputs.dates),
        gauge_options=gauges, gauge_groups=gauge_groups(gauges), jack_options=jacks, settings_gauges=models.dial_gauges(settings),
        settings_jacks=models.jack_sets(settings),
        option_value=option_value,
        checked=checked if checked is not None else {option_value(x) for x in project.dial_gauges + project.jack_sets},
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
    total = f.integer("total_piles", minimum=1)
    ra = f.decimal("ra", positive=True)
    checked = set(f.form.getlist("gauge")) | set(f.form.getlist("jack"))
    if f.errors:
        return _info_page(request, project, f.raw(), f.errors, status_code=400, checked=checked)

    # 勾选的仪器按页面上的顺序（本机设置中的顺序）保存，规格和编号复制进项目
    gauges, jacks = instrument_options(project, settings_of(request))
    project.dial_gauges = [g for g in gauges if option_value(g) in checked]
    project.jack_sets = [j for j in jacks if option_value(j) in checked]
    info = project.info
    info.report_no = join_report_no(models.report_no_prefix(settings_of(request)), f.text("report_no"))
    info.project_name = f.text("project_name")
    info.project_address = f.text("project_address")
    info.client = f.text("client")
    info.client_phone = f.text("client_phone")
    for attr, _ in PARTICIPANT_ROLES:
        setattr(info.participants, attr, f.text(f"participant_{attr}"))
    info.inspectors = split_names(f.text("inspectors"))
    info.report_date = report_date
    project.pile_types = [t for t in (f.text("pile_type_1"), f.text("pile_type_2")) if t]
    project.total_piles = total
    project.ra = ra
    store(request).save(project)
    return saved_redirect(project, "info")


# ---------------------------------------------------------------- 导入数据


@dataclass
class PileRow:
    """导入数据页的一行：读出的数据 + 逐根录入的内容 + 提示。"""

    file: models.PileFile
    test: object  # readers.PileTest
    setting: PileSetting
    ra: object  # 这根桩用的 Ra（Decimal 或 None）
    pile_type: str
    possible_failure: list[str]
    result: calc.PileResult | None


def pile_rows(project: StaticLoadProject, inputs: models.Inputs) -> list[PileRow]:
    rows = []
    for p in inputs.piles:
        no = p.test.pile_no
        s = project.setting(no)
        ra = project.pile_ra(no)
        result = None
        if ra is not None and not (s.failed and p.test.loading_count < 3 and s.ultimate is None):
            result = calc.pile_result(calc.PileInput(p.test, ra, project.pile_type(no), s.failed,
                                                     s.ultimate if s.failed else None,
                                                     s.settlement if s.failed else None))
        rows.append(PileRow(p.file, p.test, s, ra, project.pile_type(no),
                            calc.possible_failure(p.test, ra), result))
    return rows


def _data_page(request, project, upload_errors=None, form_errors=None, form_values=None, status_code=200):
    inputs = models.load_inputs(project, data_dir(request))
    problems = [m.removeprefix("导入数据：") for m in models.validate(project, inputs) if m.startswith("导入数据")]
    return project_page(
        request, project, "data", "static_data.html", inputs=inputs, status_code=status_code,
        upload_errors=upload_errors or [], form_errors=form_errors or {}, form_values=form_values,
        problems=problems,
        warnings=report.input_warnings(project, inputs), rows=pile_rows(project, inputs),
        pile_types=[t for t in project.pile_types if t.strip()], max_mb=MAX_UPLOAD_BYTES // 1024 // 1024,
        num=calc.num,
    )


@router.get(PREFIX + "/{project_id}/data")
def data_page(request: Request, project_id: str):
    return _data_page(request, load_project(request, project_id))


@router.post(PREFIX + "/{project_id}/upload")
async def upload_files(request: Request, project_id: str):
    """一次上传多个仪器文件（每根桩一个）。读得出来、桩号不重复的才保存；其余逐个提示，不影响已保存的。"""
    project = load_project(request, project_id)
    form = await request.form()
    uploads = [u for u in form.getlist("files") if isinstance(u, UploadFile) and u.filename]
    if not uploads:
        return _data_page(request, project, ["请先选择要上传的文件（可以一次选多个）"], status_code=400)
    if len(uploads) > MAX_FILES_PER_UPLOAD:
        return _data_page(request, project, [f"一次最多上传 {MAX_FILES_PER_UPLOAD} 个文件"], status_code=400)
    root = data_dir(request)
    existing = {p.test.pile_no: p.file.filename for p in models.load_inputs(project, root).piles}
    errors: list[str] = []
    saved = 0
    for upload in uploads:
        filename = posixpath.basename(upload.filename.replace("\\", "/"))
        content = await upload.read(MAX_UPLOAD_BYTES + 1)
        if not filename.lower().endswith(".docx"):
            errors.append(f"“{filename}”不是 .docx 文件（请上传仪器软件导出的 Word 文件），没有保存")
            continue
        try:
            test = read_pile(content, filename)
        except FileFormatError as e:
            errors += [f"{m}，没有保存" if i == len(e.errors) - 1 else m for i, m in enumerate(e.errors)]
            continue
        if test.pile_no in existing:
            errors.append(f"“{filename}”的桩号 {test.pile_no} 与已上传的“{existing[test.pile_no]}”重复，没有保存"
                          "（要替换时先删除原来的文件）")
            continue
        f = models.PileFile(models.new_stored_name(), filename, datetime.now().isoformat(timespec="seconds"))
        path = models.stored_path(root, project, f)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        project.files.append(f)
        existing[test.pile_no] = filename
        if not project.info.project_name and test.project_name:
            project.info.project_name = test.project_name  # 新项目：用文件中的工程名称预填
        saved += 1
    if saved:
        store(request).save(project)
    if errors:
        if saved:
            errors.insert(0, f"已保存 {saved} 个文件；以下文件没有保存：")
        return _data_page(request, project, errors, status_code=400)
    return saved_redirect(project, "data")


@router.post(PREFIX + "/{project_id}/files/{stored}/delete")
def delete_file(request: Request, project_id: str, stored: str):
    """删除一根桩的文件（逐根桩的设置保留，同一桩号重新上传后继续使用）。"""
    project = load_project(request, project_id)
    f = next((x for x in project.files if x.stored == stored), None)
    if f is None:
        raise HTTPException(404, "没有这个文件")
    path = models.stored_path(data_dir(request), project, f)
    project.files.remove(f)
    store(request).save(project)
    if path.is_file():
        path.unlink()
    return saved_redirect(project, "data")


@router.get(PREFIX + "/{project_id}/files/{stored}")
def download_file(request: Request, project_id: str, stored: str):
    """下载已上传的原文件（核对用）。"""
    project = load_project(request, project_id)
    f = next((x for x in project.files if x.stored == stored), None)
    if f is None:
        raise HTTPException(404, "没有这个文件")
    path = models.stored_path(data_dir(request), project, f)
    if not path.is_file():
        raise HTTPException(404, "原文件不见了，请重新上传")
    return FileResponse(path, headers=download_headers(f.filename or path.name))


@router.post(PREFIX + "/{project_id}/piles")
async def save_piles(request: Request, project_id: str):
    """保存逐根桩的 Ra、是否破坏、桩型、破坏桩手动填写的极限承载力和相应沉降量。
    输入框名为 <字段>-<序号>，序号对应 pile_no-<序号> 中的桩号。"""
    project = load_project(request, project_id)
    form = await request.form()
    f = FormReader(form)
    settings: dict[str, PileSetting] = {}
    i = 0
    while f"pile_no-{i}" in form:
        no = f.text(f"pile_no-{i}")
        ra = f.decimal(f"ra-{i}", positive=True)
        failed = form.get(f"failed-{i}") == "1"
        ultimate = f.decimal(f"ultimate-{i}", positive=True) if failed else None
        settlement = f.decimal(f"settlement-{i}", nonnegative=True) if failed else None
        old = project.setting(no)
        if not failed:  # 取消“破坏”时保留原来手动填的数，以免误点后丢失
            ultimate, settlement = old.ultimate, old.settlement
        pile_type = f.text(f"pile_type-{i}") if f"pile_type-{i}" in form else old.pile_type
        if ra is not None and ra == project.ra:
            ra = None  # 与项目的 Ra 相同：不单独保存，以后改项目的 Ra 时一起变
        settings[no] = PileSetting(ra, failed, pile_type, ultimate, settlement)
        i += 1
    if f.errors:
        return _data_page(request, project, form_errors=f.errors, form_values=f.raw(), status_code=400)
    project.piles.update(settings)
    project.piles = {no: s for no, s in project.piles.items() if not s.is_default}
    store(request).save(project)
    return saved_redirect(project, "data")


# ---------------------------------------------------------------- 预览与导出


@dataclass
class Problem:
    message: str
    page: str
    link: str
    page_name: str


def _problem(project: StaticLoadProject, message: str) -> Problem:
    page = page_of_error(message)
    names = dict(PAGES) | {"settings": "设置"}
    link = "/settings" if page == "settings" else f"{PREFIX}/{project.id}/{page}"
    return Problem(message.removeprefix("导入数据："), page, link, names[page])


def _preview(request, project, export_errors: list[str], status_code=200):
    settings = settings_of(request)
    inputs = models.load_inputs(project, data_dir(request))
    input_errors = models.validate(project, inputs)
    report_errors, notices = report.report_problems(project, inputs, settings, data_dir(request))
    return project_page(
        request, project, "preview", "static_preview.html", inputs=inputs, status_code=status_code,
        input_errors=[_problem(project, e) for e in input_errors],
        report_errors=[_problem(project, e) for e in report_errors if e not in input_errors],
        warnings=report.input_warnings(project, inputs),
        notices=notices,
        preview=report.preview(project, inputs, settings) if not input_errors else None,
        percent_text=calc.percent_text,
        num=calc.num,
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
