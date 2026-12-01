"""设置页：公司信息、Logo、固定仪器编号、各检测项目的默认参数。写入本机 data/settings.json。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from starlette.datastructures import UploadFile

from reportgen.common.settings import COMPANY_FIELDS, LOGO_FIELDS, Settings, save_settings
from reportgen.report_types.indoor_air import models
from reportgen.report_types.indoor_air.report import REPORT_INSTRUMENTS, report_instruments, set_report_instruments
from reportgen.report_types.indoor_air.standards import POLLUTANTS, Method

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
    fixed = report_instruments(settings)
    for key, _ in REPORT_INSTRUMENTS:
        values[f"instrument_{key}"] = fixed.get(key, "")
    return values | params_values(models.default_params(settings))


def _page(request: Request, settings: Settings, values, errors, status_code=200):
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
    models.set_default_params(settings, params)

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
