"""手写原始记录表（扫描 PDF）的本地识别：找表格线、切单元格、逐格识别数字（plate-load.md §10）。

只在本机运行，扫描件不上传到外部服务。需要另装识别用的包：``pip install -e ".[ocr]"``
（rapidocr 自带 PP-OCR 识别模型、onnxruntime、opencv、pypdfium2；都有 Windows 版本）。本模块在用到时才导入这些包，
没装时系统其他功能不受影响。

做法（2026-12-16 用一个点 5 页扫描件试出来的）：
1. PDF 每页按 300dpi 转成灰度图；
2. 纠正倾斜：在 ±3° 内找使横线投影最集中的角度（扫描件约歪 0.3°～0.5°）；
3. 找横线、竖线：表格下部等高的那一段横线是数据行（首页 22 行，附页 24 行），竖线取贯穿数据区的 14 条（13 列）；
4. 去掉表格线，逐列按墨迹的纵向分布找出一段段字，按字的中心归到行（手写字常压在行线上，不能按格子硬切）；
5. 每段字用三种图像（去线后的图、原图、只留墨迹的二值图）各识别一次，得到几个候选；
   识别只允许数字、小数点和“-”（把模型输出中其他字符的概率屏蔽掉），连笔的 8、2 不会被认成 P、Z。
候选怎么取舍、与 .JY 怎么比对见 `record_check.py`。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from .record_check import COLUMNS, SheetRow

if TYPE_CHECKING:
    import numpy as np

DPI = 300
ALLOWED = "0123456789.-"
MAX_SKEW = 3.0  # 度
SKEW_STEP = 0.05


@dataclass(frozen=True)
class Grid:
    rows: list[int]  # 数据区横线的纵坐标（行数 + 1 条）
    cols: list[int]  # 竖线的横坐标（列数 + 1 条）


def _cv2():
    try:
        import cv2
        import numpy as np
    except ImportError as e:  # pragma: no cover - 没装识别包时
        raise RuntimeError('本地识别需要另装识别用的包：pip install -e ".[ocr]"') from e
    return cv2, np


def render_pdf(path: str | Path, dpi: int = DPI) -> list[np.ndarray]:
    """PDF 每页转成灰度图（numpy 数组）。"""
    import numpy as np
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(path))
    pages = []
    for page in pdf:
        bitmap = page.render(scale=dpi / 72, grayscale=True)
        pages.append(np.array(bitmap.to_pil().convert("L")))
    return pages


def _groups(idx, gap: int) -> list[int]:
    out, cur = [], []
    for i in idx:
        if cur and i - cur[-1] > gap:
            out.append(int(sum(cur) / len(cur)))
            cur = []
        cur.append(int(i))
    if cur:
        out.append(int(sum(cur) / len(cur)))
    return out


def _binary(img):
    cv2, _ = _cv2()
    return cv2.adaptiveThreshold(~img, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY, 15, -10)


def _rotate(img, angle: float):
    cv2, _ = _cv2()
    h, w = img.shape
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1)
    return cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_LINEAR, borderValue=255)


def deskew(img):
    """纠正倾斜，返回 (纠正后的图, 角度)。"""
    cv2, np = _cv2()
    small = cv2.resize(img, None, fx=0.25, fy=0.25)
    bw = _binary(small)
    hor = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (bw.shape[1] // 30, 1)))
    best = (-1.0, 0.0)
    for a in np.arange(-MAX_SKEW, MAX_SKEW + 1e-9, SKEW_STEP):
        profile = (255 - _rotate(255 - hor, float(a))).sum(1).astype(float)
        score = float((profile**2).sum())
        if score > best[0]:
            best = (score, float(a))
    return _rotate(img, best[1]), best[1]


def find_grid(img) -> Grid:
    """数据区的横线、竖线。img 为已纠正倾斜的灰度图。"""
    cv2, np = _cv2()
    bw = _binary(img)
    h, w = bw.shape
    hor = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (w // 20, 1)))
    ys = _groups(np.where(hor.sum(1) / 255 > w * 0.4)[0], gap=6)
    if len(ys) < 3:
        raise ValueError("没有找到表格横线")
    # 数据行：从最下面往上，行高与最后几行相同的一段
    gaps = np.diff(ys)
    typical = float(np.median(gaps[-8:]))
    i = len(ys) - 1
    while i > 0 and abs(ys[i] - ys[i - 1] - typical) < typical * 0.2:
        i -= 1
    rows = ys[i:]
    ver = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, h // 40)))
    cover = ver[rows[0] : rows[-1]].sum(0) / 255 / (rows[-1] - rows[0])
    cols = _groups(np.where(cover > 0.6)[0], gap=10)
    if len(cols) != len(COLUMNS) + 1:
        raise ValueError(f"竖线数不对：找到 {len(cols)} 条，应为 {len(COLUMNS) + 1} 条")
    return Grid(rows, cols)


def _remove_lines(img):
    """去掉表格线，返回 (去线后的灰度图, 墨迹 0/1 图)。"""
    cv2, np = _cv2()
    bw = _binary(img)
    hor = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (80, 1)))
    ver = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, 80)))
    mask = cv2.dilate(cv2.bitwise_or(hor, ver), np.ones((5, 5), np.uint8))
    clean = img.copy()
    clean[mask > 0] = 255
    ink = (clean < 140).astype(np.uint8)
    ink = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    return clean, ink


def _bands(profile, thr: int = 2, gap: int = 12, min_h: int = 18) -> list[tuple[int, int]]:
    import numpy as np

    out, cur = [], []
    for i in np.where(profile > thr)[0]:
        if cur and i - cur[-1] > gap:
            out.append((cur[0], cur[-1]))
            cur = []
        cur.append(int(i))
    if cur:
        out.append((cur[0], cur[-1]))
    return [b for b in out if b[1] - b[0] >= min_h]


class DigitRecognizer:
    """PP-OCR 识别模型（rapidocr 自带），输出只允许 ALLOWED 中的字符。"""

    def __init__(self, allowed: str = ALLOWED):
        import numpy as np
        from rapidocr import RapidOCR

        self._np = np
        self._rec = RapidOCR()._load_rec_model()
        self._chars = self._rec.postprocess_op.character
        self._allow = np.array([i == 0 or c in allowed for i, c in enumerate(self._chars)])  # 0 为 CTC 空白

    def __call__(self, img) -> str:
        np = self._np
        h, w = img.shape[:2]
        _, rh, rw = self._rec.rec_image_shape[:3]
        x = self._rec.resize_norm_img(img, max(rw / rh, w / h))[None].astype(np.float32)
        probs = self._rec.session(x)[0]  # (时间步, 字符表)
        idx = np.where(self._allow[None, :], probs, -1).argmax(1)
        out, prev = [], -1
        for i in idx:
            if i != prev and i != 0:
                out.append(self._chars[i])
            prev = i
        return "".join(out)


def _variants(clean, img, ink, y0: int, y1: int, x0: int, x1: int) -> list:
    cv2, np = _cv2()
    out = []
    only_ink = 255 - cv2.dilate((ink[y0:y1, x0:x1] * 255).astype(np.uint8), np.ones((2, 2), np.uint8))
    for crop in (clean[y0:y1, x0:x1], img[y0:y1, x0:x1], only_ink):
        crop = cv2.copyMakeBorder(crop, 12, 12, 12, 12, cv2.BORDER_CONSTANT, value=255)
        out.append(cv2.cvtColor(crop, cv2.COLOR_GRAY2BGR))
    return out


def recognize_page(img, page_no: int, recognizer: DigitRecognizer) -> list[SheetRow]:
    """一页记录表 → 每行 13 格的候选文字。"""
    img, _ = deskew(img)
    grid = find_grid(img)
    clean, ink = _remove_lines(img)
    rows, cols = grid.rows, grid.cols
    n = len(rows) - 1
    cells: list[list[list[str]]] = [[[] for _ in COLUMNS] for _ in range(n)]
    for c in range(len(COLUMNS)):
        x0, x1 = cols[c] + 6, cols[c + 1] - 6
        y0, y1 = max(rows[0] - 30, 0), rows[-1] + 30
        sub = ink[y0:y1, x0:x1]
        for b0, b1 in _bands(sub.sum(1)):
            center = (b0 + b1) / 2 + y0
            r = sum(1 for y in rows if y <= center) - 1  # 字的中心落在哪一行
            if not 0 <= r < n:
                continue
            xs = sub[b0 : b1 + 1].sum(0).nonzero()[0]
            if len(xs) == 0 or xs[-1] - xs[0] < 8:
                continue
            box = (y0 + b0 - 8, y0 + b1 + 9, x0 + max(int(xs[0]) - 8, 0), x0 + int(xs[-1]) + 9)
            texts = [recognizer(v) for v in _variants(clean, img, ink, *box)]
            old = cells[r][c]
            cells[r][c] = [a + b for a, b in zip(old, texts)] if old else texts  # 同一格分成两段时拼起来
    return [SheetRow(page_no, i + 1, tuple(tuple(t) for t in row)) for i, row in enumerate(cells)]


def recognize_pdf(path: str | Path) -> list[SheetRow]:
    recognizer = DigitRecognizer()
    rows: list[SheetRow] = []
    for i, img in enumerate(render_pdf(path), start=1):
        rows.extend(recognize_page(img, i, recognizer))
    return rows
