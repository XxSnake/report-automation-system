"""全部测试共用的夹具。"""

import pytest

from reportgen.common import pdf_convert


@pytest.fixture(autouse=True)
def no_real_wps_measure(monkeypatch):
    """导出、预览报告前会调用 WPS 排版判断“（此页以下无正文）”留不留（common.end_note）。
    测试里不真的调用 WPS（Windows 上装了 WPS 时也不调用），一律当作测量失败、全部保留；
    需要测量结果的测试自己替换 pdf_convert.measure_end_notes。"""

    def unavailable(src):
        raise pdf_convert.PreviewError("测试中不调用 WPS")

    monkeypatch.setattr(pdf_convert, "measure_end_notes", unavailable)
