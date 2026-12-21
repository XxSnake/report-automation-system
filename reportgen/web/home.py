"""首页：列出全部报告类型的项目（按报告类型分标签），新建项目时先选报告类型；本机设置没填完时提示。

各报告类型的页面在各自的模块里（indoor_air.py、pile_low_strain.py、pile_static_load.py、plate_load.py），地址前缀不同；
项目文件都在 data/ 下，靠文件里的 report_type 区分（ProjectStore）。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from reportgen.common import docx_report
from reportgen.common.settings import Settings
from reportgen.common.storage import ProjectStore
from reportgen.report_types.indoor_air import models as indoor_models
from reportgen.report_types.indoor_air import report as indoor_report
from reportgen.report_types.pile_low_strain import calc as pile_calc
from reportgen.report_types.pile_low_strain import models as pile_models
from reportgen.report_types.pile_static_load import models as static_models
from reportgen.report_types.plate_load import models as plate_models

from . import indoor_air, pile_low_strain, pile_static_load, plate_load
from .forms import fmt
from .templating import data_dir, render, settings_of

router = APIRouter()


@dataclass
class ProjectRow:
    id: str
    report_type: str  # 报告类型名称
    prefix: str  # 页面地址前缀
    type_key: str = ""  # 报告类型（项目文件中的 report_type）
    report_no: str = ""
    project_name: str = ""
    test_date: str = ""
    simulated: bool = False
    pending_dates: list[str] = field(default_factory=list)  # 还没填写的日期（报告中留空），列表中标“日期待定”
    modified: str = ""
    copy_hint: str = ""  # “复制”按钮的说明
    error: str = ""  # 无法读取时的原因


@dataclass(frozen=True)
class ReportType:
    key: str  # 项目文件中的 report_type
    name: str  # 界面上的名称
    prefix: str  # 页面地址前缀
    store: Callable[[Path], ProjectStore]
    fill_row: Callable[[ProjectRow, object, Path], None]  # 项目 → 列表中的一行
    setup_problems: Callable[[Settings], list[str]]  # 本类型自己的设置还缺哪些（公司信息、Logo 另外检查）
    copy_hint: str = ""


def _indoor_row(row: ProjectRow, p: indoor_models.IndoorAirProject, root: Path) -> None:
    row.report_no = p.output_report_no
    row.project_name = p.info.project_name
    row.test_date = fmt(p.info.test_date)
    row.simulated = p.simulated
    row.pending_dates = indoor_models.pending_dates(p)


def _pile_row(row: ProjectRow, p: pile_models.PileProject, root: Path) -> None:
    row.report_no = p.output_report_no
    row.project_name = p.info.project_name
    row.pending_dates = pile_models.pending_dates(p)
    dates = list(p.info.test_dates)
    if not dates and "summary" in p.files:
        try:  # 没填检测日期时取汇总表的测试日期（读不出来就不显示）
            dates = pile_models.read_file("summary", pile_models.stored_path(root, p, "summary").read_bytes()).dates
        except (OSError, ValueError):
            dates = []
    row.test_date = pile_calc.date_header_text(dates).replace(".", "-")


def _static_row(row: ProjectRow, p: static_models.StaticLoadProject, root: Path) -> None:
    row.report_no = p.output_report_no
    row.project_name = p.info.project_name
    row.pending_dates = static_models.pending_dates(p)
    try:  # 检测日期取各桩仪器文件的测试日期（读不出来就不显示）
        dates = static_models.load_inputs(p, root).dates
    except (OSError, ValueError):
        dates = []
    row.test_date = pile_calc.date_header_text(dates).replace(".", "-")


def _plate_row(row: ProjectRow, p: plate_models.PlateLoadProject, root: Path) -> None:
    row.report_no = p.output_report_no
    row.project_name = p.info.project_name
    row.pending_dates = plate_models.pending_dates(p)
    try:  # 检测日期取各点仪器文件的测试日期（读不出来就不显示）
        dates = plate_models.load_inputs(p, root).dates
    except (OSError, ValueError):
        dates = []
    row.test_date = pile_calc.date_header_text(dates).replace(".", "-")


REPORT_TYPES: tuple[ReportType, ...] = (
    ReportType(
        indoor_models.REPORT_TYPE, "室内空气检测", indoor_air.PREFIX, indoor_models.project_store, _indoor_row,
        indoor_report.type_setup_problems, copy_hint="复制工程信息、房间和仪器参数，读数和日期不复制",
    ),
    ReportType(
        pile_models.REPORT_TYPE, pile_models.REPORT_TYPE_NAME, pile_low_strain.PREFIX, pile_models.project_store,
        _pile_row, pile_models.type_setup_problems, copy_hint="复制工程与单位信息、桩型，上传的文件和日期不复制",
    ),
    ReportType(
        static_models.REPORT_TYPE, static_models.REPORT_TYPE_NAME, pile_static_load.PREFIX, static_models.project_store,
        _static_row, static_models.type_setup_problems,
        copy_hint="复制工程与单位信息、桩型、Ra、仪器，上传的文件和日期不复制",
    ),
    ReportType(
        plate_models.REPORT_TYPE, plate_models.REPORT_TYPE_NAME, plate_load.PREFIX, plate_models.project_store,
        _plate_row, plate_models.type_setup_problems,
        copy_hint="复制工程与单位信息、fak、仪器，上传的文件和日期不复制",
    ),
)
REPORT_TYPES_BY_KEY = {t.key: t for t in REPORT_TYPES}


# ---------------------------------------------------------------- 本机设置提示


@dataclass
class SetupStatus:
    """首页的设置提示。shared 为各类型共用的公司信息、Logo；pending 为已在使用、还缺设置的报告类型；
    later 为还没开始使用、设置也还空着的报告类型（只轻提示，不算“没填完”）。"""

    shared: list[str] = field(default_factory=list)
    pending: list[tuple[str, list[str]]] = field(default_factory=list)
    later: list[tuple[str, list[str]]] = field(default_factory=list)

    @property
    def incomplete(self) -> bool:
        return bool(self.shared or self.pending)


def _has_any_value(value) -> bool:
    if isinstance(value, dict):
        return any(_has_any_value(v) for v in value.values())
    if isinstance(value, list):
        return any(_has_any_value(v) for v in value)
    return bool(str(value).strip()) if value is not None else False


def setup_status(settings: Settings, root: Path, project_counts: dict[str, int]) -> SetupStatus:
    """公司信息、Logo 总要填；某种报告类型自己的设置（前缀、仪器等），在有了这类项目或已经开始填写后才算必填。
    第一次使用（公司信息还没填）时列出全部报告类型的设置，方便一次填好。"""
    status = SetupStatus(shared=settings.missing_company_fields() + docx_report.missing_logos(settings, root))
    for t in REPORT_TYPES:
        missing = t.setup_problems(settings)
        if not missing:
            continue
        started = project_counts.get(t.key, 0) > 0 or _has_any_value(settings.report_types.get(t.key, {}))
        if started or status.shared:
            status.pending.append((t.name, missing))
        else:
            status.later.append((t.name, missing))
    return status


# ---------------------------------------------------------------- 项目列表

# 项目列表按报告类型分标签：/?type=<报告类型> 只列这一类，/?type=all 列全部。
# 选过的标签记在 cookie 里，从别的页面回到项目列表（或删除项目后）仍显示同一类。
ALL_TYPES = "all"
TYPE_COOKIE = "project_list_type"
TYPE_COOKIE_MAX_AGE = 365 * 24 * 3600


def selected_type(request: Request) -> tuple[str, bool]:
    """当前标签（报告类型 key 或 ALL_TYPES），以及是否由地址参数指定（指定时要记到 cookie 里）。"""
    param = request.query_params.get("type")
    if param is not None:
        return (param if param in REPORT_TYPES_BY_KEY else ALL_TYPES), True
    remembered = request.cookies.get(TYPE_COOKIE, "")
    return (remembered if remembered in REPORT_TYPES_BY_KEY else ALL_TYPES), False


@router.get("/")
def project_list(request: Request):
    root = data_dir(request)
    selected, from_param = selected_type(request)
    rows: list[tuple[float, ProjectRow]] = []
    counts: dict[str, int] = {}
    for t in REPORT_TYPES:
        s = t.store(root)
        ids = s.list_ids()
        counts[t.key] = len(ids)
        if selected not in (ALL_TYPES, t.key):
            continue  # 其他标签的项目只计数，不读取
        for project_id in ids:
            mtime = s.path_for(project_id).stat().st_mtime
            row = ProjectRow(project_id, t.name, t.prefix, type_key=t.key, copy_hint=t.copy_hint,
                             modified=datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M"))
            try:
                t.fill_row(row, s.load(project_id), root)
            except (ValueError, KeyError) as e:
                row.error = str(e)
            rows.append((mtime, row))
    rows.sort(key=lambda item: item[0], reverse=True)  # 最近修改的在前
    response = render(
        request,
        "projects.html",
        rows=[row for _, row in rows],
        report_types=REPORT_TYPES,
        selected=selected,
        selected_name=REPORT_TYPES_BY_KEY[selected].name if selected in REPORT_TYPES_BY_KEY else "",
        counts=counts,
        total=sum(counts.values()),
        deleted=request.query_params.get("deleted"),
        setup=setup_status(settings_of(request), root, counts),
    )
    if from_param:
        response.set_cookie(TYPE_COOKIE, selected, max_age=TYPE_COOKIE_MAX_AGE, httponly=True, samesite="lax")
    return response


@router.post("/new")
async def create_project(request: Request):
    """新建项目：先选报告类型，转到该类型的新建（各类型的 /<前缀>/new 仍可直接使用）。"""
    form = await request.form()
    t = REPORT_TYPES_BY_KEY.get(str(form.get("report_type", "")))
    if t is None:
        raise HTTPException(400, "请选择报告类型")
    if t.key == indoor_models.REPORT_TYPE:
        return indoor_air.create_project(request)
    if t.key == static_models.REPORT_TYPE:
        return pile_static_load.create_project(request)
    if t.key == plate_models.REPORT_TYPE:
        return plate_load.create_project(request)
    return pile_low_strain.create_project(request)


@router.get("/new")
def new_redirect():
    return RedirectResponse("/", status_code=303)
