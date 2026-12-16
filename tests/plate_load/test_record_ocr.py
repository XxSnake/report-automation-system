"""本地识别（record_ocr.py）：只在装了识别用的包（pip install -e ".[ocr]"）时运行。"""

import pytest

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")

from reportgen.report_types.plate_load import record_ocr  # noqa: E402


def synthetic_page(rows=22, angle=0.4):
    """画一张与记录表相同结构的表：表头一行较高，下面 rows 行等高，13 列；再转一个小角度模拟扫描歪斜。"""
    img = np.full((3508, 2480), 255, np.uint8)
    xs = np.linspace(200, 2300, 14).astype(int)
    ys = [900, 1060] + [1060 + 70 * (i + 1) for i in range(rows)]
    for y in [400, 520, 640, 760, *ys]:
        cv2.line(img, (200, y), (2300, y), 0, 3)
    for x in xs:
        cv2.line(img, (x, 400), (x, ys[-1]), 0, 3)
    cv2.putText(img, "0.31", (int(xs[10]) + 20, ys[2] + 50), cv2.FONT_HERSHEY_SIMPLEX, 1.6, 0, 3)
    m = cv2.getRotationMatrix2D((1240, 1754), angle, 1)
    return cv2.warpAffine(img, m, (2480, 3508), borderValue=255)


def test_deskew_and_grid():
    img, angle = record_ocr.deskew(synthetic_page())
    assert abs(angle + 0.4) <= 0.1
    grid = record_ocr.find_grid(img)
    assert len(grid.rows) == 23 and len(grid.cols) == 14


def test_recognize_page_reads_digits():
    pytest.importorskip("rapidocr")
    rows = record_ocr.recognize_page(synthetic_page(angle=0), 1, record_ocr.DigitRecognizer())
    assert len(rows) == 22
    assert "0.31" in rows[1].cells[10]
