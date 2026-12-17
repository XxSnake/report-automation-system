"""切图：在画出来的表格上找横线、竖线和数据行（真实扫描件含手写姓名，不入库，用合成图测试）。"""

import pytest

np = pytest.importorskip("numpy")
Image = pytest.importorskip("PIL.Image")
from PIL import ImageDraw  # noqa: E402

from reportgen.scan_jy.prepare import data_rows, find_grid, prepare  # noqa: E402


def form(path):
    img = Image.new("RGB", (1600, 2200), "white")
    d = ImageDraw.Draw(img)
    ys = [200, 320, 400, 480] + [600 + 47 * k for k in range(23)]  # 表头几行 + 22 个数据行
    xs = [150, 330, 460, 570, 680, 790, 910, 990, 1080, 1160, 1240, 1340, 1450, 1550]
    for y in ys:
        d.line([(xs[0], y), (xs[-1], y)], fill="black", width=3)
    for x in xs:
        d.line([(x, ys[0]), (x, ys[-1])], fill="black", width=3)
    d.text((930, 610), "0.27", fill="black")  # 手写数字（短笔画，不能被当成线）
    img.save(path)
    return ys, xs


def test_find_grid(tmp_path):
    ys, xs = form(tmp_path / "p.png")
    grid = find_grid(Image.open(tmp_path / "p.png"))
    assert all(min(abs(y - g) for g in grid.ys) <= 2 for y in ys)
    assert len(grid.xs) == len(xs)
    rows = data_rows(grid)
    assert len(rows) == 22 and abs(rows[0][0] - 600) <= 2


def test_prepare_strips(tmp_path):
    form(tmp_path / "p.png")
    out = prepare(tmp_path / "p.png", tmp_path / "out")
    assert [p.name for p in out] == ["p1_head.png", "p1_rows01.png", "p1_rows07.png", "p1_rows13.png", "p1_rows19.png"]
