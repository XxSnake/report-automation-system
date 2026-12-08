"""平板载荷测试用的项目：以 fixtures 中 5 个脱敏仪器文件为底（都加载到 360kPa、未破坏，分级 36kPa，压板 0.5㎡）。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from reportgen.report_types.pile_low_strain.models import Participants
from reportgen.report_types.plate_load import models
from tests.pile_static_load.factory import GAUGES, JACKS
from tests.pile_static_load.factory import sample_settings as static_settings

FIXTURES = Path(__file__).parent / "fixtures"
# 故意不按测试日期上传：04-02 的在前
SAMPLE_FILES = ("point_A-B-1.docx", "point_2-F.docx", "point_11-12-A.docx", "point_12-E.docx", "point_12-F.docx")


def sample_settings():
    s = static_settings()  # 公司信息、百分表、千斤顶及压力表（与静载共用）
    models.set_report_no_prefix(s, "PL-")
    return s


def add_file(root: Path, project: models.PlateLoadProject, content: bytes, filename: str) -> models.PointFile:
    f = models.PointFile(models.new_stored_name(), filename, "2026-12-08T10:00:00")
    path = models.stored_path(root, project, f)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    project.files.append(f)
    return f


def sample_project(root: Path, files=SAMPLE_FILES, fak: str | None = "180") -> models.PlateLoadProject:
    project = models.new_project(sample_settings())
    info = project.info
    info.report_no = "PL-2026-001"
    info.project_name = "示例工程"
    info.project_address = "示例市示例路 2 号"
    info.client = "示例建设有限公司"
    info.client_phone = "联系人甲 0000-1234567"
    info.participants = Participants("示例建设有限公司", "示例设计院", "示例监理公司", "示例施工公司")
    info.inspectors = ["检测员甲", "检测员乙"]
    info.report_date = date(2025, 4, 17)
    project.fak = Decimal(fak) if fak is not None else None
    project.dial_gauges = GAUGES[:4]
    project.jack_sets = JACKS[:1]
    for name in files:
        add_file(root, project, (FIXTURES / name).read_bytes(), name)
    return project
