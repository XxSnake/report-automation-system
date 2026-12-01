"""后台运行：已在运行就不重复启动；页面上的“退出系统”能结束服务。"""

from __future__ import annotations

import socket
import time

import pytest
from fastapi.testclient import TestClient

from reportgen.web import __main__ as launcher
from reportgen.web.app import APP_ID, create_app


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_health_reports_app_and_data_dir(tmp_path):
    client = TestClient(create_app(tmp_path / "data", tmp_path / "out", allowed_hosts=["testserver"]))
    assert client.get("/api/health").json() == {"app": APP_ID, "data_dir": str((tmp_path / "data").resolve())}


def test_shutdown_calls_server_and_rejects_cross_site(tmp_path):
    app = create_app(tmp_path / "data", tmp_path / "out", allowed_hosts=["testserver"])
    client = TestClient(app)
    assert client.post("/api/shutdown").status_code == 409  # 不是由 serve() 启动时不能从页面退出
    calls = []
    app.state.request_shutdown = lambda: calls.append(1)
    assert client.post("/api/shutdown", headers={"Origin": "http://evil.example"}).status_code == 403
    assert calls == []
    assert client.post("/api/shutdown", headers={"Origin": "http://testserver"}).json() == {"ok": True}
    assert calls == [1]


def test_exit_button_on_every_page(tmp_path):
    client = TestClient(create_app(tmp_path / "data", tmp_path / "out", allowed_hosts=["testserver"]))
    for path in ("/", "/settings"):
        assert 'id="exit-app"' in client.get(path).text


def test_launch_starts_once_then_reuses_and_exits(tmp_path, capsys):
    """真实启动一次后台服务：第一次启动、第二次直接复用、退出后进程结束、再启动仍用同一端口。"""
    port = _free_port()
    data, out = tmp_path / "data", tmp_path / "out"
    try:
        assert launcher.launch(data, out, port, open_browser=False) == 0
        assert "已在后台运行" in capsys.readouterr().out
        assert launcher.find_running(data, port) == port
        assert launcher.launch(data, out, port, open_browser=False) == 0  # 再双击一次
        assert "系统已在运行" in capsys.readouterr().out
        assert launcher.find_running(tmp_path / "other", port) is None  # 别的 data 目录不算

        _shutdown(port)
        _wait(lambda: launcher._health(port) is None)
        assert launcher.launch(data, out, port, open_browser=False) == 0  # 退出后马上重开，端口不变
        assert launcher.find_running(data, port) == port
    finally:
        for p in range(port, port + launcher.PORT_RANGE):
            if launcher._health(p):
                _shutdown(p)


def _shutdown(port: int) -> None:
    import urllib.request

    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/shutdown", method="POST", headers={"Origin": f"http://127.0.0.1:{port}"}
    )
    urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5).read()


def _wait(condition, timeout: float = 10) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.1)
    pytest.fail("等待超时")
