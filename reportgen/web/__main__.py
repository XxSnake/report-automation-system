"""启动录入界面：python -m reportgen.web

默认（桌面快捷方式、启动脚本用的方式）：**在后台运行，不占用窗口**（用户 2026-12-01 要求，防止误关窗口导致程序停止）。
- 系统已经在运行：直接打开浏览器，不重复启动（误关浏览器后再双击图标即可回来）；
- 系统在运行、但程序已更新（git pull 之后，后台还是旧程序）：先让旧服务退出，再启动新的（用户 2026-12-01 要求）；
- 没有运行：在后台启动服务（Windows 用 pythonw，没有窗口），等它就绪后打开浏览器，本命令随即结束。
- 退出：点页面右上角的“退出系统”，或关机。不开机自启。

python -m reportgen.web --foreground：在当前窗口运行（开发调试用，Ctrl+C 停止）。

只监听本机 127.0.0.1（其他电脑访问不到）。项目文件和本机设置在程序文件夹下的 data/，导出文件在 output/，
后台运行的日志在 logs/web.log。
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

import uvicorn

from reportgen.common.storage import PROJECT_ROOT

from .app import APP_ID, DEFAULT_DATA_DIR, DEFAULT_OUTPUT_DIR, create_app
from .version import code_version

HOST = "127.0.0.1"
DEFAULT_PORT = 8000
PORT_RANGE = 10  # 8000 被别的程序占用时，依次试 8001～8009
LOG_FILE = PROJECT_ROOT / "logs" / "web.log"
STARTUP_TIMEOUT = 30  # 秒：后台服务就绪的最长等待时间
STOP_TIMEOUT = 15  # 秒：程序更新后等旧服务退出的最长时间


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        # 与 uvicorn 一致：Linux/Mac 上刚退出的端口处于 TIME_WAIT 时仍可使用，否则重启后地址会变成 8001。
        # Windows 上 SO_REUSEADDR 含义不同（可抢占正在使用的端口），不设置。
        if os.name != "nt":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((HOST, port))
        except OSError:
            return False
        return True


def _health(port: int, timeout: float = 0.5) -> dict | None:
    """本机该端口上运行的本系统的信息（/api/health），不是本系统或没有运行时为 None。不走代理。"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://{HOST}:{port}/api/health", timeout=timeout) as r:
            info = json.loads(r.read().decode("utf-8"))
    except (OSError, ValueError):
        return None
    return info if isinstance(info, dict) and info.get("app") == APP_ID else None


def find_running(data_dir: Path, first_port: int = DEFAULT_PORT) -> int | None:
    """已经在运行、并且用同一个 data 目录的本系统所在的端口。"""
    want = str(Path(data_dir).resolve())
    for port in range(first_port, first_port + PORT_RANGE):
        info = _health(port)
        if info and info.get("data_dir") == want:
            return port
    return None


def choose_port(first_port: int = DEFAULT_PORT) -> int:
    for port in range(first_port, first_port + PORT_RANGE):
        if _port_free(port):
            return port
    raise SystemExit(f"端口 {first_port}～{first_port + PORT_RANGE - 1} 都被占用，请关闭占用的程序后重试")


def request_stop(port: int, timeout: float = 5) -> bool:
    """请本机该端口上的本系统退出（与页面上的“退出系统”相同）。成功发出请求时为 True。"""
    req = urllib.request.Request(
        f"http://{HOST}:{port}/api/shutdown", method="POST", headers={"Origin": f"http://{HOST}:{port}"}
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as r:
            return bool(json.loads(r.read().decode("utf-8")).get("ok"))
    except (OSError, ValueError):
        return False


def _wait_stopped(port: int, timeout: float = STOP_TIMEOUT) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _health(port) is None:
            return True
        time.sleep(0.2)
    return False


def url_for(port: int) -> str:
    return f"http://{HOST}:{port}/"


# ---------------------------------------------------------------- 在当前进程运行服务


def serve(data_dir: Path, output_dir: Path, port: int, open_browser: bool) -> None:
    app = create_app(data_dir, output_dir)
    server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=port, log_level="warning"))
    # 页面上的“退出系统”：让服务结束（返回响应之后）
    app.state.request_shutdown = lambda: setattr(server, "should_exit", True)
    if open_browser:
        def wait_and_open() -> None:
            for _ in range(100):
                if server.started:
                    webbrowser.open(url_for(port))
                    return
                time.sleep(0.1)
        threading.Thread(target=wait_and_open, daemon=True).start()
    server.run()


