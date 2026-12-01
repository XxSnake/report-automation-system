"""低应变测试用的文件和项目：以 fixtures 中的脱敏样例为底，按需要改桩数、类别、日期、列顺序。

样例（fixtures/summary.docx、waveforms.docx）是仪器软件导出文件的脱敏副本，6 根桩：JZ1～JZ5 Ⅰ类、JZ6 Ⅱ类。
"""

from __future__ import annotations

import copy
import io
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import docx
from docx.oxml.ns import qn

from reportgen.common.settings import Settings
from reportgen.report_types.pile_low_strain import models

FIXTURES = Path(__file__).parent / "fixtures"
SUMMARY = FIXTURES / "summary.docx"
WAVEFORMS = FIXTURES / "waveforms.docx"
HEADERS = ("序号", "桩号", "测试日期", "桩长(m)", "桩径(mm)", "强度", "波速(m/s)", "桩身完整性", "类别")


@dataclass
class Row:
    pile_no: str
    test_date: str = "2026-10-13"
    length: str = "37.0"
    diameter: str = "800"
    strength: str = "C30"
    wave_speed: str = "3800"
    integrity: str = "桩身完整"
    category: str = "Ⅰ"
    seq: str = ""

    def cells(self, i: int) -> dict[str, str]:
        return dict(zip(HEADERS, (self.seq or str(i), self.pile_no, self.test_date, self.length, self.diameter,
                                  self.strength, self.wave_speed, self.integrity, self.category)))


def sample_rows() -> list[Row]:
    """样例文件中的 6 根桩。"""
    return [Row(f"JZ{i}") for i in range(1, 6)] + [Row("JZ6", integrity="桩身有轻微缺陷", category="Ⅱ")]


def _set_text(cell, text: str) -> None:
    p = cell.paragraphs[0]
    for r in p.runs[1:]:
        r._r.getparent().remove(r._r)
    if p.runs:
        p.runs[0].text = text
    else:
        p.add_run(text)


def summary_bytes(rows: list[Row], order: tuple[str, ...] = HEADERS, rename: dict[str, str] | None = None) -> bytes:
    """以样例汇总表为底生成汇总表。order 为列的顺序（HEADERS 中的列名，可少列），
    rename 把某列的表头改成别的写法（如 {"类别": "完整性类别"}）。"""
    rename = rename or {}
    doc = docx.Document(str(SUMMARY))
    table = doc.tables[1]
    trs = table._tbl.findall(qn("w:tr"))
    proto = trs[1]
    for tr in trs[1:]:
        table._tbl.remove(tr)
    for tc in table.rows[0]._tr.findall(qn("w:tc"))[len(order):]:  # 少列时去掉多出的格子
        table.rows[0]._tr.remove(tc)
    for tc in proto.findall(qn("w:tc"))[len(order):]:
        proto.remove(tc)
    for i, key in enumerate(order):
        _set_text(table.rows[0].cells[i], rename.get(key, key))
    for i, row in enumerate(rows, start=1):
        table._tbl.append(copy.deepcopy(proto))
        cells = row.cells(i)
        for j, key in enumerate(order):
            _set_text(table.rows[-1].cells[j], cells[key])
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def waveforms_bytes(labels: list[str]) -> bytes:
    """以样例波形图为底生成 len(labels) 张图（每页一个 5×1 表格），格子里的“桩号:”标注改为 labels。"""
    doc = docx.Document(str(WAVEFORMS))
    body = doc.element.body
    tables = body.findall(qn("w:tbl"))
    proto_cell = tables[0].findall(qn("w:tr"))[0]  # 一个有图的格子（整行）
    empty_row = tables[1].findall(qn("w:tr"))[1]  # 空格子
    sect_p = tables[0].getnext()  # 分节段落
    for tbl in tables[1:]:
        body.remove(tbl)
    proto_tbl = copy.deepcopy(tables[0])
    for tr in proto_tbl.findall(qn("w:tr")):
        proto_tbl.remove(tr)
    body.remove(tables[0])
    anchor = sect_p
    pages = [labels[i : i + 5] for i in range(0, len(labels), 5)] or [[]]
    for k, page in enumerate(pages):
        tbl = copy.deepcopy(proto_tbl)
        for label in page:
            tr = copy.deepcopy(proto_cell)
            first = next(t for t in tr.iter(qn("w:t")) if t.text.startswith("桩号"))
            first.text = f"桩号:{label}"
            tbl.append(tr)
        for _ in range(5 - len(page)):
            tbl.append(copy.deepcopy(empty_row))
        if k == 0:
            anchor.addprevious(tbl)
        else:
            sep = copy.deepcopy(sect_p) if k < len(pages) - 1 else None
            anchor.addnext(tbl)
            anchor = tbl
            if sep is not None:
                anchor.addnext(sep)
                anchor = sep
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def make_settings(**kwargs) -> Settings:
    settings = Settings(
        company="示例检测公司",
        company_address="示例省示例市示例路1号",
        company_address_short="示例市示例路1号",
        company_postcode="000000",
        company_phone="0000-1111111",
        company_fax="0000-2222222",
        **kwargs,
    )
    models.set_report_no_prefix(settings, "XX-DJJC-")
    models.set_instrument(settings, "RSM-PRT(T)", "SB-001")
    return settings


def make_project(root: Path, rows: list[Row] | None = None, labels: list[str] | None = None, **kwargs) -> models.PileProject:
    """录入完整的项目，汇总表和波形图写到 root/<项目编号>/（与界面上传后的位置相同）。"""
    rows = sample_rows() if rows is None else rows
    labels = [r.pile_no for r in rows] if labels is None else labels
    p = models.PileProject(id=kwargs.pop("id", "demo"))
    info = p.info
    info.report_no = "XX-DJJC-2026-001"
    info.project_name = "示例工程"
    info.project_address = "示例市示例路1号"
    info.client = "示例委托单位"
    info.client_phone = "0000-0000000"
    info.participants = models.Participants("示例建设单位", "示例设计单位", "示例监理单位", "示例施工单位")
    info.inspectors = ["检测员甲", "检测员乙"]
    info.report_date = date(2026, 10, 22)
    p.pile_types = ["旋挖钻孔灌注桩"]
    p.total_piles = 30
    for key, value in kwargs.items():  # 项目信息字段（如 project_name）或项目字段（如 total_piles）
        setattr(info if hasattr(info, key) else p, key, value)
    folder = models.files_dir(root, p.id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "summary.docx").write_bytes(summary_bytes(rows))
    (folder / "waveforms.docx").write_bytes(waveforms_bytes(labels))
    p.files = {kind: models.UploadedFile(f"{kind}.docx", "2026-10-20T10:00:00") for kind, _, _ in models.FILE_KINDS}
    return p
