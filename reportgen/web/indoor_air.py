"""室内空气检测的页面：项目列表、项目信息、房间布点、检测数据、仪器参数、预览与导出。

只做"表单 ↔ 录入数据"的转换和页面组织；校验、计算、输出全部调用 report_types.indoor_air 中的现有函数
（models.validate、calc.calculate、calc.exceedances、render、report），不在这里另写规则。
数值一律以字符串接收，经 forms.parse_decimal 转成 Decimal。
"""

from __future__ import annotations

import copy
import io
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from decimal import Decimal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response

from reportgen.common.rounding import round_to
from reportgen.report_types.indoor_air import calc, models, render as raw_records, report
from reportgen.report_types.indoor_air.models import (
    CHROMATOGRAM_GROUPS,
    CHROMATOGRAM_NAMES,
    PARTICIPANT_ROLES,
    Chromatogram,
    GCBlankOutdoor,
    GCParams,
    IndoorAirProject,
    Instrument,
    Params,
    RadonParams,
    SpectroBlankOutdoor,
    SpectroParams,
)
from reportgen.report_types.indoor_air.sampling import (
    AREA_BAND_KEYS,
    AREA_BANDS,
    BAND_POINTS,
    MANUAL_BAND,
    MANUAL_POINTS_AREA,
    MANUAL_POINTS_RULE,
    Room,
    parse_area_band,
)
from reportgen.report_types.indoor_air.standards import POLLUTANTS, BuildingClass, Method

from .forms import FieldError, FormReader, fmt, parse_decimal, parse_int, split_names
from .templating import data_dir, output_dir, render, settings_of, store

router = APIRouter()

PREFIX = "/indoor-air"
# 项目内的页面：(路径, 名称)。顺序即页面顶部步骤条的顺序。
PAGES: tuple[tuple[str, str], ...] = (
    ("info", "项目信息"),
    ("rooms", "房间布点"),
    ("data", "检测数据"),
    ("params", "仪器参数"),
    ("preview", "预览与导出"),
)
BUILDING_CLASSES = {"CLASS_I": BuildingClass.CLASS_I, "CLASS_II": BuildingClass.CLASS_II}


# ---------------------------------------------------------------- 公共


def load_project(request: Request, project_id: str) -> IndoorAirProject:
    """读取项目，并用本机设置补上没填的仪器型号、编号（models.fill_from_settings），
    这样仪器信息只需在设置页填一次；补上的值在下次保存项目时一并写入。"""
    try:
        project = store(request).load(project_id)
    except FileNotFoundError:
        raise HTTPException(404, "找不到这个项目，可能已被删除") from None
    except ValueError as e:
        raise HTTPException(400, f"无法打开项目：{e}") from None
    models.fill_from_settings(project, settings_of(request))
    return project


def page_of_error(message: str) -> str:
    """校验提示 → 应去修改的页面（用于提示旁的"去修改"链接）。"""
    if message.startswith("本机设置") or "Logo" in message:
        return "settings"
    if "仪器参数" in message or "仪器与分析参数" in message or "采样体积" in message:
        return "params"
    if "测点读数" in message or "样品读数" in message:
        return "data"
    if any(w in message for w in ("项目信息", "工程类别", "温度", "大气压")):
        return "info"
    return "rooms"


def error_link(project: IndoorAirProject, page: str) -> str:
    return "/settings" if page == "settings" else f"{PREFIX}/{project.id}/{page}"


def project_page(request: Request, project: IndoorAirProject, page: str, template: str, status_code=200, **ctx):
    """项目内页面的公共上下文：步骤条上每页待处理的问题数。"""
    counts = {key: 0 for key, _ in PAGES}
    for message in models.validate(project):
        page_key = page_of_error(message)
        if page_key in counts:
            counts[page_key] += 1
    saved = request.query_params.get("saved") == "1"
    return render(
        request,
        template,
        status_code=status_code,
        project=project,
        page=page,
        pages=PAGES,
        problem_counts=counts,
        base=f"{PREFIX}/{project.id}",
        saved=saved,
        **ctx,
    )


