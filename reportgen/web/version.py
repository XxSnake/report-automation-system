"""程序版本：reportgen 下全部程序文件（代码、页面模板、样式脚本、报告模板）内容的摘要。

后台服务启动时算一次（RUNNING_VERSION），在 /api/health 中报告；双击图标时启动器再按硬盘上的文件算一次，
两者不同说明程序已更新（如 git pull）而后台还在运行旧程序，启动器会让旧服务退出、启动新的（__main__.launch）。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parents[1]  # reportgen/
_SUFFIXES = {".py", ".html", ".css", ".js", ".docx", ".xlsx", ".json"}


def code_version(root: Path = PACKAGE_DIR) -> str:
    """按文件的相对路径和内容计算摘要（与修改时间无关）。"""
    digest = hashlib.sha1()
    for path in sorted(p for p in root.rglob("*") if p.suffix in _SUFFIXES and "__pycache__" not in p.parts):
        digest.update(path.relative_to(root).as_posix().encode("utf-8") + b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()[:12]


RUNNING_VERSION = code_version()  # 本进程启动（导入）时的程序版本
