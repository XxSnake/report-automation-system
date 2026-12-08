"""Web 服务：create_app() 组装各页面。启动方式见 __main__.py（python -m reportgen.web）。"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import HTTPException
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from starlette.types import ASGIApp, Receive, Scope, Send

from reportgen.common.storage import PROJECT_ROOT

from . import home, indoor_air, pile_low_strain, pile_static_load, plate_load, settings_page
from .version import RUNNING_VERSION
from .templating import WEB_DIR, render

DEFAULT_DATA_DIR = PROJECT_ROOT / "data"  # 项目文件和本机设置
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "output"  # 导出文件
LOCAL_HOSTS = ("127.0.0.1", "localhost")
APP_ID = "reportgen"  # /api/health 返回，启动时据此判断端口上运行的是不是本系统


class LocalOnlyMiddleware:
    """只接受以本机地址访问的请求，并拒绝来自其他网站的提交。

    服务只监听 127.0.0.1，但浏览器里打开的其他网站仍可能向 localhost 发请求（跨站提交、DNS 重绑定），
    所以核对 Host；提交类请求（POST）带 Origin 时还要求与本站一致。
    """

    def __init__(self, app: ASGIApp, allowed_hosts: Iterable[str]):
        self.app = app
        self.allowed_hosts = set(allowed_hosts)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]}
            host = headers.get("host", "")
            hostname = urlsplit(f"//{host}").hostname or ""
            reason = None
            if hostname not in self.allowed_hosts:
                reason = "只能从本机访问（请用启动时显示的地址打开）"
            elif scope["method"] not in ("GET", "HEAD") and "origin" in headers:
                if urlsplit(headers["origin"]).netloc != host:
                    reason = "拒绝来自其他网站的提交"
            if reason:
                await PlainTextResponse(reason, status_code=403)(scope, receive, send)
                return
        await self.app(scope, receive, send)


def create_app(
    data_dir: Path | str = DEFAULT_DATA_DIR,
    output_dir: Path | str = DEFAULT_OUTPUT_DIR,
    allowed_hosts: Iterable[str] = LOCAL_HOSTS,
) -> FastAPI:
    """data_dir：项目文件和本机设置（data/）；output_dir：导出文件保存位置（output/，不入库）。"""
    app = FastAPI(title="检测报告自动生成系统", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.data_dir = Path(data_dir)
    app.state.output_dir = Path(output_dir)
    app.state.request_shutdown = None  # 由 __main__.serve 设置：让服务结束
    app.add_middleware(LocalOnlyMiddleware, allowed_hosts=allowed_hosts)
    app.mount("/static", StaticFiles(directory=str(WEB_DIR / "static")), name="static")
    app.include_router(home.router)
    app.include_router(indoor_air.router)
    app.include_router(pile_low_strain.router)
    app.include_router(pile_static_load.router)
    app.include_router(plate_load.router)
    app.include_router(settings_page.router)

    @app.get("/api/health")
    def health():
        """启动时检查“系统是否已在运行”：已运行就直接打开浏览器，不重复启动；
        version 为本服务启动时的程序版本，与硬盘上的程序不同时启动器会自动重启（程序已更新）。"""
        return {"app": APP_ID, "data_dir": str(Path(data_dir).resolve()), "version": RUNNING_VERSION}

    @app.post("/api/shutdown")
    def shutdown(request: Request):
        """页面上的“退出系统”：先返回响应，再让服务结束。"""
        stop = request.app.state.request_shutdown
        if stop is None:
            return JSONResponse({"ok": False, "message": "当前运行方式不支持从页面退出"}, status_code=409)
        return JSONResponse({"ok": True}, background=BackgroundTask(stop))

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        message = exc.detail if isinstance(exc.detail, str) else "请求有误"
        if exc.status_code == 404 and message == "Not Found":
            message = "页面不存在"
        return render(request, "error.html", status_code=exc.status_code, message=message)

    return app
