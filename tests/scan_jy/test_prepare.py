"""切图：在画出来的表格上找横线、竖线和数据行（真实扫描件含手写姓名，不入库，用合成图测试）。"""

import pytest

np = pytest.importorskip("numpy")
Image = pytest.importorskip("PIL.Image")
from PIL import ImageDraw  # noqa: E402

from reportgen.scan_jy.prepare import data_rows, deskew, estimate_skew, find_grid, prepare  # noqa: E402


def form(path, skew: float = 0.0, missing: tuple[int, ...] = ()):
    """画一张记录表；skew 为整页旋转角（度），missing 为漏印的数据区横线序号（该线两侧的两行并成一格）。"""
    img = Image.new("RGB", (1600, 2200), "white")
    d = ImageDraw.Draw(img)
    ys = [200, 320, 400, 480] + [600 + 47 * k for k in range(23)]  # 表头几行 + 22 个数据行
    drawn = [y for i, y in enumerate(ys) if i not in missing]
    xs = [150, 330, 460, 570, 680, 790, 910, 990, 1080, 1160, 1240, 1340, 1450, 1550]
    for y in drawn:
        d.line([(xs[0], y), (xs[-1], y)], fill="black", width=3)
    for x in xs:
        d.line([(x, ys[0]), (x, ys[-1])], fill="black", width=3)
    d.text((930, 610), "0.27", fill="black")  # 手写数字（短笔画，不能被当成线）
    if skew:
        img = img.rotate(skew, resample=Image.BICUBIC, fillcolor=(255, 255, 255))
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


def test_skewed_scan_is_straightened(tmp_path):
    """扫描件倾斜零点几度：不纠偏找不到线（横线连续段太短），纠偏后和不倾斜的一样。"""
    ys, xs = form(tmp_path / "p.png", skew=0.6)
    img = Image.open(tmp_path / "p.png")
    assert find_grid(img).ys == []  # 纠偏前确实找不到
    assert estimate_skew(img) == pytest.approx(-0.6, abs=0.1)
    grid = find_grid(deskew(img))
    assert len(grid.xs) == len(xs)
    assert len(data_rows(grid)) == 22
    out = prepare(tmp_path / "p.png", tmp_path / "out")
    assert [p.name for p in out] == ["p1_head.png", "p1_rows01.png", "p1_rows07.png", "p1_rows13.png", "p1_rows19.png"]


def test_straight_scan_is_not_rotated(tmp_path):
    form(tmp_path / "p.png")
    img = Image.open(tmp_path / "p.png")
    assert estimate_skew(img) == 0.0
    assert deskew(img) is img


def test_missing_line_does_not_cut_data_rows(tmp_path):
    """少印一条横线：两行并成一个双倍高的格子，仍应拆成两行，数据行不被截断。"""
    form(tmp_path / "p.png", missing=(4 + 8,))  # 数据区中间漏一条线
    form(tmp_path / "q.png")
    img = Image.open(tmp_path / "p.png")
    assert max(b - a for a, b in zip(find_grid(img).ys, find_grid(img).ys[1:]) if a >= 600) == 94  # 确实并成了双倍高
    rows = data_rows(find_grid(img))
    full = data_rows(find_grid(Image.open(tmp_path / "q.png")))
    assert len(rows) == len(full) == 22
    assert all(abs(a[0] - b[0]) <= 2 and abs(a[1] - b[1]) <= 2 for a, b in zip(rows, full))
