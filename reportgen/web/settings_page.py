"""设置页：公司信息、Logo（各报告类型共用）；报告编号前缀、仪器编号、默认参数按报告类型分区。
写入本机 data/settings.json。室内空气的输入框名称与原来相同，已有的设置文件不受影响；
低应变的输入框带 pile_ 前缀、静载带 static_ 前缀、浅层平板载荷带 plate_ 前缀（仪器与静载共用），
表单中没有这些输入框时不改动该类型的设置。"""

from __future__ import annotations

import io
import json
import posixpath
import re
import shutil
import zipfile
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from starlette.datastructures import UploadFile

from reportgen.common.settings import (
    COMPANY_FIELDS,
    LOGO_FIELDS,
    SETTINGS_FILE,
    Settings,
    save_settings,
    settings_from_dict,
)
from reportgen.report_types.indoor_air import models
from reportgen.report_types.indoor_air.report import REPORT_INSTRUMENTS, report_instruments, set_report_instruments
from reportgen.report_types.indoor_air.standards import POLLUTANTS, Method
from reportgen.report_types.pile_low_strain import models as pile_models
from reportgen.report_types.pile_static_load import models as static_models
from reportgen.report_types.plate_load import models as plate_models

from .forms import FormReader
from .indoor_air import params_values, parse_params
from .templating import data_dir, render, settings_of

router = APIRouter()

# Logo 文件保存为 data/ 下的固定文件名（扩展名随上传的图片）
LOGO_FILES = {"cover_logo": "logo_cover", "header_logo": "logo_header"}
LOGO_MAX_BYTES = 5 * 1024 * 1024
# 文件头 → 扩展名。只接受 Word 能嵌入的常见图片格式
_IMAGE_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", ".png"),
    (b"\xff\xd8\xff", ".jpg"),
    (b"GIF87a", ".gif"),
    (b"GIF89a", ".gif"),
    (b"BM", ".bmp"),
)


def image_extension(content: bytes) -> str | None:
    for signature, ext in _IMAGE_SIGNATURES:
        if content.startswith(signature):
            return ext
    return None


def settings_values(settings: Settings) -> dict[str, str]:
    values = {name: getattr(settings, name) for name, _ in COMPANY_FIELDS}
    values["report_no_prefix"] = models.report_no_prefix(settings)
    fixed = report_instruments(settings)
    for key, _ in REPORT_INSTRUMENTS:
        values[f"instrument_{key}"] = fixed.get(key, "")
    model, serial = pile_models.instrument(settings)
    values |= {
        "pile_report_no_prefix": pile_models.report_no_prefix(settings),
        "pile_instrument_model": model,
        "pile_instrument_serial": serial,
        "static_report_no_prefix": static_models.report_no_prefix(settings),
        "plate_report_no_prefix": plate_models.report_no_prefix(settings),
    }
    for i, g in enumerate(static_models.dial_gauges(settings)):
        values |= {f"static_gauge_spec-{i}": g.spec, f"static_gauge_serial-{i}": g.serial}
    for i, j in enumerate(static_models.jack_sets(settings)):
        values |= {f"static_jack_spec-{i}": j.jack_spec, f"static_pgauge_spec-{i}": j.gauge_spec,
                   f"static_jack_serial-{i}": j.serial}
    return values | params_values(models.default_params(settings))


# 静载的百分表、千斤顶及压力表：设置页每类列出已有的，另留一行空白；页面上可以“添加一行”、删除行、从 Excel 粘贴多行，
# 行数不限（用户 2026-12-07：百分表比较多）。行号由页面按顺序编，删除行后可能不连续，读取时按行号排序。
_ROW_RE = re.compile(r"-(\d+)$")


def row_indexes(keys, prefix: str) -> list[int]:
    """表单（或页面值）中某一列出现的全部行号，从小到大。"""
    found = set()
    for key in keys:
        if key.startswith(prefix + "-"):
            m = _ROW_RE.search(key)
            if m and key == f"{prefix}-{m.group(1)}":
                found.add(int(m.group(1)))
    return sorted(found)


def _rows_for_page(values: dict, prefix: str, blank: bool) -> list[int]:
    """页面上要显示的行号：已有的各行，blank 为真时再加一行空白。"""
    rows = row_indexes(values, prefix)
    if blank or not rows:
        rows.append(rows[-1] + 1 if rows else 0)
    return rows


