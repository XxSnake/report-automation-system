"""识别结果（transcript）：一个试验点的手写原始记录转成的数据，JSON 保存，人核对后用于生成 .JY。

JSON 格式（每级荷载一项，按记录顺序；时间为本级经过时间 min；读数单位 mm）：

    {
      "project_name": "示例工程",
      "point_no": "3-13#",
      "test_time": "2026-09-17 16:46",
      "plate_area": 0.5,
      "stages": [
        {"load": 40, "readings": [
            {"time": 10, "gauges": [0.27, 0.28, 0.33, 0.35], "avg": 0.31},
            ...]},
        ...
      ]
    }

- plate_area 为压板面积（㎡），记录表头“承压板面积”；不写按 1 ㎡；
- 读数写成字符串或数字都可以（"0.31" 或 0.31），内部一律转成 Decimal；看不清的格子写 null，并可加 "note"；
- 人对照扫描件确认过的行加 "confirmed": true（如手写平均值与四块表平均差 0.01，以手写为准）；
- 加载、卸载由荷载变化判断：比上一级大为加载，小或相等（含最后的 0）为卸载；
- 每级 0 分钟的读数不用写：生成 .JY 时自动取上一级最后的平均值（第 1 级为 0），与 RS 软件保存的文件一致。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path


@dataclass
class Reading:
    time: int
    gauges: list[Decimal | None]
    avg: Decimal | None
    note: str = ""
    confirmed: bool = False  # 人对照扫描件确认过（核对不再提示这一行）


@dataclass
class Stage:
    load: int
    readings: list[Reading] = field(default_factory=list)
    loading: bool = True  # 由 Transcript 根据荷载变化填写


@dataclass
class Transcript:
    project_name: str
    point_no: str
    test_time: datetime
    stages: list[Stage]
    plate_area: Decimal = Decimal(1)  # 压板面积，㎡


class TranscriptError(ValueError):
    pass


def _dec(value, where: str) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value).strip())
    except InvalidOperation:
        raise TranscriptError(f"{where}：“{value}”不是数字") from None


def from_dict(d: dict) -> Transcript:
    try:
        test_time = datetime.strptime(str(d.get("test_time", "")).strip(), "%Y-%m-%d %H:%M")
    except ValueError:
        raise TranscriptError("test_time 应写成 2026-09-17 16:46 这样的格式") from None
    stages: list[Stage] = []
    previous = None
    for i, s in enumerate(d.get("stages", []), start=1):
        load = s.get("load")
        if not isinstance(load, int):
            raise TranscriptError(f"第 {i} 级的荷载应为整数（kN），实际“{load}”")
        readings = []
        for r in s.get("readings", []):
            where = f"第 {i} 级（{load}）{r.get('time')}min"
            gauges = [_dec(g, where) for g in r.get("gauges", [])]
            readings.append(Reading(int(r["time"]), gauges, _dec(r.get("avg"), where), str(r.get("note", "")),
                                    bool(r.get("confirmed", False))))
        stages.append(Stage(load, readings, loading=previous is None or load > previous))
        previous = load
    if not stages:
        raise TranscriptError("没有任何一级的读数")
    area = _dec(d.get("plate_area", 1), "plate_area")
    if area is None or area <= 0:
        raise TranscriptError(f"plate_area（压板面积，㎡）应大于 0，实际“{d.get('plate_area')}”")
    return Transcript(str(d.get("project_name", "")).strip(), str(d.get("point_no", "")).strip(), test_time, stages, area)


def load(path: Path | str) -> Transcript:
    return from_dict(json.loads(Path(path).read_text(encoding="utf-8")))
