"""页面模板（Jinja2）与各页面共用的小工具。"""

from __future__ import annotations

from pathlib import Path

from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from reportgen.common.settings import Settings, load_settings
from reportgen.common.storage import ProjectStore
from reportgen.report_types.indoor_air.models import IndoorAirProject, project_store

WEB_DIR = Path(__file__).parent
templates = Jinja2Templates(directory=str(WEB_DIR / "templates"))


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