def saved_redirect(project: IndoorAirProject, page: str) -> RedirectResponse:
    return RedirectResponse(f"{PREFIX}/{project.id}/{page}?saved=1", status_code=303)


def room_point_info(room: Room) -> tuple[int | None, str]:
    """(点数, 提示)。未选择面积档或≥1000㎡ 档未手动设置点数时点数为 None。"""
    if room.area_band is None and room.points_override is None:
        return None, "未选择面积档"
    try:
        count = room.point_count
    except ValueError as e:
        return None, str(e).removeprefix(f"{room.name}：")
    note = MANUAL_POINTS_RULE if room.area_band == MANUAL_BAND else ""
    return count, note


# ---------------------------------------------------------------- 项目列表


@dataclass
class ProjectRow:
    id: str
    report_no: str = ""
    project_name: str = ""
    test_date: str = ""
    simulated: bool = False
    modified: str = ""
    error: str = ""  # 无法读取时的原因


@router.get("/")
def project_list(request: Request):
    s = store(request)
    rows: list[tuple[float, ProjectRow]] = []
    for project_id in s.list_ids():
        mtime = s.path_for(project_id).stat().st_mtime
        row = ProjectRow(project_id, modified=datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M"))
        try:
            p = s.load(project_id)
        except (ValueError, KeyError) as e:
            row.error = str(e)
        else:
            row.report_no = p.output_report_no
            row.project_name = p.info.project_name
            row.test_date = fmt(p.info.test_date)
            row.simulated = p.simulated
        rows.append((mtime, row))
    rows.sort(key=lambda item: item[0], reverse=True)  # 最近修改的在前
    return render(
        request,
        "projects.html",
        rows=[row for _, row in rows],
        deleted=request.query_params.get("deleted"),
        setup_missing=report.setup_problems(settings_of(request), data_dir(request)),
    )


@router.post(f"{PREFIX}/new")
def create_project(request: Request):
    project = models.new_project(settings_of(request))  # 仪器参数套用本机设置的默认值
    store(request).save(project)
    return RedirectResponse(f"{PREFIX}/{project.id}/info", status_code=303)


def copy_project(source: IndoorAirProject) -> IndoorAirProject:
    """复制为新项目（便于同类工程）：保留工程与单位信息、检测人员、工程类别、房间、面积档、仪器参数；
    清空报告编号、日期、温度气压、全部读数和谱图编号。读数被清空，所以副本不是模拟项目。"""
    project = copy.deepcopy(source)
    project.id = uuid.uuid4().hex
    project.simulated = False
    info = project.info
    info.report_no = ""
    info.project_name = f"{info.project_name}（副本）" if info.project_name else ""
    info.test_date = info.analysis_date = info.report_date = None
    project.environment = models.Environment()
    for room in project.rooms:
        room.readings = {}
    project.blank_outdoor = {}
    project.chromatograms = {group: Chromatogram() for group in CHROMATOGRAM_NAMES}
    return project


@router.post(PREFIX + "/{project_id}/copy")
def copy_route(request: Request, project_id: str):
    project = copy_project(load_project(request, project_id))
    store(request).save(project)
    return RedirectResponse(f"{PREFIX}/{project.id}/info", status_code=303)


@router.post(PREFIX + "/{project_id}/delete")
def delete_project(request: Request, project_id: str):
    project = load_project(request, project_id)
    store(request).delete(project.id)
    name = project.info.project_name or project.info.report_no or "未命名项目"
    return RedirectResponse(f"/?deleted={quote(name)}", status_code=303)


@router.get(PREFIX + "/{project_id}")
def open_project(project_id: str):
    return RedirectResponse(f"{PREFIX}/{project_id}/info", status_code=303)


# ---------------------------------------------------------------- 项目信息


def info_values(project: IndoorAirProject, prefix: str = "") -> dict[str, str]:
    info = project.info
    values = {
        "report_no": models.split_report_no(prefix, info.report_no),  # 录入框只显示前缀后面的部分
        "project_name": info.project_name,
        "project_address": info.project_address,
        "client": info.client,
        "inspectors": "、".join(info.inspectors),
        "test_date": fmt(info.test_date),
        "analysis_date": fmt(info.analysis_date),
        "report_date": fmt(info.report_date),
        "building_class": "" if info.building_class is None else info.building_class.name,
        "temp_c": fmt(project.environment.temp_c),
        "pressure_kpa": fmt(project.environment.pressure_kpa),
    }
    for attr, _ in PARTICIPANT_ROLES:
        values[f"participant_{attr}"] = getattr(info.participants, attr)
    return values


def _info_page(request, project, values, errors, status_code=200):
    return project_page(
        request,
        project,
        "info",
        "info.html",
        status_code=status_code,
        values=values,
        errors=errors,
        participant_roles=PARTICIPANT_ROLES,
        report_no_prefix=models.report_no_prefix(settings_of(request)),
    )


@router.get(PREFIX + "/{project_id}/info")
def info_page(request: Request, project_id: str):
    project = load_project(request, project_id)
    return _info_page(request, project, info_values(project, models.report_no_prefix(settings_of(request))), {})


@router.post(PREFIX + "/{project_id}/info")
async def save_info(request: Request, project_id: str):
    project = load_project(request, project_id)
    f = FormReader(await request.form())
    info = project.info
    test_date, analysis_date, report_date = f.date("test_date"), f.date("analysis_date"), f.date("report_date")
    temp_c = f.decimal("temp_c")
    pressure = f.decimal("pressure_kpa", positive=True)
    building_class = f.text("building_class")
    if building_class and building_class not in BUILDING_CLASSES:
        f.errors["building_class"] = "请选择Ⅰ类或Ⅱ类"
    if f.errors:
        return _info_page(request, project, f.raw(), f.errors, status_code=400)

    info.report_no = models.join_report_no(models.report_no_prefix(settings_of(request)), f.text("report_no"))
    info.project_name = f.text("project_name")
    info.project_address = f.text("project_address")
    info.client = f.text("client")
    for attr, _ in PARTICIPANT_ROLES:
        setattr(info.participants, attr, f.text(f"participant_{attr}"))
    info.inspectors = split_names(f.text("inspectors"))
    info.test_date, info.analysis_date, info.report_date = test_date, analysis_date, report_date
    info.building_class = BUILDING_CLASSES.get(building_class)
    project.environment.temp_c = temp_c
    project.environment.pressure_kpa = pressure
    store(request).save(project)
    return saved_redirect(project, "info")


# ---------------------------------------------------------------- 房间布点


@dataclass
class RoomRow:
    orig: str  # 原来在房间列表中的位置；读数跟着它走（新加的行为空）
    name: str
    area: str
    points: str  # 手动设置的点数
    has_readings: bool = False
    errors: dict[str, str] = field(default_factory=dict)


def _bands_with_rooms(rooms: list[Room]) -> set[str]:
    bands = set()
    for room in rooms:
        if room.area_band in AREA_BAND_KEYS:
            bands.add(room.area_band)
    return bands


def _rooms_page(request, project, rows, bands, errors=None, status_code=200):
    return project_page(
        request,
        project,
        "rooms",
        "rooms.html",
        status_code=status_code,
        rows=rows,
        selected_bands=set(bands),
        locked_bands=_bands_with_rooms(project.rooms),
        area_bands=AREA_BANDS,
        manual_area=MANUAL_POINTS_AREA,
        band_points=BAND_POINTS,
        errors=errors or [],
    )


@router.get(PREFIX + "/{project_id}/rooms")
def rooms_page(request: Request, project_id: str):
    project = load_project(request, project_id)
    rows = [
        RoomRow(str(i), r.name, r.area_band or "", fmt(r.points_override), any(v for v in r.readings.values()))
        for i, r in enumerate(project.rooms)
    ]
    return _rooms_page(request, project, rows, project.sampling_bands)


@router.post(PREFIX + "/{project_id}/rooms")
async def save_rooms(request: Request, project_id: str):
    project = load_project(request, project_id)
    form = await request.form()
    origs, names, areas, points = (form.getlist(k) for k in ("room_orig", "room_name", "room_area", "room_points"))
    if not len(origs) == len(names) == len(areas) == len(points):
        raise HTTPException(400, "提交的房间数据不完整，请刷新页面后重试")

    rows: list[RoomRow] = []
    rooms: list[Room] = []
    used: set[int] = set()
    has_error = False
    for orig, name, area_text, points_text in zip(origs, names, areas, points):
        name = name.strip()
        if not (name or area_text.strip() or points_text.strip()):
            continue  # 完全空着的行不保存
        row = RoomRow(orig, name, area_text, points_text)
        try:
            area = parse_area_band(area_text)  # 下拉框提交面积档的键；也认档位文字和面积数字
        except ValueError as e:
            row.errors["area"], area = str(e), None
        try:
            override = parse_int(points_text, minimum=1)
        except FieldError as e:
            row.errors["points"], override = str(e), None
        has_error |= bool(row.errors)
        # 读数跟着原来的房间走：调整顺序、改名、删除房间都不会让读数错位（indoor-air.md §8）
        readings = {}
        if orig.isdigit() and int(orig) < len(project.rooms) and int(orig) not in used:
            used.add(int(orig))
            readings = project.rooms[int(orig)].readings
        row.has_readings = any(v for v in readings.values())
        rows.append(row)
        rooms.append(Room(name, area, override, readings))

    selected = set(form.getlist("band")) & set(AREA_BAND_KEYS)
    if has_error:
        return _rooms_page(request, project, rows, selected, ["有输入格式不对，请按红色提示修改后再保存"], 400)

    project.rooms = rooms
    # 有房间的面积档必须勾选（报告抽样数量表）：页面上已锁定，这里再保证一次
    selected |= _bands_with_rooms(rooms)
    project.sampling_bands = [key for key in AREA_BAND_KEYS if key in selected]
    store(request).save(project)
    return saved_redirect(project, "rooms")


@router.get("/api/indoor-air/points")
def points_api(band: str = "", override: str = ""):
    """房间布点页实时显示点数：{"points": 点数或 null, "band": 面积档, "message": 提示}。
    band 为面积档的键（也认档位文字、面积数字）。"""
    try:
        band_value = parse_area_band(band)
        override_value = parse_int(override, minimum=1)
    except (FieldError, ValueError) as e:
        return JSONResponse({"points": None, "band": None, "message": str(e), "error": True})
    if band_value is None and override_value is None:
        return JSONResponse({"points": None, "band": None, "message": "", "error": False})
    room = Room("", band_value, override_value)
    count, note = room_point_info(room)
    return JSONResponse({"points": count, "band": band_value, "message": note, "error": count is None})


# ---------------------------------------------------------------- 检测数据


@dataclass
class DataRoom:
    index: int
    name: str
    count: int | None
    message: str
    points: list[tuple[int, str]]  # (测点编号, 测点名称)
    stored: dict[str, int]  # 各项目已保存的读数个数（与点数不同时提示）


def _layout_signature(rooms: list[Room]) -> str:
    """房间布点的"指纹"。检测数据页提交时核对，防止在别的窗口改了房间后读数错位。"""
    return "|".join(f"{room.name}:{room_point_info(room)[0]}" for room in rooms)


def _data_rooms(project: IndoorAirProject) -> list[DataRoom]:
    result = []
    number = 0
    for i, room in enumerate(project.rooms):
        count, message = room_point_info(room)
        points = []
        for j in range(count or 0):
            number += 1
            points.append((number, room.name if count == 1 else f"{room.name}{j + 1}号点"))
        stored = {key: len(values) for key, values in room.readings.items()}
        result.append(DataRoom(i, room.name or f"第 {i + 1} 个房间", count, message, points, stored))
    return result


def data_values(project: IndoorAirProject) -> dict[str, str]:
    values: dict[str, str] = {}
    for i, room in enumerate(project.rooms):
        for key, readings in room.readings.items():
            for j, v in enumerate(readings):
                values[f"r-{i}-{key}-{j}"] = fmt(v)
    for key, bo in project.blank_outdoor.items():
        values[f"bo-{key}-blank"], values[f"bo-{key}-outdoor"] = (fmt(v) for v in bo.values)
    for group, c in project.chromatograms.items():
        values[f"chrom-{group}-blank"], values[f"chrom-{group}-outdoor"] = c.blank, c.outdoor
    return values


def _data_page(request, project, values, errors, messages=None, status_code=200):
    rooms = _data_rooms(project)
    return project_page(
        request,
        project,
        "data",
        "data.html",
        status_code=status_code,
        values=values,
        errors=errors,
        messages=messages or [],
        rooms=rooms,
        pollutants=POLLUTANTS,
        Method=Method,
        chrom_groups=CHROMATOGRAM_GROUPS,
        chrom_names=CHROMATOGRAM_NAMES,
        layout=_layout_signature(project.rooms),
        outdoor_number=sum(len(r.points) for r in rooms) + 1,  # 室外样品编号 = 测点数 + 1（与原始记录表一致）
    )


@router.get(PREFIX + "/{project_id}/data")
def data_page(request: Request, project_id: str):
    project = load_project(request, project_id)
    return _data_page(request, project, data_values(project), {})


@router.post(PREFIX + "/{project_id}/data")
async def save_data(request: Request, project_id: str):
    project = load_project(request, project_id)
    form = await request.form()
    if form.get("layout") != _layout_signature(project.rooms):
        return _data_page(
            request,
            project,
            data_values(project),
            {},
            ["房间布点在打开本页之后被修改过，本次录入没有保存。请核对后重新录入。"],
            status_code=409,
        )
    f = FormReader(form)
    readings: list[dict[str, list[Decimal | None]]] = []
    for i, room in enumerate(project.rooms):
        count, _ = room_point_info(room)
        if count is None:  # 点数未确定的房间没有输入框，原有读数不动
            readings.append(room.readings)
            continue
        room_readings = {}
        for p in POLLUTANTS:
            values = [f.decimal(f"r-{i}-{p.key}-{j}") for j in range(count)]
            if any(v is not None for v in values):
                room_readings[p.key] = values
        readings.append(room_readings)
    blank_outdoor = {}
    for p in POLLUTANTS:
        if p.method is Method.RADON:
            continue
        blank, outdoor = f.decimal(f"bo-{p.key}-blank"), f.decimal(f"bo-{p.key}-outdoor")
        if blank is not None or outdoor is not None:
            cls = SpectroBlankOutdoor if p.method is Method.SPECTRO else GCBlankOutdoor
            blank_outdoor[p.key] = cls(blank, outdoor)
    if f.errors:
        return _data_page(
            request, project, f.raw(), f.errors, ["有输入格式不对，请按红色提示修改后再保存"], status_code=400
        )
    for room, room_readings in zip(project.rooms, readings):
        room.readings = room_readings
    project.blank_outdoor = blank_outdoor
    project.chromatograms = {
        group: Chromatogram(f.text(f"chrom-{group}-blank"), f.text(f"chrom-{group}-outdoor"))
        for group in CHROMATOGRAM_NAMES
    }
    store(request).save(project)
    return RedirectResponse(
        f"{PREFIX}/{project.id}/data?saved=1{_tab_fragment(form.get('tab'))}", status_code=303
    )


def _tab_fragment(tab) -> str:
    return f"#{tab}" if isinstance(tab, str) and tab in {p.key for p in POLLUTANTS} else ""


# ---------------------------------------------------------------- 仪器与分析参数（项目参数页、设置页共用）


def params_values(params: dict[str, Params]) -> dict[str, str]:
    values: dict[str, str] = {}
    for key, p in params.items():
        values[f"p-{key}-model"] = p.instrument.model
        values[f"p-{key}-serial"] = p.instrument.serial
        if isinstance(p, SpectroParams):
            values[f"p-{key}-factor"] = fmt(p.factor)
            values[f"p-{key}-volume"] = fmt(p.volume_l)
            values[f"p-{key}-curve_date"] = fmt(p.curve_date)
        elif isinstance(p, GCParams):
            values[f"p-{key}-volume"] = fmt(p.volume_l)
            values[f"p-{key}-curve_date"] = fmt(p.curve_date)
            values[f"p-{key}-desorber_model"] = p.desorber.model
            values[f"p-{key}-desorber_serial"] = p.desorber.serial
    return values


def parse_params(f: FormReader) -> dict[str, Params]:
    """表单 → 各检测项目参数。计算因子、采样体积必须填写且大于 0；格式错误记录在 f.errors。"""
    params: dict[str, Params] = {}
    for p in POLLUTANTS:
        k = f"p-{p.key}"
        instrument = Instrument(f.text(f"{k}-model"), f.text(f"{k}-serial"))
        if p.method is Method.RADON:
            params[p.key] = RadonParams(instrument)
        elif p.method is Method.SPECTRO:
            params[p.key] = SpectroParams(
                factor=f.decimal(f"{k}-factor", required=True, positive=True),
                volume_l=f.decimal(f"{k}-volume", required=True, positive=True),
                curve_date=f.date(f"{k}-curve_date"),
                instrument=instrument,
            )
        else:
            params[p.key] = GCParams(
                volume_l=f.decimal(f"{k}-volume", required=True, positive=True),
                curve_date=f.date(f"{k}-curve_date"),
                instrument=instrument,
                desorber=Instrument(f.text(f"{k}-desorber_model"), f.text(f"{k}-desorber_serial")),
            )
    return params


def _params_page(request, project, values, errors, status_code=200):
    defaults = params_values(models.default_params(settings_of(request)))
    differs = {name for name, value in values.items() if name in defaults and value != defaults[name]}
    return project_page(
        request,
        project,
        "params",
        "params.html",
        status_code=status_code,
        values=values,
        errors=errors,
        differs=differs,
        pollutants=POLLUTANTS,
        Method=Method,
        reset=request.query_params.get("reset") == "1",
    )


@router.get(PREFIX + "/{project_id}/params")
def params_page(request: Request, project_id: str):
    project = load_project(request, project_id)
    return _params_page(request, project, params_values(project.params), {})


@router.post(PREFIX + "/{project_id}/params")
async def save_params(request: Request, project_id: str):
    project = load_project(request, project_id)
    f = FormReader(await request.form())
    params = parse_params(f)
    if f.errors:
        return _params_page(request, project, f.raw(), f.errors, status_code=400)
    project.params = params
    store(request).save(project)
    return saved_redirect(project, "params")


@router.post(PREFIX + "/{project_id}/params/reset")
def reset_params(request: Request, project_id: str):
    project = load_project(request, project_id)
    project.params = models.default_params(settings_of(request))
    store(request).save(project)
    return RedirectResponse(f"{PREFIX}/{project.id}/params?reset=1", status_code=303)


# ---------------------------------------------------------------- 预览与导出


@dataclass
class Problem:
    message: str
    page: str
    link: str
    page_name: str


@dataclass
class Check:
    """预览页的检查结果。"""

    input_errors: list[Problem]  # 录入数据的问题：两种文件都不能导出
    report_errors: list[Problem]  # 只影响检验检测报告的问题（公司信息、仪器编号等）
    raw_errors: list[Problem]  # 只影响原始记录表的问题（公司名称）
    warnings: list[str]  # 超标提示
    notices: list[str]  # 其他提示（Logo 未配置等）
    result: calc.ProjectResult | None

    @property
    def raw_ok(self) -> bool:
        return not self.input_errors and not self.raw_errors

    @property
    def report_ok(self) -> bool:
        return not self.input_errors and not self.report_errors


def _problem(project: IndoorAirProject, message: str) -> Problem:
    page = page_of_error(message)
    names = dict(PAGES) | {"settings": "设置"}
    return Problem(message, page, error_link(project, page), names[page])


def check_project(request: Request, project: IndoorAirProject) -> Check:
    settings = settings_of(request)
    input_errors = models.validate(project)
    report_errors, notices = report.report_problems(project, settings, data_dir(request))
    report_errors = [e for e in report_errors if e not in input_errors]
    raw_errors = [] if settings.company.strip() else ["本机设置未填写公司名称"]
    result, warnings = None, []
    if not input_errors:
        result = calc.calculate(project)
        warnings = calc.exceedances(project, result)
    return Check(
        [_problem(project, e) for e in input_errors],
        [_problem(project, e) for e in report_errors],
        [_problem(project, e) for e in raw_errors],
        warnings,
        notices,
        result,
    )


def result_table(project: IndoorAirProject, result: calc.ProjectResult) -> dict:
    """预览用的结果表：按房间取值，按各项目保留位数修约（与报告一致）；超标的标出。"""
    bc = project.info.building_class
    rows = []
    for i, room in enumerate(project.rooms):
        numbers = [p.number for p in result.points if p.room_index == i]
        cells = []
        for p in POLLUTANTS:
            value = result.pollutants[p.key].room_values[i]
            cells.append({"text": str(round_to(value, p.decimals)), "over": value > p.limits[bc]})
        label = f"{numbers[0]}" if len(numbers) == 1 else f"{numbers[0]}～{numbers[-1]}"
        rows.append({"numbers": label, "name": room.name, "points": len(numbers), "cells": cells})
    outdoor = []
    for p in POLLUTANTS:
        value = result.pollutants[p.key].outdoor_value
        outdoor.append("/" if value is None else str(round_to(value, p.decimals)))
    return {
        "limits": [f"≤{p.limits[bc]}" for p in POLLUTANTS],
        "rows": rows,
        "outdoor_number": len(result.points) + 1,
        "outdoor": outdoor,
    }


@router.get(PREFIX + "/{project_id}/preview")
def preview_page(request: Request, project_id: str, error: str = ""):
    project = load_project(request, project_id)
    return _preview(request, project, [error] if error else [])


def _preview(request, project, export_errors: list[str], status_code=200):
    checked = check_project(request, project)
    table = result_table(project, checked.result) if checked.result else None
    return project_page(
        request,
        project,
        "preview",
        "preview.html",
        status_code=status_code,
        check=checked,
        table=table,
        pollutants=POLLUTANTS,
        export_errors=export_errors,
        raw_name=raw_records.raw_records_filename(project),
        report_name=report.report_filename(project),
    )


def _export_raw(request, project, result) -> Path:
    return raw_records.write_raw_records(project, result, settings_of(request).company, output_dir(request))


def _export_report(request, project, result) -> Path:
    out = report.write_report(project, result, settings_of(request), output_dir(request), data_dir(request))
    return out.path


@router.get(PREFIX + "/{project_id}/export/{kind}")
def export(request: Request, project_id: str, kind: str):
    """下载原始记录表（raw）、检验检测报告（report）或两者打包（zip）；文件同时保存到 output/。"""
    if kind not in ("raw", "report", "zip"):
        raise HTTPException(404, "没有这种导出文件")
    project = load_project(request, project_id)
    try:
        result = calc.calculate(project)
        paths = []
        if kind in ("raw", "zip"):
            paths.append(_export_raw(request, project, result))
        if kind in ("report", "zip"):
            paths.append(_export_report(request, project, result))
    except models.ValidationError as e:
        return _preview(request, project, e.errors, status_code=400)
    except ValueError as e:
        return _preview(request, project, [str(e)], status_code=400)
    if kind != "zip":
        return FileResponse(paths[0], headers=download_headers(paths[0].name))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in paths:
            zf.write(path, path.name)
    name = paths[0].name.removesuffix("_原始记录表.xlsx") + "_原始记录表与报告.zip"
    (output_dir(request) / name).write_bytes(buffer.getvalue())
    return Response(
        buffer.getvalue(),
        media_type="application/zip",
        headers=download_headers(name),
    )


def download_headers(name: str) -> dict[str, str]:
    """下载文件名：中文名用 filename*（RFC 6266），另给一个纯 ASCII 的 filename 供不认 filename* 的浏览器使用。"""
    fallback = "".join(c if c.isascii() and c.isprintable() and c not in '"\\' else "_" for c in name)
    return {"Content-Disposition": f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(name)}"}
