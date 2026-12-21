"""基桩低应变检测的录入数据结构（pile-low-strain.md §2）。

只包含“人录入的东西”和上传文件的记录（design.md §7）。每根桩的数据不录入、也不存进项目文件：
上传的结果汇总表、波形图原文件保存在 data/<项目编号>/ 下（不入库），每次从原文件读取
（`load_inputs`），这样重新生成报告时用的总是原始文件。

数值为 Decimal，转成 JSON 时保存为字符串；日期保存为 ISO 格式（YYYY-MM-DD）。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from reportgen.common import report_no as report_numbers
from reportgen.common.errors import ValidationError  # noqa: F401  与室内空气一致，沿用 models.ValidationError
from reportgen.common.settings import Settings
from reportgen.common.storage import DEFAULT_DATA_DIR, ProjectStore

from .readers import FileFormatError, Summary, Waveforms, read_summary, read_waveforms
from .standards import DEFAULT_STRENGTH_PERCENT

REPORT_TYPE = "pile_low_strain"
REPORT_TYPE_NAME = "基桩低应变检测"
SCHEMA_VERSION = 1  # 本报告类型的数据版本（与室内空气各自编号）

# 参建单位固定为 4 个角色（与室内空气相同）；设计单位可以多家，用“、”连接
PARTICIPANT_ROLES: tuple[tuple[str, str], ...] = (
    ("owner", "建设单位"),
    ("designer", "设计单位"),
    ("supervisor", "监理单位"),
    ("contractor", "施工单位"),
)

# 上传文件：(种类, 名称, 保存的文件名)
FILE_KINDS: tuple[tuple[str, str, str], ...] = (
    ("summary", "结果汇总表", "summary.docx"),
    ("waveforms", "波形图", "waveforms.docx"),
)
FILE_NAMES = {kind: name for kind, name, _ in FILE_KINDS}
_STORED_NAMES = {kind: stored for kind, _, stored in FILE_KINDS}

MAX_PILE_TYPES = 2  # 一个工程一般一种桩型，最多两种（pile-low-strain.md §2）


@dataclass
class Participants:
    owner: str = ""  # 建设单位
    designer: str = ""  # 设计单位（多家用“、”连接）
    supervisor: str = ""  # 监理单位
    contractor: str = ""  # 施工单位


@dataclass
class ProjectInfo:
    report_no: str = ""  # 完整报告编号（含本机设置的前缀）
    project_name: str = ""
    project_address: str = ""
    client: str = ""  # 委托单位
    client_phone: str = ""  # 联系电话
    participants: Participants = field(default_factory=Participants)
    inspectors: list[str] = field(default_factory=list)
    test_dates: list[date] = field(default_factory=list)  # 检测日期；为空时取汇总表各桩的测试日期
    report_date: date | None = None


@dataclass
class UploadedFile:
    """已上传的文件：原文件名（显示用）和上传时间。文件本身在 data/<项目编号>/ 下。"""

    filename: str
    uploaded_at: str  # ISO 格式的日期时间


@dataclass
class PileProject:
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    info: ProjectInfo = field(default_factory=ProjectInfo)
    pile_types: list[str] = field(default_factory=list)  # 桩型，如“旋挖钻孔灌注桩”，最多两种
    total_piles: int | None = None  # 施工总根数（计算抽检比例）
    strength_percent: Decimal = field(default_factory=lambda: Decimal(DEFAULT_STRENGTH_PERCENT))  # 检测时达到设计强度的百分比
    supplement: str = ""  # Ⅲ、Ⅳ类桩的补充结论（出现Ⅲ、Ⅳ类桩时接在结论后面）
    files: dict[str, UploadedFile] = field(default_factory=dict)  # 键为 FILE_KINDS 中的种类

    simulated = False  # 本报告类型不做模拟数据；界面公共部分按室内空气的写法读取这个属性

    @property
    def output_report_no(self) -> str:
        return self.info.report_no


def new_project() -> PileProject:
    return PileProject()


# ---------------------------------------------------------------- 本机设置


def report_no_prefix(settings: Settings) -> str:
    """报告编号前缀（本机设置，与室内空气的前缀分开），如“XX-DJJC-”。"""
    return report_numbers.report_no_prefix(settings, REPORT_TYPE)


def set_report_no_prefix(settings: Settings, prefix: str) -> None:
    report_numbers.set_report_no_prefix(settings, REPORT_TYPE, prefix)


def instrument(settings: Settings) -> tuple[str, str]:
    """检测仪器的（型号, 设备编号），本机设置 report_types.pile_low_strain.instrument。"""
    value = settings.report_types.get(REPORT_TYPE, {}).get("instrument", {})
    if not isinstance(value, dict):
        return "", ""
    return str(value.get("model", "")).strip(), str(value.get("serial", "")).strip()


def set_instrument(settings: Settings, model: str, serial: str) -> None:
    settings.section(REPORT_TYPE)["instrument"] = {"model": model.strip(), "serial": serial.strip()}


def type_setup_problems(settings: Settings) -> list[str]:
    """本报告类型自己的设置还缺哪些（公司信息、Logo 各类型共用，另行检查）。"""
    problems = []
    if not report_no_prefix(settings):
        problems.append("报告编号前缀")
    model, serial = instrument(settings)
    if not model:
        problems.append("检测仪器型号")
    if not serial:
        problems.append("检测仪器设备编号")
    return problems


# ---------------------------------------------------------------- 上传的文件


def files_dir(root: Path | str, project_id: str) -> Path:
    """项目上传文件的文件夹：data/<项目编号>/（data/ 不入库）。项目编号已由 ProjectStore 限制字符。"""
    return Path(root) / project_id


def stored_path(root: Path | str, project: PileProject, kind: str) -> Path:
    return files_dir(root, project.id) / _STORED_NAMES[kind]


@dataclass
class Inputs:
    """从上传的原文件读出的数据。没上传或读取失败的为 None，原因在 errors。"""

    summary: Summary | None = None
    waveforms: Waveforms | None = None
    errors: list[str] = field(default_factory=list)


def read_file(kind: str, content: bytes) -> Summary | Waveforms:
    """读取上传的文件（格式不对时抛出 FileFormatError）。"""
    return read_summary(content) if kind == "summary" else read_waveforms(content)


def load_inputs(project: PileProject, root: Path | str = DEFAULT_DATA_DIR) -> Inputs:
    """读取项目已上传的两个文件。"""
    inputs = Inputs()
    for kind, name, _ in FILE_KINDS:
        if kind not in project.files:
            continue
        path = stored_path(root, project, kind)
        try:
            data = read_file(kind, path.read_bytes())
        except FileNotFoundError:
            inputs.errors.append(f"{name}原文件不见了（{path}），请重新上传")
            continue
        except FileFormatError as e:
            inputs.errors += [f"{name}：{m}" for m in e.errors]
            continue
        setattr(inputs, kind, data)
    return inputs


def detection_dates(project: PileProject, inputs: Inputs) -> list[date]:
    """检测日期：项目信息里填了就用填的，否则取汇总表各桩的测试日期（去重、排序）。"""
    if project.info.test_dates:
        return sorted(set(project.info.test_dates))
    return inputs.summary.dates if inputs.summary else []


# ---------------------------------------------------------------- 校验


def pending_dates(project: PileProject) -> list[str]:
    """报告中要写、还没填写的日期。可以先空着导出（报告中留空），项目列表和项目页面标“日期待定”（用户 2026-12-21）。
    检测日期不在此列：没填时取结果汇总表的测试日期。"""
    return ["报告日期"] if project.info.report_date is None else []


def validate(project: PileProject, inputs: Inputs) -> list[str]:
    """检查录入数据和上传文件能否用于出报告，返回中文错误提示列表（为空表示通过）。"""
    errors: list[str] = []
    for kind, name, _ in FILE_KINDS:
        if kind not in project.files:
            errors.append(f"导入数据：还没有上传{name}")
    errors += [f"导入数据：{m}" for m in inputs.errors]
    if inputs.summary and inputs.waveforms:
        n, m = len(inputs.summary.piles), len(inputs.waveforms.blocks)
        if n != m:
            errors.append(f"导入数据：结果汇总表有 {n} 根桩，波形图有 {m} 张图，数量不一致（波形图按顺序与桩对应）")
    if not [t for t in project.pile_types if t.strip()]:
        errors.append("项目信息未填写桩型")
    if len([t for t in project.pile_types if t.strip()]) > MAX_PILE_TYPES:
        errors.append(f"项目信息：桩型最多 {MAX_PILE_TYPES} 种")
    if project.total_piles is None:
        errors.append("项目信息未填写施工总根数")
    elif inputs.summary and project.total_piles < len(inputs.summary.piles):
        errors.append(
            f"项目信息：施工总根数（{project.total_piles}）小于检测根数（{len(inputs.summary.piles)}）"
        )
    if project.strength_percent is None or project.strength_percent <= 0:
        errors.append("项目信息未填写混凝土强度达到设计强度的百分比")
    return errors


def input_warnings(project: PileProject, inputs: Inputs) -> list[str]:
    """不影响输出、请用户核对的问题：汇总表中的提示、波形图标注的桩号与汇总表不一致。"""
    warnings = list(inputs.summary.warnings) if inputs.summary else []
    if inputs.summary and inputs.waveforms and len(inputs.summary.piles) == len(inputs.waveforms.blocks):
        for i, (pile, label) in enumerate(zip(inputs.summary.piles, inputs.waveforms.pile_numbers), start=1):
            if label is not None and label != pile.pile_no:
                warnings.append(
                    f"第 {i} 张波形图标注的桩号是“{label}”，汇总表第 {i} 根桩是“{pile.pile_no}”。"
                    "波形图按顺序与桩对应，请核对两个文件是否来自同一次导出"
                )
    return warnings


# ---------------------------------------------------------------- JSON 互转


def _date(value: date | None) -> str | None:
    return value.isoformat() if value else None


def _to_date(value: Any) -> date | None:
    return date.fromisoformat(value) if value else None


def to_dict(project: PileProject) -> dict:
    info = project.info
    return {
        "id": project.id,
        "info": {
            "report_no": info.report_no,
            "project_name": info.project_name,
            "project_address": info.project_address,
            "client": info.client,
            "client_phone": info.client_phone,
            "participants": {attr: getattr(info.participants, attr) for attr, _ in PARTICIPANT_ROLES},
            "inspectors": list(info.inspectors),
            "test_dates": [d.isoformat() for d in info.test_dates],
            "report_date": _date(info.report_date),
        },
        "pile_types": list(project.pile_types),
        "total_piles": project.total_piles,
        "strength_percent": None if project.strength_percent is None else str(project.strength_percent),
        "supplement": project.supplement,
        "files": {kind: {"filename": f.filename, "uploaded_at": f.uploaded_at} for kind, f in project.files.items()},
    }


def from_dict(d: dict) -> PileProject:
    i = d.get("info", {})
    participants = Participants(**{attr: i.get("participants", {}).get(attr, "") for attr, _ in PARTICIPANT_ROLES})
    info = ProjectInfo(
        report_no=i.get("report_no", ""),
        project_name=i.get("project_name", ""),
        project_address=i.get("project_address", ""),
        client=i.get("client", ""),
        client_phone=i.get("client_phone", ""),
        participants=participants,
        inspectors=list(i.get("inspectors", [])),
        test_dates=[date.fromisoformat(v) for v in i.get("test_dates", [])],
        report_date=_to_date(i.get("report_date")),
    )
    try:
        strength = Decimal(d["strength_percent"]) if d.get("strength_percent") is not None else None
    except InvalidOperation:
        raise ValueError("项目文件中“强度百分比”不是数字") from None
    files = {}
    for kind, f in d.get("files", {}).items():
        if kind in FILE_NAMES:
            files[kind] = UploadedFile(f.get("filename", ""), f.get("uploaded_at", ""))
    return PileProject(
        id=d["id"],
        info=info,
        pile_types=list(d.get("pile_types", [])),
        total_piles=d.get("total_piles"),
        strength_percent=strength,
        supplement=d.get("supplement", ""),
        files=files,
    )


def project_store(root: Path | str = DEFAULT_DATA_DIR) -> ProjectStore[PileProject]:
    """基桩低应变检测项目的存储，与室内空气项目一起放在 data/ 下，靠 report_type 区分。"""
    return ProjectStore(REPORT_TYPE, to_dict, from_dict, root, schema_version=SCHEMA_VERSION)