def parse_static_instruments(f: FormReader):
    """设置页静载分区的百分表、千斤顶及压力表（空行忽略）。编号重复、有规格没编号时记到 f.errors。"""
    gauges, jacks, seen = [], [], {}
    for i in row_indexes(f.form.keys(), "static_gauge_serial"):
        spec, serial = f.text(f"static_gauge_spec-{i}"), f.text(f"static_gauge_serial-{i}")
        if serial:
            if serial in seen:
                f.errors[f"static_gauge_serial-{i}"] = f"编号“{serial}”重复"
            seen[serial] = True
            gauges.append(static_models.DialGauge(spec, serial))
        elif spec:
            f.errors[f"static_gauge_serial-{i}"] = "请填写编号（不用的行把规格也清空，或者删除这一行）"
    seen = {}
    for i in row_indexes(f.form.keys(), "static_jack_serial"):
        # 千斤顶和压力表共用一个仪器编号（用户 2026-12-07）
        jack_spec, gauge_spec = f.text(f"static_jack_spec-{i}"), f.text(f"static_pgauge_spec-{i}")
        serial = f.text(f"static_jack_serial-{i}")
        if serial:
            if serial in seen:
                f.errors[f"static_jack_serial-{i}"] = f"编号“{serial}”重复"
            seen[serial] = True
            jacks.append(static_models.JackSet(jack_spec, gauge_spec, serial))
        elif jack_spec or gauge_spec:
            f.errors[f"static_jack_serial-{i}"] = "请填写编号（不用的行把规格也清空，或者删除这一行）"
    return gauges, jacks


def _page(request: Request, settings: Settings, values, errors, status_code=200, import_error: str = ""):
    # 保存出错时按提交的行显示（不另加空行，行号与错误提示对应）；正常打开时另加一行空白
    blank = not errors
    root = data_dir(request)
    logos = {}
    for name, label in LOGO_FIELDS:
        path = settings.logo_path(name, root)
        logos[name] = {
            "label": label,
            "configured": path is not None,
            "exists": path is not None and path.is_file(),
            "file": getattr(settings, name),
        }
    return render(
        request,
        "settings.html",
        status_code=status_code,
        values=values,
        errors=errors,
        company_fields=COMPANY_FIELDS,
        report_instruments=REPORT_INSTRUMENTS,
        logos=logos,
        pollutants=POLLUTANTS,
        Method=Method,
        differs=set(),
        settings_file=(root / "settings.json").resolve(),
        saved=request.query_params.get("saved") == "1",
        imported=request.query_params.get("imported") == "1",
        import_error=import_error,
        static_gauge_rows=_rows_for_page(values, "static_gauge_serial", blank),
        static_jack_rows=_rows_for_page(values, "static_jack_serial", blank),
    )


@router.get("/settings")
def settings_page(request: Request):
    settings = settings_of(request)
    return _page(request, settings, settings_values(settings), {})


@router.post("/settings")
async def save_settings_route(request: Request):
    settings = settings_of(request)
    form = await request.form()
    f = FormReader(form)
    params = parse_params(f)
    static_gauges, static_jacks = parse_static_instruments(f)

    root = data_dir(request)
    uploads: dict[str, tuple[bytes, str]] = {}
    for name, label in LOGO_FIELDS:
        upload = form.get(f"{name}_file")
        if not isinstance(upload, UploadFile) or not upload.filename:
            continue
        content = await upload.read()
        ext = image_extension(content)
        if ext is None:
            f.errors[f"{name}_file"] = f"{label}只能是 PNG、JPG、GIF 或 BMP 图片"
        elif len(content) > LOGO_MAX_BYTES:
            f.errors[f"{name}_file"] = f"{label}图片不能超过 5 MB"
        else:
            uploads[name] = (content, ext)
    if f.errors:
        return _page(request, settings, f.raw(), f.errors, status_code=400)

    for name, _ in COMPANY_FIELDS:
        setattr(settings, name, f.text(name))
    set_report_instruments(settings, **{key: f.text(f"instrument_{key}") for key, _ in REPORT_INSTRUMENTS})
    models.set_report_no_prefix(settings, f.text("report_no_prefix"))
    models.set_default_params(settings, params)
    if "pile_report_no_prefix" in form:  # 低应变分区（旧页面或只提交室内空气时不改动）
        pile_models.set_report_no_prefix(settings, f.text("pile_report_no_prefix"))
        pile_models.set_instrument(settings, f.text("pile_instrument_model"), f.text("pile_instrument_serial"))
    if "static_report_no_prefix" in form:  # 静载分区
        static_models.set_report_no_prefix(settings, f.text("static_report_no_prefix"))
        static_models.set_instruments(settings, static_gauges, static_jacks)
    if "plate_report_no_prefix" in form:  # 浅层平板载荷分区（仪器与静载共用，只有报告编号前缀）
        plate_models.set_report_no_prefix(settings, f.text("plate_report_no_prefix"))

    root.mkdir(parents=True, exist_ok=True)
    for name, _ in LOGO_FIELDS:
        if name in uploads or form.get(f"{name}_remove"):
            _remove_managed_logo(settings, name, root)
            setattr(settings, name, "")
        if name in uploads:
            content, ext = uploads[name]
            filename = LOGO_FILES[name] + ext
            (root / filename).write_bytes(content)
            setattr(settings, name, filename)
    save_settings(settings, root)
    return RedirectResponse("/settings?saved=1", status_code=303)


