"""在网页里预览报告（用户 2026-12-07）：生成报告到临时文件夹，转成 PDF，内嵌在“预览与导出”页显示。

- 转换见 `reportgen.common.pdf_convert`（WPS 优先，其次 LibreOffice）；
- 报告（docx）转换前先按 WPS 排版决定“（此页以下无正文）”留不留（`common.end_note`，与导出的文件一致）；
- 同样的内容只转一次：按生成文件的内容（不含文档属性里的时间）算摘要，PDF 存在
  output/预览/<项目编号>/<种类>-<程序>-<摘要>.pdf，数据没改过时直接返回；新的生成后删除同一种类的旧 PDF；
- 生成或转换失败时返回一个简单的说明页（显示在预览框里），下载功能不受影响。
"""

from __future__ import annotations

import hashlib
import shutil
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote

from fastapi import Request
from fastapi.responses import FileResponse, Response

from reportgen.common import end_note, pdf_convert
from reportgen.common.errors import ValidationError

from .templating import output_dir, render

PREVIEW_DIR = "预览"
# 转换前的处理改变时换一个值，让以前缓存的 PDF 失效（end-note：按排版删“此页以下无正文”，2026-12-23）
CACHE_VERSION = b"end-note-1"


def content_key(path: Path) -> str:
    """docx / xlsx 内容的摘要：按文件名排序逐个计入各部件，不计 docProps/（里面有生成时间）。"""
    h = hashlib.sha256()
    h.update(CACHE_VERSION)
    with zipfile.ZipFile(path) as z:
        for name in sorted(z.namelist()):
            if name.startswith("docProps/"):
                continue
            h.update(name.encode("utf-8"))
            h.update(z.read(name))
    return h.hexdigest()[:16]


def preview_folder(request: Request, project_id: str) -> Path:
    return output_dir(request) / PREVIEW_DIR / project_id


def pdf_response(request: Request, project_id: str, kind: str, title: str, build: Callable[[Path], Path]) -> Response:
    """build(临时文件夹) 生成要预览的 docx/xlsx 并返回路径；返回内嵌显示的 PDF，失败时返回说明页。

    project_id 须是已经读取成功的项目编号（调用方先 load_project），kind 是固定的种类名（如 "report"）。
    """
    backend = pdf_convert.choose_backend()
    if backend is None:
        return _error(request, title, [pdf_convert.NO_BACKEND_MESSAGE], 503)
    folder = preview_folder(request, project_id)
    with tempfile.TemporaryDirectory() as tmp:
        try:
            src = build(Path(tmp))
        except ValidationError as e:
            return _error(request, title, e.errors, 400, heading="还不能预览")
        except ValueError as e:
            return _error(request, title, [str(e)], 400, heading="还不能预览")
        pdf = folder / f"{kind}-{backend}-{content_key(src)}.pdf"
        if not pdf.is_file():
            converted = Path(tmp) / "preview.pdf"
            if src.suffix.lower() == ".docx":
                end_note.trim(src, backend)
            try:
                pdf_convert.convert(src, converted, backend)
            except pdf_convert.PreviewError as e:
                return _error(request, title, [str(e)], 500)
            folder.mkdir(parents=True, exist_ok=True)
            for old in folder.glob(f"{kind}-*.pdf"):
                old.unlink(missing_ok=True)
            shutil.move(str(converted), str(pdf))
    name = f"{title}.pdf"
    return FileResponse(
        pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{quote(name)}",
            "Cache-Control": "no-store",
            "X-Preview-Backend": pdf_convert.BACKEND_NAMES[backend],
        },
    )


def remove_previews(request: Request, project_id: str) -> None:
    """删除项目时一并删除它的预览 PDF。"""
    shutil.rmtree(preview_folder(request, project_id), ignore_errors=True)


def _error(request: Request, title: str, messages: list[str], status: int, heading: str = "预览失败") -> Response:
    return render(request, "pdf_preview_error.html", status_code=status, title=title, heading=heading, messages=messages)