# ---------------------------------------------------------------- 后台启动


def _background_python() -> str:
    """后台服务用的 Python：Windows 上用 pythonw.exe（不弹出窗口）。"""
    exe = Path(sys.executable)
    if os.name == "nt":
        pythonw = exe.with_name("pythonw.exe")
        if pythonw.exists():
            return str(pythonw)
    return str(exe)


def start_background(data_dir: Path, output_dir: Path, port: int) -> subprocess.Popen:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    log = open(LOG_FILE, "a", encoding="utf-8")
    log.write(f"\n==== {time.strftime('%Y-%m-%d %H:%M:%S')} 启动，端口 {port} ====\n")
    log.flush()
    cmd = [
        _background_python(), "-m", "reportgen.web", "--foreground", "--no-browser",
        "--port", str(port), "--data", str(data_dir), "--output", str(output_dir),
    ]
    kwargs: dict = {"stdout": log, "stderr": subprocess.STDOUT, "stdin": subprocess.DEVNULL, "cwd": str(PROJECT_ROOT)}
    if os.name == "nt":
        # 脱离启动它的窗口：启动脚本的窗口关掉后服务仍在运行，也不另开窗口
        kwargs["creationflags"] = (
            subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        )
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(cmd, **kwargs)


def _log_tail(lines: int = 15) -> str:
    try:
        return "\n".join(LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except OSError:
        return ""


def launch(data_dir: Path, output_dir: Path, first_port: int, open_browser: bool) -> int:
    """确保系统在后台运行并打开浏览器。返回进程退出码（0 成功）。"""
    port = find_running(data_dir, first_port)
    if port is not None:
        info = _health(port) or {}
        if info.get("version") == code_version():
            print(f"  系统已在运行：{url_for(port)}")
            if open_browser:
                webbrowser.open(url_for(port))
            return 0
        # 后台还在运行更新之前的程序（更早的版本没有 version）：让它退出，再启动新的
        print("  程序已更新，正在重启后台服务……")
        if not (request_stop(port) and _wait_stopped(port)):
            print("  无法自动重启。请点页面右上角的“退出系统”，再双击图标启动。")
            if open_browser:
                webbrowser.open(url_for(port))
            return 1

    port = choose_port(first_port)
    proc = start_background(data_dir, output_dir, port)
    print("  正在启动检测报告自动生成系统……")
    deadline = time.monotonic() + STARTUP_TIMEOUT
    while time.monotonic() < deadline:
        if _health(port):
            print(f"  已在后台运行：{url_for(port)}")
            print("  可以关闭本窗口，不影响使用。需要退出时，点页面右上角的“退出系统”。")
            if open_browser:
                webbrowser.open(url_for(port))
            return 0
        if proc.poll() is not None:  # 后台服务启动失败
            # 可能是同时双击了两次，另一个已经抢先启动
            port = find_running(data_dir, first_port)
            if port is not None:
                if open_browser:
                    webbrowser.open(url_for(port))
                return 0
            print("  启动失败。日志（" + str(LOG_FILE) + "）最后几行：")
            print(_log_tail())
            return 1
        time.sleep(0.2)
    print(f"  启动超时（{STARTUP_TIMEOUT} 秒）。日志：{LOG_FILE}")
    print(_log_tail())
    return 1


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m reportgen.web", description="启动检测报告录入界面")
    parser.add_argument("--foreground", action="store_true", help="在当前窗口运行（Ctrl+C 停止），默认在后台运行")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="端口（默认 8000，被占用时自动换下一个）")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    parser.add_argument("--data", default=str(DEFAULT_DATA_DIR), help="项目和设置的目录（默认为程序文件夹下的 data）")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT_DIR), help="导出文件的目录（默认为程序文件夹下的 output）")
    args = parser.parse_args(argv)
    data_dir, output_dir = Path(args.data).resolve(), Path(args.output).resolve()

    if not args.foreground:
        raise SystemExit(launch(data_dir, output_dir, args.port, not args.no_browser))

    port = args.port if _port_free(args.port) else choose_port(args.port)
    if sys.stdout is not None:
        print()
        print("  检测报告自动生成系统已启动（前台运行）")
        print(f"  请在浏览器中打开：{url_for(port)}")
        print(f"  数据目录：{data_dir}")
        print("  按 Ctrl+C 或点页面上的“退出系统”即可停止")
        print()
    serve(data_dir, output_dir, port, open_browser=not args.no_browser)


if __name__ == "__main__":
    main()
