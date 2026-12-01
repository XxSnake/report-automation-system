"""页面模板（Jinja2）与各页面共用的小工具。"""

from __future__ import annotations

import hashlib
from pathlib import Path
from urllib.parse import quote

from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from reportgen.common.settings import Settings, load_settings
from reportgen.common.storage import ProjectStore
from reportgen.report_types.indoor_air.models import IndoorAirProject, project_store

WEB_DIR = Path(__file__).parent
templates = Jinja2Templates(directory=str(WEB_DIR / "templates"))


def static_url(name: str) -> str:
    """静态文件地址带上内容摘要（/static/app.js?v=…）：程序更新后浏览器自动取新文件，
    不会用缓存里的旧脚本（旧脚本配新页面时按钮会没反应）。"""
    path = WEB_DIR / "static" / name
    try:
        digest = hashlib.sha1(path.read_bytes()).hexdigest()[:10]
    except OSError:
        return f"/static/{name}"
    return f"/static/{name}?v={digest}"


templates.env.globals["static_url"] = static_url


def data_dir(request: Request) -> Path:
    return request.app.state.data_dir


def output_dir(request: Request) -> Path:
    return request.app.state.output_dir


def store(request: Request) -> ProjectStore[IndoorAirProject]:
    return project_store(data_dir(request))


def settings_of(request: Request) -> Settings:
    """每次请求都重新读取，设置页保存后立即生效。"""
    return load_settings(data_dir(request))


def render(request: Request, name: str, status_code: int = 200, **context) -> HTMLResponse:
    return templates.TemplateResponse(request, name, context, status_code=status_code)


def download_headers(name: str) -> dict[str, str]:
    """下载文件名：中文名用 filename*（RFC 6266），另给一个纯 ASCII 的 filename 供不认 filename* 的浏览器使用。"""
    fallback = "".join(c if c.isascii() and c.isprintable() and c not in '"\\' else "_" for c in name)
    return {"Content-Disposition": f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(name)}"}
