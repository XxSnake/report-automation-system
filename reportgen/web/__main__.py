"""启动录入界面：python -m reportgen.web

只监听本机 127.0.0.1（其他电脑访问不到），启动后打印访问地址并自动打开浏览器。
项目文件和本机设置在当前目录下的 data/，导出文件保存在 output/。请在仓库根目录运行。
"""

from __future__ import annotations

import argparse
import socket
import threading
import webbrowser
from pathlib import Path

import uvicorn

from .app import DEFAULT_OUTPUT_DIR, create_app
from reportgen.common.storage import DEFAULT_DATA_DIR

HOST = "127.0.0.1"


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((HOST, port))
        except OSError:
            return False
        return True


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m reportgen.web", description="启动检测报告录入界面")
    parser.add_argument("--port", type=int, default=8000, help="端口（默认 8000，被占用时自动换下一个）")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    parser.add_argument("--data", default=str(DEFAULT_DATA_DIR), help="项目和设置的目录（默认 data）")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT_DIR), help="导出文件的目录（默认 output）")
    args = parser.parse_args(argv)

    port = args.port
    while not _port_free(port):
        port += 1
        if port > args.port + 50:
            raise SystemExit("找不到可用的端口，请用 --port 指定")
    url = f"http://{HOST}:{port}/"
    print()
    print("  检测报告自动生成系统已启动")
    print(f"  请在浏览器中打开：{url}")
    print(f"  数据目录：{Path(args.data).resolve()}")
    print("  关闭本窗口（或按 Ctrl+C）即可停止")
    print()
    if not args.no_browser:
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    app = create_app(args.data, args.output)
    uvicorn.run(app, host=HOST, port=port, log_level="warning")


if __name__ == "__main__":
    main()
