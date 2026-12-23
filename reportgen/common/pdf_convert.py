"""把生成的报告（docx）、原始记录表（xlsx）转成 PDF，供录入界面“在网页里预览”（用户 2026-12-07）。

版式问题（封面换行、表头掉在页末、首页溢出……）只有真正排版的程序才看得出来，所以预览用办公软件排版：
1. **WPS**（Windows，默认）：用户用 WPS 打开和打印报告，用它排版最一致；页眉“第 N 页 共 M 页”也由它算对。
   通过 PowerShell 调用 WPS 的自动化接口（`wps_to_pdf.ps1`，与 WPS预览检测.bat 同样的做法，用户实测通过）；
2. **LibreOffice**（备用；Mac、Linux，或 Windows 上没有 WPS 时）：基本一致，但“共 N 页”不重新计算、
   字体宽度略有不同时换行位置可能差一两个字。

导出和预览报告前，还用 WPS 排一次版判断“（此页以下无正文）”留不留（`measure_end_notes`，见 `end_note`）。

同一时间只转一份（WPS 不适合同时被几个请求调用）；每份最多等 TIMEOUT 秒（防止被 WPS 的弹窗挡住）。
环境变量 REPORTGEN_PREVIEW_BACKEND 可以指定 "wps" 或 "libreoffice"（测试和排查问题时用）。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

WPS = "wps"
LIBREOFFICE = "libreoffice"
BACKEND_NAMES = {WPS: "WPS", LIBREOFFICE: "LibreOffice"}
TIMEOUT = 120  # 秒
WPS_SCRIPT = Path(__file__).with_name("wps_to_pdf.ps1")
_LOCK = threading.Lock()


class PreviewError(Exception):
    """转换失败，消息是给用户看的中文说明。"""


# ---------------------------------------------------------------- 找可用的程序


def _wps_registered() -> bool:
    """Windows 注册表里有 WPS 文字的自动化接口（KWps.Application / Wps.Application）。"""
    if os.name != "nt":
        return False
    import winreg

    for prog_id in ("KWps.Application", "Wps.Application"):
        try:
            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, prog_id))
            return True
        except OSError:
            continue
    return False


def _soffice() -> str | None:
    for name in ("soffice", "libreoffice"):
        found = shutil.which(name)
        if found:
            return found
    candidates = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "LibreOffice" / "program" / "soffice.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "LibreOffice" / "program" / "soffice.exe",
        Path("/Applications/LibreOffice.app/Contents/MacOS/soffice"),
    ]
    return next((str(p) for p in candidates if p.is_file()), None)


def choose_backend() -> str | None:
    """用哪个程序转 PDF：WPS 优先，其次 LibreOffice；都没有时为 None。"""
    forced = os.environ.get("REPORTGEN_PREVIEW_BACKEND", "").strip().lower()
    if forced in (WPS, LIBREOFFICE):
        return forced
    if _wps_registered():
        return WPS
    if _soffice():
        return LIBREOFFICE
    return None


NO_BACKEND_MESSAGE = (
    "这台电脑上没有找到 WPS（或 LibreOffice），无法在网页里预览。可以直接下载文件，用 WPS 打开查看。"
)


# ---------------------------------------------------------------- 转换


def convert(src: Path, pdf: Path, backend: str | None = None) -> str:
    """把 src（.docx / .xlsx）转成 pdf，返回用的程序（WPS / LIBREOFFICE）。失败时抛出 PreviewError。"""
    backend = backend or choose_backend()
    if backend is None:
        raise PreviewError(NO_BACKEND_MESSAGE)
    pdf.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        if backend == WPS:
            _convert_wps(src, pdf)
        else:
            _convert_libreoffice(src, pdf)
    if not pdf.is_file() or pdf.stat().st_size == 0:
        raise PreviewError(f"{BACKEND_NAMES[backend]} 没有生成 PDF")
    return backend


def _run(cmd: list[str], what: str) -> subprocess.CompletedProcess:
    kwargs: dict = {"capture_output": True, "timeout": TIMEOUT, "stdin": subprocess.DEVNULL}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW  # 后台运行，不弹出黑色窗口
    try:
        return subprocess.run(cmd, **kwargs)
    except subprocess.TimeoutExpired:
        raise PreviewError(
            f"{what} 在 {TIMEOUT} 秒内没有完成，可能被弹窗（登录、升级等提示）挡住了。"
            "请看看任务栏上有没有 WPS 的窗口或提示，关掉后再试；也可以直接下载文件查看。"
        ) from None
    except OSError as e:
        raise PreviewError(f"无法启动 {what}：{e}") from None


def _output_text(proc: subprocess.CompletedProcess) -> str:
    raw = (proc.stdout or b"") + (proc.stderr or b"")
    for encoding in ("utf-8", "gbk"):
        try:
            return raw.decode(encoding).strip()
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace").strip()


def _convert_wps(src: Path, pdf: Path) -> None:
    kind = "sheet" if src.suffix.lower() == ".xlsx" else "doc"
    cmd = [
        "powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(WPS_SCRIPT),
        "-Src", str(src), "-Pdf", str(pdf), "-Kind", kind,
    ]
    proc = _run(cmd, "WPS")
    if proc.returncode != 0 or not pdf.is_file():
        detail = _output_text(proc) or f"退出码 {proc.returncode}"
        raise PreviewError(f"WPS 导出 PDF 失败：{detail}")


def measure_end_notes(src: Path) -> str:
    """让 WPS 排版 src（docx），判断每段“（此页以下无正文）”留不留（`end_note`），返回脚本的输出
    （COUNT=段数、REMOVE=要删的序号）。失败时抛出 PreviewError。"""
    cmd = [
        "powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(WPS_SCRIPT),
        "-Src", str(src), "-Kind", "notes",
    ]
    with _LOCK:
        proc = _run(cmd, "WPS")
    output = _output_text(proc)
    if proc.returncode != 0:
        raise PreviewError(f"WPS 排版测量失败：{output or f'退出码 {proc.returncode}'}")
    return output


def _convert_libreoffice(src: Path, pdf: Path) -> None:
    soffice = _soffice()
    if soffice is None:
        raise PreviewError(NO_BACKEND_MESSAGE)
    # 单独的配置目录：用户正开着 LibreOffice 时也能转换；放在临时目录下，下次接着用（第一次启动较慢）
    profile = Path(tempfile.gettempdir()) / "reportgen-libreoffice-profile"
    with tempfile.TemporaryDirectory() as out:
        cmd = [soffice, f"-env:UserInstallation={profile.as_uri()}", "--headless", "--norestore",
               "--convert-to", "pdf", "--outdir", out, str(src)]
        proc = _run(cmd, "LibreOffice")
        produced = Path(out) / (src.stem + ".pdf")
        if proc.returncode != 0 or not produced.is_file():
            detail = _output_text(proc) or f"退出码 {proc.returncode}"
            raise PreviewError(f"LibreOffice 导出 PDF 失败：{detail}")
        shutil.move(str(produced), str(pdf))
