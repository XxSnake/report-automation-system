"""把扫描的原始记录（PDF 或图片）切成便于识别的图（docs/scan-to-jy.md §2）。

每页：找出印刷表格的横线、竖线（深色像素占整行/整列的比例高的位置），把数据区按行切开，
几行拼成一张放大的图，左边标上页码和行号，上边标上列名；另存一张表头区域的图（工程名称、点号、日期）。
不识别内容，识别由 Claude 看这些图完成。需要 numpy、Pillow，PDF 用 poppler 的 pdftoppm 转图。
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from statistics import median

import numpy as np
from PIL import Image, ImageDraw

DPI = 200
ROWS_PER_STRIP = 6
COLUMNS = ("stage", "MPa", "kN", "kPa", "t", "dt", "g1", "g2", "g3", "g4", "avg", "diff", "note")


@dataclass
class Grid:
    ys: list[int]  # 横线位置（像素）
    xs: list[int]  # 竖线位置


def pdf_pages(pdf: Path, out_dir: Path) -> list[Path]:
    exe = shutil.which("pdftoppm")
    if exe is None:
        raise RuntimeError("没有找到 pdftoppm（poppler），无法把 PDF 转成图片")
    subprocess.run([exe, "-r", str(DPI), "-png", str(pdf), str(out_dir / "page")], check=True, timeout=300)
    return sorted(out_dir.glob("page-*.png"))


def _peaks(profile: np.ndarray, threshold: float, gap: int = 3) -> list[int]:
    idx = np.where(profile > threshold)[0]
    groups: list[list[int]] = []
    for i in idx:
        if groups and i - groups[-1][-1] <= gap:
            groups[-1].append(int(i))
        else:
            groups.append([int(i)])
    return [int(round(sum(g) / len(g))) for g in groups]


def _runs(dark: np.ndarray, axis: int, min_run: int) -> np.ndarray:
    """沿 axis 方向，每个像素所在的连续深色段长度 ≥ min_run 的才算“线”（排除手写笔画）。"""
    d = dark if axis == 1 else dark.T
    out = np.zeros_like(d, dtype=bool)
    for r in range(d.shape[0]):
        row = d[r]
        if row.sum() < min_run:
            continue
        edges = np.diff(np.concatenate(([0], row.astype(np.int8), [0])))
        starts, ends = np.where(edges == 1)[0], np.where(edges == -1)[0]
        for s, e in zip(starts, ends):
            if e - s >= min_run:
                out[r, s:e] = True
    return out if axis == 1 else out.T


def estimate_skew(img: Image.Image, max_deg: float = 2.0) -> float:
    """估计扫描件的倾斜角（度，逆时针为正，转回去的角度）：印刷横线转平时，每行的深色像素数起伏最大。

    扫描件常有零点几度的倾斜，横线斜着走，连续深色段太短，找不到表格线。
    """
    small = img.convert("L")
    small = small.resize((800, round(small.height * 800 / small.width)))
    mask = Image.fromarray(((np.asarray(small) < 160) * 255).astype(np.uint8))

    def score(angle: float) -> float:
        rows = np.asarray(mask.rotate(angle, resample=Image.BILINEAR, fillcolor=0), dtype=np.float64).sum(axis=1)
        return float((rows**2).sum())

    coarse = max(np.arange(-max_deg, max_deg + 1e-9, 0.25), key=score)
    fine = max(np.arange(coarse - 0.25, coarse + 0.25 + 1e-9, 0.05), key=score)
    return float(fine) if abs(fine) >= 0.1 else 0.0


def deskew(img: Image.Image) -> Image.Image:
    angle = estimate_skew(img)
    if angle == 0.0:
        return img
    return img.rotate(angle, resample=Image.BICUBIC, fillcolor=(255, 255, 255))


def find_grid(img: Image.Image) -> Grid:
    gray = np.asarray(img.convert("L"), dtype=np.int16)
    dark = gray < 160
    h, w = dark.shape
    hor = _runs(dark, 1, w // 8)
    ver = _runs(dark, 0, h // 12)
    ys = _peaks(hor.sum(axis=1), w * 0.3)
    xs = _peaks(ver.sum(axis=0), h * 0.15)
    xs = [x for i, x in enumerate(xs) if i == 0 or x - xs[i - 1] > 10]
    return Grid(ys, xs)


def data_rows(grid: Grid, min_h: int = 30, max_h: int = 75, tol: float = 0.12) -> list[tuple[int, int]]:
    """数据行：表格下部高度相近的连续各行（表头各行较高或不规则）。

    少印了一条横线时，两行（或三行）并成一个整数倍高的格子，按行高等分拆开，不让它截断连续的数据行。
    """
    spans = list(zip(grid.ys, grid.ys[1:]))
    heights = [b - a for a, b in spans if min_h <= b - a <= max_h]
    if not heights:
        return []
    unit = median(heights)
    rows: list[tuple[int, int]] = []
    for a, b in spans:
        h = b - a
        k = round(h / unit)
        if min_h <= h <= max_h:
            rows.append((a, b))
        elif k >= 2 and abs(h / unit - k) <= tol and min_h <= h / k <= max_h:
            rows.extend((a + round(h * i / k), a + round(h * (i + 1) / k)) for i in range(k))
    # 取最长的一段连续行
    best: list[tuple[int, int]] = []
    cur: list[tuple[int, int]] = []
    for r in rows:
        if cur and r[0] != cur[-1][1]:
            best, cur = max(best, cur, key=len), []
        cur.append(r)
    return max(best, cur, key=len)


def _label(draw: ImageDraw.ImageDraw, xy, text: str) -> None:
    draw.text(xy, text, fill=(220, 0, 0))


def prepare(source: Path, out_dir: Path) -> list[Path]:
    """生成识别用的图，返回图片路径（按页、按行顺序）。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    pages = pdf_pages(source, out_dir) if source.suffix.lower() == ".pdf" else [source]
    outputs: list[Path] = []
    for pno, page in enumerate(pages, start=1):
        img = deskew(Image.open(page).convert("RGB"))
        grid = find_grid(img)
        rows = data_rows(grid)
        if not rows or len(grid.xs) < 10:
            outputs.append(page)  # 找不到表格线：直接看整页
            continue
        top = rows[0][0]
        head = img.crop((0, 0, img.width, top)).resize((img.width, top))
        head_path = out_dir / f"p{pno}_head.png"
        head.save(head_path)
        outputs.append(head_path)
        x0, x1 = grid.xs[0], grid.xs[-1]
        for k in range(0, len(rows), ROWS_PER_STRIP):
            chunk = rows[k:k + ROWS_PER_STRIP]
            y0, y1 = chunk[0][0] - 2, chunk[-1][1] + 12  # 手写常压到下面的线：多留一点
            strip = img.crop((x0, y0, x1, y1))
            scale = 2
            strip = strip.resize((strip.width * scale, strip.height * scale), Image.LANCZOS)
            canvas = Image.new("RGB", (strip.width + 90, strip.height + 30), "white")
            canvas.paste(strip, (90, 30))
            draw = ImageDraw.Draw(canvas)
            for name, a, b in zip(COLUMNS, grid.xs, grid.xs[1:]):
                _label(draw, (90 + (a - x0) * scale + 4, 8), name)
            for n, (a, _) in enumerate(chunk, start=k + 1):
                _label(draw, (6, 30 + (a - y0) * scale + 10), f"p{pno} r{n}")
            path = out_dir / f"p{pno}_rows{k + 1:02d}.png"
            canvas.save(path)
            outputs.append(path)
    return outputs
