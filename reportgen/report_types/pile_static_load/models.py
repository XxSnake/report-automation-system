"""基桩静载试验的录入数据结构（pile-static-load.md §2）。

只包含“人录入的东西”和上传文件的记录（design.md §7）。每根桩的数据不录入、也不存进项目文件：
上传的仪器文件（每根桩一个）保存在 data/<项目编号>/ 下（不入库），每次从原文件读取（`load_inputs`）。
逐根桩录入的只有 Ra（与项目的值不同时）、是否破坏、桩型（多种桩型时）、破坏桩手动填写的极限承载力和相应沉降，
按桩号保存在 `piles` 中。

数值为 Decimal，转成 JSON 时保存为字符串；日期保存为 ISO 格式（YYYY-MM-DD）。
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from reportgen.common import report_no as report_numbers
from reportgen.common.errors import ValidationError  # noqa: F401  与其他报告类型一致，沿用 models.ValidationError
from reportgen.common.settings import Settings
from reportgen.common.storage import DEFAULT_DATA_DIR, ProjectStore
from reportgen.report_types.pile_low_strain.models import PARTICIPANT_ROLES, Participants  # noqa: F401  4 个固定角色

from .readers import FileFormatError, PileTest, pile_sort_key, read_pile

REPORT_TYPE = "pile_static_load"
REPORT_TYPE_NAME = "基桩静载试验"
SCHEMA_VERSION = 1  # 本报告类型的数据版本（各报告类型各自编号）

MAX_PILE_TYPES = 2  # 一般一种桩型，最多两种（同低应变）


@dataclass
class ProjectInfo:
    report_no: str = ""  # 完整报告编号（含本机设置的前缀）
    project_name: str = ""
    project_address: str = ""
    client: str = ""  # 委托单位
    client_phone: str = ""  # 联系电话
    participants: Participants = field(default_factory=Participants)
    inspectors: list[str] = field(default_factory=list)
    report_date: date | None = None
    # 检测日期不录入：取各桩仪器文件的测试日期（§3.5）


@dataclass
class PileFile:
    """已上传的一根桩的仪器文件：保存的文件名（data/<项目编号>/ 下）、原文件名、上传时间。"""

    stored: str
    filename: str
    uploaded_at: str


@dataclass
class PileSetting:
    """逐根桩录入的内容（按桩号保存）。没有录入的为 None / False，用项目的默认值。"""

    ra: Decimal | None = None  # 与项目的 Ra 不同时填写（§3.2）
    failed: bool = False  # 检测人员确认破坏（§3.3），默认未破坏
    pile_type: str = ""  # 多种桩型时选择；为空时用第一种
    ultimate: Decimal | None = None  # 破坏桩手动填写的极限承载力（缓变型等，§3.3）；为空时取前一级荷载
    settlement: Decimal | None = None  # 破坏桩手动填写的相应沉降量；为空时取前一级的累计沉降

    @property
    def is_default(self) -> bool:
        return self == PileSetting()


@dataclass(frozen=True)
class DialGauge:
    """百分表：规格（如“0～50mm”）、编号。"""

    spec: str
    serial: str

    @property
    def key(self) -> str:
        return self.serial


@dataclass(frozen=True)
class JackSet:
    """千斤顶及压力表（固定配套，作为一套勾选；用户 2026-12-03 确定）。

    一套只有一个仪器编号（用户 2026-12-07：千斤顶和压力表共用一个编号）；规格仍分千斤顶、压力表两项。
    """

    jack_spec: str  # 如“320t”
    gauge_spec: str  # 如“0～100MPa”
    serial: str  # 如“QJD-01”

    @property
    def key(self) -> str:
        return self.serial


def merge_serials(jack_serial: str, gauge_serial: str) -> str:
    """旧版的千斤顶编号、压力表编号合成一个编号：相同或有一个为空时取那一个；不同时用“、”连接，不丢信息
    （用户可在设置中修改）。"""
    jack_serial, gauge_serial = jack_serial.strip(), gauge_serial.strip()
    if not gauge_serial or gauge_serial == jack_serial:
        return jack_serial
    if not jack_serial:
        return gauge_serial
    return f"{jack_serial}、{gauge_serial}"


def jack_set_from_dict(d: dict) -> JackSet:
    """读本机设置或项目文件中的一套千斤顶及压力表。旧版（2026-12-07 前）存的是 jack_serial、gauge_serial 两个编号，
    读取时用 merge_serials 合成一个（不升 schema_version，见 design.md §9）。"""
    serial = d.get("serial")
    if not isinstance(serial, str):
        serial = merge_serials(_text(d.get("jack_serial")), _text(d.get("gauge_serial")))
    return JackSet(_text(d.get("jack_spec")), _text(d.get("gauge_spec")), serial.strip())


def jack_set_to_dict(j: JackSet) -> dict:
    return {"jack_spec": j.jack_spec, "gauge_spec": j.gauge_spec, "serial": j.serial}


@dataclass
class StaticLoadProject:
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    info: ProjectInfo = field(default_factory=ProjectInfo)
    pile_types: list[str] = field(default_factory=list)  # 桩型，如“旋挖钻孔灌注桩”，最多两种
    total_piles: int | None = None  # 施工总根数（计算抽检比例）
    ra: Decimal | None = None  # 设计单桩竖向抗压承载力特征值 Ra (kN)，全项目一个值（§3.2）
    # 检测仪器（用户 2026-12-03 确定）：百分表、千斤顶及压力表在本机设置中录入全部，每份报告勾选；
    # 勾选时把规格和编号复制进项目，以后改了设置，旧项目的仪器不变。
    # 报告中只列这两类，不写静载荷测试仪等其他设备（用户 2026-12-07 确定，原先的“固定文字”已去掉）
    dial_gauges: list[DialGauge] = field(default_factory=list)
    jack_sets: list[JackSet] = field(default_factory=list)
    files: list[PileFile] = field(default_factory=list)  # 上传的仪器文件，每根桩一个
    piles: dict[str, PileSetting] = field(default_factory=dict)  # 键为桩号

    simulated = False  # 本报告类型不做模拟数据；界面公共部分按室内空气的写法读取这个属性

    @property
    def output_report_no(self) -> str:
        return self.info.report_no

    def setting(self, pile_no: str) -> PileSetting:
        return self.piles.get(pile_no) or PileSetting()

    def pile_ra(self, pile_no: str) -> Decimal | None:
        """这根桩的 Ra：逐根填写的优先，否则用项目的值。"""
        s = self.piles.get(pile_no)
        return s.ra if s is not None and s.ra is not None else self.ra

    def pile_type(self, pile_no: str) -> str:
        """这根桩的桩型：逐根选择的（且仍在项目桩型中）优先，否则用第一种。"""
        types = [t for t in self.pile_types if t.strip()]
        chosen = self.setting(pile_no).pile_type
        if chosen and chosen in types:
            return chosen
        return types[0] if types else ""


def new_project(settings: Settings | None = None) -> StaticLoadProject:
    """新建项目。百分表、千斤顶及压力表由每份报告勾选（settings 保留为与其他报告类型一致的参数）。"""
    return StaticLoadProject()


# ---------------------------------------------------------------- 本机设置


def report_no_prefix(settings: Settings) -> str:
    """报告编号前缀（本机设置，各报告类型分开）。"""
    return report_numbers.report_no_prefix(settings, REPORT_TYPE)


def set_report_no_prefix(settings: Settings, prefix: str) -> None:
    report_numbers.set_report_no_prefix(settings, REPORT_TYPE, prefix)


def _section(settings: Settings) -> dict:
    value = settings.report_types.get(REPORT_TYPE, {})
    return value if isinstance(value, dict) else {}


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def dial_gauges(settings: Settings) -> list[DialGauge]:
    """本机设置中的全部百分表（report_types.pile_static_load.dial_gauges）。"""
    items = _section(settings).get("dial_gauges", [])
    if not isinstance(items, list):
        return []
    return [DialGauge(_text(i.get("spec")), _text(i.get("serial"))) for i in items
            if isinstance(i, dict) and _text(i.get("serial"))]


def jack_sets(settings: Settings) -> list[JackSet]:
    """本机设置中的全部千斤顶及压力表（每套一项，report_types.pile_static_load.jack_sets）。旧版的两个编号合成一个。"""
    items = _section(settings).get("jack_sets", [])
    if not isinstance(items, list):
        return []
    jacks = [jack_set_from_dict(i) for i in items if isinstance(i, dict)]
    return [j for j in jacks if j.serial]


def set_instruments(settings: Settings, gauges: list[DialGauge], jacks: list[JackSet]) -> None:
    section = settings.section(REPORT_TYPE)
    # 旧版的“检测仪器清单”（instruments）和“固定文字”（fixed_instruments）已不用（用户 2026-12-07），保存时去掉
    section.pop("instruments", None)
    section.pop("fixed_instruments", None)
    section["dial_gauges"] = [{"spec": g.spec, "serial": g.serial} for g in gauges]
    section["jack_sets"] = [jack_set_to_dict(j) for j in jacks]


def normalize_lines(text: str) -> str:
    """多行文字：去掉每行首尾空白和空行。"""
    return "\n".join(line.strip() for line in (text or "").splitlines() if line.strip())


def type_setup_problems(settings: Settings) -> list[str]:
    """本报告类型自己的设置还缺哪些（公司信息、Logo 各类型共用，另行检查）。"""
    problems = []
    if not report_no_prefix(settings):
        problems.append("报告编号前缀")
    if not dial_gauges(settings):
        problems.append("百分表")
    if not jack_sets(settings):
        problems.append("千斤顶及压力表")
    return problems


# ---------------------------------------------------------------- 上传的文件


def files_dir(root: Path | str, project_id: str) -> Path:
    """项目上传文件的文件夹：data/<项目编号>/（data/ 不入库）。项目编号已由 ProjectStore 限制字符。"""
    return Path(root) / project_id


_STORED_NAME = re.compile(r"^[0-9a-f]{32}\.docx$")


def stored_path(root: Path | str, project: StaticLoadProject, f: PileFile) -> Path:
    if not _STORED_NAME.match(f.stored):  # 项目文件被手改时，不读 data/<项目编号>/ 以外的文件
        raise ValueError(f"项目文件中保存的文件名不对：{f.stored}")
    return files_dir(root, project.id) / f.stored


def new_stored_name() -> str:
    return uuid.uuid4().hex + ".docx"


@dataclass
class LoadedPile:
    """一个已上传、能读出来的文件。"""

    file: PileFile
    test: PileTest


@dataclass
class Inputs:
    """从上传的原文件读出的数据：按桩号排序的各桩；读不出来的文件、重复的桩号在 errors 中。"""

    piles: list[LoadedPile] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def tests(self) -> list[PileTest]:
        return [p.test for p in self.piles]

    @property
    def dates(self) -> list[date]:
        """各桩测试日期，去重、排序（§3.5）。"""
        return sorted({p.test.test_date for p in self.piles})


def load_inputs(project: StaticLoadProject, root: Path | str = DEFAULT_DATA_DIR) -> Inputs:
    """读取项目已上传的全部仪器文件，按桩号中的数字排序（§1.2）。"""
    inputs = Inputs()
    seen: dict[str, str] = {}
    for f in project.files:
        try:
            test = read_pile(stored_path(root, project, f).read_bytes(), f.filename)
        except FileNotFoundError:
            inputs.errors.append(f"导入数据：“{f.filename}”的原文件不见了，请删除后重新上传")
            continue
        except (FileFormatError, ValueError) as e:
            messages = e.errors if isinstance(e, FileFormatError) else [str(e)]
            inputs.errors += [f"导入数据：{m}" for m in messages]
            continue
        if test.pile_no in seen:
            inputs.errors.append(f"导入数据：桩号 {test.pile_no} 重复（“{seen[test.pile_no]}”和“{f.filename}”），请删除其中一个")
            continue
        seen[test.pile_no] = f.filename
        inputs.piles.append(LoadedPile(f, test))
    inputs.piles.sort(key=lambda p: pile_sort_key(p.test.pile_no))
    return inputs


# ---------------------------------------------------------------- 校验


def pending_dates(project: StaticLoadProject) -> list[str]:
    """报告中要写、还没填写的日期。可以先空着导出（报告中留空），项目列表和项目页面标“日期待定”（用户 2026-12-21）。
    检测日期不在此列：取各桩仪器文件的测试日期。"""
    return ["报告日期"] if project.info.report_date is None else []


def validate(project: StaticLoadProject, inputs: Inputs) -> list[str]:
    """检查录入数据和上传文件能否用于出报告（§7），返回中文错误提示列表（为空表示通过）。"""
    errors: list[str] = []
    if not project.files:
        errors.append("导入数据：还没有上传仪器文件")
    errors += inputs.errors
    types = [t for t in project.pile_types if t.strip()]
    if not types:
        errors.append("项目信息未填写桩型")
    elif len(types) > MAX_PILE_TYPES:
        errors.append(f"项目信息：桩型最多 {MAX_PILE_TYPES} 种")
    if project.total_piles is None:
        errors.append("项目信息未填写施工总根数")
    elif inputs.piles and project.total_piles < len(inputs.piles):
        errors.append(f"项目信息：施工总根数（{project.total_piles}）小于检测根数（{len(inputs.piles)}）")
    if project.ra is None:
        errors.append("项目信息未填写设计单桩竖向抗压承载力特征值 Ra")
    if not project.dial_gauges:
        errors.append("项目信息未勾选百分表")
    if not project.jack_sets:
        errors.append("项目信息未勾选千斤顶及压力表")
    for p in inputs.piles:
        s = project.setting(p.test.pile_no)
        if s.failed and (s.ultimate is None) != (s.settlement is None):
            errors.append(f"导入数据：{p.test.pile_no} 手动填写极限承载力时，相应沉降量也要填写（或者两个都不填）")
        if s.failed and s.ultimate is None and p.test.loading_count < 3:
            errors.append(f"导入数据：{p.test.pile_no} 只加载了一级，没有“前一级荷载”，请手动填写极限承载力和相应沉降量")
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


def to_dict(project: StaticLoadProject) -> dict:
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
        "pile_types": list(project.pile_types),
        "total_piles": project.total_piles,
        "ra": _dec(project.ra),
        "dial_gauges": [{"spec": g.spec, "serial": g.serial} for g in project.dial_gauges],
        "jack_sets": [jack_set_to_dict(j) for j in project.jack_sets],
        "files": [{"stored": f.stored, "filename": f.filename, "uploaded_at": f.uploaded_at} for f in project.files],
        "piles": {
            no: {"ra": _dec(s.ra), "failed": s.failed, "pile_type": s.pile_type,
                 "ultimate": _dec(s.ultimate), "settlement": _dec(s.settlement)}
            for no, s in project.piles.items() if not s.is_default
        },
    }


def from_dict(d: dict) -> StaticLoadProject:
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
    piles = {
        no: PileSetting(
            ra=_to_dec(s.get("ra"), f"{no} 的 Ra"),
            failed=bool(s.get("failed", False)),
            pile_type=s.get("pile_type", ""),
            ultimate=_to_dec(s.get("ultimate"), f"{no} 的极限承载力"),
            settlement=_to_dec(s.get("settlement"), f"{no} 的相应沉降量"),
        )
        for no, s in d.get("piles", {}).items()
    }
    return StaticLoadProject(
        id=d["id"],
        info=info,
        pile_types=list(d.get("pile_types", [])),
        total_piles=d.get("total_piles"),
        ra=_to_dec(d.get("ra"), "Ra"),
        dial_gauges=[DialGauge(g.get("spec", ""), g.get("serial", "")) for g in d.get("dial_gauges", [])],
        # 旧版项目每套有千斤顶、压力表两个编号，读取时合成一个（merge_serials）
        jack_sets=[jack_set_from_dict(j) for j in d.get("jack_sets", [])],
        # 旧版项目的 instruments / fixed_instruments（检测仪器固定文字）已不用，读取时忽略（用户 2026-12-07）
        files=[PileFile(f.get("stored", ""), f.get("filename", ""), f.get("uploaded_at", "")) for f in d.get("files", [])],
        piles=piles,
    )


def project_store(root: Path | str = DEFAULT_DATA_DIR) -> ProjectStore[StaticLoadProject]:
    """基桩静载试验项目的存储，与其他项目一起放在 data/ 下，靠 report_type 区分。"""
    return ProjectStore(REPORT_TYPE, to_dict, from_dict, root, schema_version=SCHEMA_VERSION)