IMPORT_MAX_BYTES = 30 * 1024 * 1024  # 本机设置 zip 的大小上限
_SETTINGS_MAX_BYTES = 1024 * 1024


def read_settings_zip(content: bytes) -> tuple[Settings, dict[str, tuple[bytes, str]]]:
    """读取“本机设置.zip”：其中的 settings.json，以及它引用的封面、页眉 Logo。

    返回 (设置, {Logo 字段: (图片内容, 扩展名)})。zip 只当数据读取：只找 settings.json 和它引用的图片，
    不解压其他文件，路径不能跳出 settings.json 所在的文件夹。格式不对时抛出 ValueError（中文提示）。
    """
    try:
        zf = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile:
        raise ValueError("这不是有效的 zip 文件，请选择之前保存的“本机设置.zip”") from None
    with zf:
        entries = {i.filename: i for i in zf.infolist() if not i.is_dir() and not i.filename.startswith("__MACOSX/")}
        candidates = [name for name in entries if posixpath.basename(name) == SETTINGS_FILE]
        if not candidates:
            raise ValueError(f"zip 里没有 {SETTINGS_FILE}，请选择之前保存的“本机设置.zip”")
        if len(candidates) > 1:
            raise ValueError(f"zip 里有多个 {SETTINGS_FILE}，无法确定用哪一个")
        info = entries[candidates[0]]
        if info.file_size > _SETTINGS_MAX_BYTES:
            raise ValueError(f"{SETTINGS_FILE} 太大，不像是本机设置文件")
        try:
            doc = json.loads(zf.read(info).decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError(f"{SETTINGS_FILE} 内容格式不对") from None
        settings = settings_from_dict(doc)

        base = posixpath.dirname(info.filename)
        logos: dict[str, tuple[bytes, str]] = {}
        for name, label in LOGO_FIELDS:
            value = getattr(settings, name).strip().replace("\\", "/")
            if not value:
                continue
            target = posixpath.normpath(posixpath.join(base, value))
            if value.startswith("/") or target.startswith("../") or target not in entries:
                raise ValueError(f"zip 里找不到{label}图片“{value}”")
            logo = entries[target]
            if logo.file_size > LOGO_MAX_BYTES:
                raise ValueError(f"{label}图片不能超过 5 MB")
            data = zf.read(logo)
            ext = image_extension(data)
            if ext is None:
                raise ValueError(f"{label}“{value}”不是 PNG、JPG、GIF 或 BMP 图片")
            logos[name] = (data, ext)
    return settings, logos


@router.post("/settings/import")
async def import_settings_route(request: Request):
    """导入“本机设置.zip”：一次填好公司信息、Logo、固定仪器编号和默认参数。原有设置先备份。"""
    form = await request.form()
    upload = form.get("settings_zip")
    current = settings_of(request)

    def fail(message: str):
        return _page(request, current, settings_values(current), {}, status_code=400, import_error=message)

    if not isinstance(upload, UploadFile) or not upload.filename:
        return fail("请先选择“本机设置.zip”文件")
    content = await upload.read(IMPORT_MAX_BYTES + 1)
    if len(content) > IMPORT_MAX_BYTES:
        return fail("文件太大，不像是本机设置文件")
    try:
        imported, logos = read_settings_zip(content)
    except ValueError as e:
        return fail(str(e))

    root = data_dir(request)
    root.mkdir(parents=True, exist_ok=True)
    existing = root / SETTINGS_FILE
    if existing.exists():  # 覆盖前备份，导错了还能找回
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        shutil.copy2(existing, root / f"settings.backup-{stamp}.json")
    for name, _ in LOGO_FIELDS:
        _remove_managed_logo(current, name, root)
        setattr(imported, name, "")
        if name in logos:
            data, ext = logos[name]
            filename = LOGO_FILES[name] + ext
            (root / filename).write_bytes(data)
            setattr(imported, name, filename)
    save_settings(imported, root)
    return RedirectResponse("/settings?imported=1", status_code=303)


def _remove_managed_logo(settings: Settings, name: str, root) -> None:
    """删除由设置页保存的 Logo 文件（只删 data/ 下我们自己命名的文件，不动用户指定的其他路径）。"""
    current = getattr(settings, name)
    if current.startswith(LOGO_FILES[name] + ".") and "/" not in current and "\\" not in current:
        path = root / current
        if path.is_file():
            path.unlink()


@router.get("/settings/logo/{name}")
def logo(request: Request, name: str):
    if name not in LOGO_FILES:
        raise HTTPException(404)
    path = settings_of(request).logo_path(name, data_dir(request))
    if path is None or not path.is_file():
        raise HTTPException(404, "未配置 Logo")
    return FileResponse(path, headers={"Cache-Control": "no-store"})
