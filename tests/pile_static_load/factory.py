"""静载测试用的文件和项目：以 fixtures 中的 4 个脱敏仪器文件为底。

样例（fixtures/pile_76.docx 等）是 RS-JYC 软件导出文件的脱敏副本：4 根桩都加载到 5000kN、未破坏，
分级荷载 500kN；pile_255.docx 多一张详测表。
"""

from __future__ import annotations

import shutil
from datetime import date
from decimal import Decimal
from pathlib import Path

from reportgen.common.settings import Settings
from reportgen.report_types.pile_static_load import models

FIXTURES = Path(__file__).parent / "fixtures"
SAMPLE_FILES = ("pile_324.docx", "pile_76.docx", "pile_255.docx", "pile_115.docx")  # 故意不按桩号顺序


GAUGES = [models.DialGauge("0～50mm", f"BF-0{i}") for i in range(1, 7)]
JACKS = [models.JackSet("320t", "QJD-01", "0～100MPa", "YLB-01"), models.JackSet("500t", "QJD-02", "0～60MPa", "YLB-02")]


def sample_settings() -> Settings:
    s = Settings(
        company="示例检测有限公司",
        company_address="示例省示例市示例路 1 号",
        company_address_short="示例市示例路 1 号",
        company_postcode="000000",
        company_phone="0000-0000000",
        company_fax="0000-0000001",
    )
    models.set_report_no_prefix(s, "SL-")
    models.set_instruments(s, GAUGES, JACKS, "静载荷测试仪：示例主机 1")
    return s


def sample_project(root: Path, files=SAMPLE_FILES, ra: str | None = "2500") -> models.StaticLoadProject:
    """填好项目信息、把样例文件“上传”到 root/<项目编号>/ 的项目。"""
    project = models.new_project(sample_settings())
    info = project.info
    info.report_no = "SL-2026-001"
    info.project_name = "示例工程"
    info.project_address = "示例市示例路 2 号"
    info.client = "示例建设有限公司"
    info.client_phone = "0000-1234567"
    info.participants = models.Participants("示例建设有限公司", "示例设计院", "示例监理公司", "示例施工公司")
    info.inspectors = ["检测员甲", "检测员乙"]
    info.report_date = date(2023, 9, 20)
    project.pile_types = ["旋挖钻孔灌注桩"]
    project.total_piles = 400
    project.ra = Decimal(ra) if ra is not None else None
    project.dial_gauges = GAUGES[:4]
    project.jack_sets = JACKS[:1]
    for name in files:
        add_file(root, project, (FIXTURES / name).read_bytes(), name)
    return project


def add_file(root: Path, project: models.StaticLoadProject, content: bytes, filename: str) -> models.PileFile:
    f = models.PileFile(models.new_stored_name(), filename, "2026-12-02T10:00:00")
    path = models.stored_path(root, project, f)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    project.files.append(f)
    return f


def copy_fixture(name: str, dest: Path) -> Path:
    shutil.copy(FIXTURES / name, dest)
    return dest


def modified(name: str, edit) -> bytes:
    """打开样例文件，用 edit(document) 改动后返回新文件的内容。"""
    import io

    import docx

    doc = docx.Document(str(FIXTURES / name))
    edit(doc)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def set_cell(doc, table_index: int, row: int, col: int, text: str) -> None:
    """改汇总表（table_index=0）或其他表格某格的文字（按 w:tc 顺序，不展开合并的格子）。"""
    from docx.oxml.ns import qn

    tbl = doc.element.body.findall(qn("w:tbl"))[table_index]
    tc = tbl.findall(qn("w:tr"))[row].findall(qn("w:tc"))[col]
    ts = list(tc.iter(qn("w:t")))
    ts[0].text = text
    for t in ts[1:]:
        t.text = ""
