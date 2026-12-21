"""浅层平板载荷试验的录入数据结构（plate-load.md §2）。

只包含“人录入的东西”和上传文件的记录（design.md §7）。各试验点的数据不录入、也不存进项目文件：
上传的仪器文件（每个点一个）保存在 data/<项目编号>/ 下（不入库），每次从原文件读取（`load_inputs`）。
逐点录入的只有 fak（与项目的值不同时）、是否破坏、破坏点手动填写的极限荷载和相应沉降，按点号保存在 `points` 中。

百分表、千斤顶及压力表与静载共用本机设置中的同一份清单（用户 2026-12-07：同一批设备），每份报告勾选；
报告编号前缀按报告类型分开设置。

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
from reportgen.common.errors import (
    ValidationError,  # noqa: F401  与其他报告类型一致，沿用 models.ValidationError
)
from reportgen.common.settings import Settings
from reportgen.common.storage import DEFAULT_DATA_DIR, ProjectStore
from reportgen.report_types.pile_low_strain.models import (  # noqa: F401  4 个固定角色
    PARTICIPANT_ROLES,
    Participants,
)
from reportgen.report_types.pile_static_load import models as static_models
from reportgen.report_types.pile_static_load.models import (  # noqa: F401  仪器与静载共用
    DialGauge,
    JackSet,
    PileFile,
    files_dir,
    jack_set_from_dict,
    jack_set_to_dict,
    new_stored_name,
    stored_path,
)

from .readers import FileFormatError, PlateTest, read_point, sort_points

REPORT_TYPE = "plate_load"
REPORT_TYPE_NAME = "浅层平板载荷试验"
SCHEMA_VERSION = 1  # 本报告类型的数据版本（各报告类型各自编号）

PointFile = PileFile  # 上传的一个仪器文件：保存的文件名、原文件名、上传时间（与静载相同）


@dataclass
class ProjectInfo:
    report_no: str = ""  # 完整报告编号（含本机设置的前缀）
    project_name: str = ""
    project_address: str = ""
    client: str = ""  # 委托单位
    client_phone: str = ""  # 委托单位联系人及电话（原报告一格：姓名 + 电话）
    participants: Participants = field(default_factory=Participants)
    inspectors: list[str] = field(default_factory=list)
    report_date: date | None = None
    # 检测日期不录入：取各点仪器文件的测试日期


@dataclass
class PointSetting:
    """逐点录入的内容（按点号保存）。没有录入的为 None / False，用项目的默认值。"""

    fak: Decimal | None = None  # 与项目的 fak 不同时填写（用户 2026-12-07：逐点可改）
    failed: bool = False  # 检测人员确认破坏，默认未破坏
    ultimate: Decimal | None = None  # 破坏点手动填写的极限荷载 (kPa)；为空时取前一级荷载
    settlement: Decimal | None = None  # 破坏点手动填写的相应沉降量；为空时取前一级的累计沉降

    @property
    def is_default(self) -> bool:
        return self == PointSetting()


@dataclass
class PlateLoadProject:
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    info: ProjectInfo = field(default_factory=ProjectInfo)
    fak: Decimal | None = None  # 设计地基承载力特征值 (kPa)，全项目一个值；个别点不同时逐点填写
    # 检测仪器：与静载共用本机设置中的清单，勾选时把规格和编号复制进项目，以后改了设置，旧项目的仪器不变
    dial_gauges: list[DialGauge] = field(default_factory=list)
    jack_sets: list[JackSet] = field(default_factory=list)
    files: list[PointFile] = field(default_factory=list)  # 上传的仪器文件，每个点一个，按上传顺序
    points: dict[str, PointSetting] = field(default_factory=dict)  # 键为点号

    simulated = False  # 本报告类型不做模拟数据；界面公共部分按室内空气的写法读取这个属性

    @property
    def output_report_no(self) -> str:
        return self.info.report_no

    def setting(self, point_no: str) -> PointSetting:
        return self.points.get(point_no) or PointSetting()

    def point_fak(self, point_no: str) -> Decimal | None:
        """这个点的 fak：逐点填写的优先，否则用项目的值。"""
        s = self.points.get(point_no)
        return s.fak if s is not None and s.fak is not None else self.fak


def new_project(settings: Settings | None = None) -> PlateLoadProject:
    """新建项目。百分表、千斤顶及压力表由每份报告勾选（settings 保留为与其他报告类型一致的参数）。"""
    return PlateLoadProject()


# ---------------------------------------------------------------- 本机设置


def report_no_prefix(settings: Settings) -> str:
    """报告编号前缀（本机设置，各报告类型分开）。"""
    return report_numbers.report_no_prefix(settings, REPORT_TYPE)


def set_report_no_prefix(settings: Settings, prefix: str) -> None:
    report_numbers.set_report_no_prefix(settings, REPORT_TYPE, prefix)


def dial_gauges(settings: Settings) -> list[DialGauge]:
    """本机设置中的全部百分表（与静载共用，存在静载的设置中）。"""
    return static_models.dial_gauges(settings)


def jack_sets(settings: Settings) -> list[JackSet]:
    """本机设置中的全部千斤顶及压力表（与静载共用）。"""
    return static_models.jack_sets(settings)


def type_setup_problems(settings: Settings) -> list[str]:
    """本报告类型自己的设置还缺哪些（公司信息、Logo 各类型共用，另行检查）。"""
    problems = []
    if not report_no_prefix(settings):
        problems.append("报告编号前缀")
    if not dial_gauges(settings):
        problems.append("百分表（与静载共用）")
    if not jack_sets(settings):
        problems.append("千斤顶及压力表（与静载共用）")
    return problems


# ---------------------------------------------------------------- 上传的文件


@dataclass
class LoadedPoint:
    """一个已上传、能读出来的文件。"""

    file: PointFile
    test: PlateTest


@dataclass
class Inputs:
    """从上传的原文件读出的数据：按测试日期排序的各点；读不出来的文件、重复的点号在 errors 中。"""

    points: list[LoadedPoint] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def tests(self) -> list[PlateTest]:
        return [p.test for p in self.points]

    @property
    def dates(self) -> list[date]:
        """各点测试日期，去重、排序。"""
        return sorted({p.test.test_date for p in self.points})


def load_inputs(project: PlateLoadProject, root: Path | str = DEFAULT_DATA_DIR) -> Inputs:
    """读取项目已上传的全部仪器文件，按测试日期排序，同一天按上传顺序（用户 2026-12-07）。"""
    inputs = Inputs()
    seen: dict[str, str] = {}
    for f in project.files:
        try:
            test = read_point(stored_path(root, project, f).read_bytes(), f.filename)
        except FileNotFoundError:
            inputs.errors.append(f"导入数据：“{f.filename}”的原文件不见了，请删除后重新上传")
            continue
        except (FileFormatError, ValueError) as e:
            messages = e.errors if isinstance(e, FileFormatError) else [str(e)]
            inputs.errors += [f"导入数据：{m}" for m in messages]
            continue
        if test.point_no in seen:
            inputs.errors.append(
                f"导入数据：点号 {test.point_no} 重复（“{seen[test.point_no]}”和“{f.filename}”），请删除其中一个")
            continue
        seen[test.point_no] = f.filename
        inputs.points.append(LoadedPoint(f, test))
    order = {id(t): i for i, t in enumerate(sort_points([p.test for p in inputs.points]))}
    inputs.points.sort(key=lambda p: order[id(p.test)])
    return inputs


# ---------------------------------------------------------------- 校验


def pending_dates(project: PlateLoadProject) -> list[str]:
    """报告中要写、还没填写的日期。可以先空着导出（报告中留空），项目列表和项目页面标“日期待定”（用户 2026-12-21）。
    检测日期不在此列：取各点仪器文件的测试日期。"""
    return ["报告日期"] if project.info.report_date is None else []


def validate(project: PlateLoadProject, inputs: Inputs) -> list[str]:
    """检查录入数据和上传文件能否用于出报告，返回中文错误提示列表（为空表示通过）。"""
    errors: list[str] = []
    if not project.files:
        errors.append("导入数据：还没有上传仪器文件")
    errors += inputs.errors
    if project.fak is None:
        errors.append("项目信息未填写设计地基承载力特征值 fak")
    if not project.dial_gauges:
        errors.append("项目信息未勾选百分表")
    if not project.jack_sets:
        errors.append("项目信息未勾选千斤顶及压力表")
    units = {p.test.load_unit for p in inputs.points}
    if len(units) > 1:  # 报告中各点的荷载写法要一致（kN 的文件写 kN，用户 2026-12-16）
        detail = "、".join(f"{p.test.point_no}（{p.test.load_unit}）" for p in inputs.points)
        errors.append(f"导入数据：各点仪器文件的荷载单位不一致：{detail}。请用同一种单位导出")
    for p in inputs.points:
        s = project.setting(p.test.point_no)
        if s.failed and (s.ultimate is None) != (s.settlement is None):
            errors.append(f"导入数据：{p.test.point_no} 手动填写极限荷载时，相应沉降量也要填写（或者两个都不填）")
        if s.failed and s.ultimate is None and p.test.loading_count < 3:
            errors.append(f"导入数据：{p.test.point_no} 只加载了一级，没有“前一级荷载”，请手动填写极限荷载和相应沉降量")
    return errors


# ---------------------------------------------------------------- JSON 互转


def _dec(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


def _to_dec(value: Any, label: str) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        raise ValueError(f"项目文件中“{label}”不是数字") from None


def to_dict(project: PlateLoadProject) -> dict:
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
            "report_date": info.report_date.isoformat() if info.report_date else None,
        },
        "fak": _dec(project.fak),
        "dial_gauges": [{"spec": g.spec, "serial": g.serial} for g in project.dial_gauges],
        "jack_sets": [jack_set_to_dict(j) for j in project.jack_sets],
        "files": [{"stored": f.stored, "filename": f.filename, "uploaded_at": f.uploaded_at} for f in project.files],
        "points": {
            no: {"fak": _dec(s.fak), "failed": s.failed, "ultimate": _dec(s.ultimate), "settlement": _dec(s.settlement)}
            for no, s in project.points.items() if not s.is_default
        },
    }


def from_dict(d: dict) -> PlateLoadProject:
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
        report_date=date.fromisoformat(i["report_date"]) if i.get("report_date") else None,
    )
    points = {
        no: PointSetting(
            fak=_to_dec(s.get("fak"), f"{no} 的 fak"),
            failed=bool(s.get("failed", False)),
            ultimate=_to_dec(s.get("ultimate"), f"{no} 的极限荷载"),
            settlement=_to_dec(s.get("settlement"), f"{no} 的相应沉降量"),
        )
        for no, s in d.get("points", {}).items()
    }
    return PlateLoadProject(
        id=d["id"],
        info=info,
        fak=_to_dec(d.get("fak"), "fak"),
        dial_gauges=[DialGauge(g.get("spec", ""), g.get("serial", "")) for g in d.get("dial_gauges", [])],
        jack_sets=[jack_set_from_dict(j) for j in d.get("jack_sets", [])],
        files=[PointFile(f.get("stored", ""), f.get("filename", ""), f.get("uploaded_at", "")) for f in d.get("files", [])],
        points=points,
    )


def project_store(root: Path | str = DEFAULT_DATA_DIR) -> ProjectStore[PlateLoadProject]:
    """浅层平板载荷试验项目的存储，与其他项目一起放在 data/ 下，靠 report_type 区分。"""
    return ProjectStore(REPORT_TYPE, to_dict, from_dict, root, schema_version=SCHEMA_VERSION)
