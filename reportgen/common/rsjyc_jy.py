"""RS-JYC 静载荷测试分析系统软件的数据文件（.JY）：读取，以及以已有文件为模板生成新文件。

用途：扫描手写原始记录、识别后生成 .JY，用 RS 软件“打开”，曲线、汇总表、导出 Word 照常（docs/scan-to-jy.md）。
软件没有导入功能，录入界面只能手工输入；.JY 的格式由用户 2026-12-16 提供的样例（平板载荷 3-13#）分析得出，
用户已用 RS 软件验证：改了点号和一个读数的文件能正常打开、改动生效。

格式（小端序；未认出的字节一律按模板原样保留）：

| 偏移 | 内容 |
|---|---|
| 0 | `@RS-JYC\\0` |
| 12 | 工程名称，GBK，32 字节（软件截断，末尾补 0） |
| 44 | 试验点号，GBK，16 字节 |
| 60 | 测试日期时间，int32 Unix 时间戳（按北京时间 UTC+8 换算；日期时刻由用户输入，用户 2026-12-17） |
| 76 | 压板面积（㎡），double。用户 2026-12-24 把 1 ㎡ 的文件在 RS 软件里只改成 0.5 ㎡ 另存，对比认出；偏移 124 处另有一个 1.0，改面积时不变，不是面积 |
| 136、184 | 加载、卸载各级的读数间隔（int32 × 12，如 10、10、10、15、15、30……） |
| 520 | int32：从偏移 520 到读数记录末尾的字节数 |
| 644 起 | 读数记录，每条 120 字节：int32 级数、int32 加载 1 / 卸载 0、int32 荷载、int32 经过时间(min)、
          double × 12 通道读数、double 平均值。用户只在通道 1 录入平均值（其余为 0） |
| 记录之后 | 尾部（固定长度，按模板）：其中偏移 +520 为工程名称全称（GBK，128 字节）；
          +648 为软件界面显示的压板面积文字（GBK，如“1.000 ㎡”；用户 2026-12-24：只改偏移 76 时软件仍显示 1 ㎡，
          两处都改才显示 0.5）；+1072 起为各级荷载表，每级 168 字节：int32 荷载×1000、int32 卸载标志、int32 级数，+84 处同样三项再写一遍 |

荷载单位、试验类型（地基/桩）等设置项的位置还没有完全认出：生成时照抄模板，
所以模板要与新文件的单位、级数相同（`write_jy` 检查级数）。压板面积已认出，`write_jy` 按参数写入，不写则保留模板的。
RS 软件重新保存的文件，记录之后的尾部里有几处未初始化的杂值（如每级荷载表 +100、+156 处的整数 10 或 0），与面积无关，不用管。
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from reportgen.common.rounding import round_to, to_decimal

MAGIC = b"@RS-JYC\x00"
NAME_OFFSET, NAME_SIZE = 12, 32
POINT_OFFSET, POINT_SIZE = 44, 16
TIME_OFFSET = 60
AREA_OFFSET = 76
LENGTH_OFFSET = 520
RECORDS_OFFSET = 644
RECORD_SIZE = 120
CHANNELS = 12
FULL_NAME_IN_TAIL, FULL_NAME_SIZE = 520, 128  # 尾部内的偏移
AREA_TEXT_IN_TAIL, AREA_TEXT_SIZE = 648, 16  # 只写这一段，其后照抄模板
STAGES_IN_TAIL, STAGE_SIZE, STAGE_COPY = 1072, 168, 84
LOAD_SCALE = 1000  # 尾部荷载表中荷载 × 1000
TZ = timezone(timedelta(hours=8))  # 软件按 Windows 本地时间（北京时间）保存时间戳

_RECORD = struct.Struct("<4i13d")


class JyFormatError(ValueError):
    """文件不是能识别的 .JY，或与模板不符。"""


@dataclass(frozen=True)
class JyRecord:
    """一次读数：第几级、加载还是卸载、荷载、本级经过时间、平均沉降（mm，录在通道 1 和平均值）。"""

    stage: int
    loading: bool
    load: int
    time: int
    settlement: float


@dataclass
class JyFile:
    project_name: str  # 尾部的全称（文件头只有截断的 32 字节）
    point_no: str
    test_time: datetime  # 北京时间（不带时区）
    plate_area: float  # 压板面积，㎡
    plate_area_text: str  # 尾部的面积文字，软件界面显示的是它
    records: list[JyRecord]
    stage_loads: list[int]  # 尾部荷载表中各级的荷载（第 1 级起）
    raw: bytes  # 原文件，作模板用

    @property
    def records_end(self) -> int:
        return RECORDS_OFFSET + RECORD_SIZE * len(self.records)


def _cstr(b: bytes) -> str:
    return b.split(b"\x00", 1)[0].decode("gbk", errors="replace")


def read_jy(content: bytes) -> JyFile:
    if not content.startswith(MAGIC):
        raise JyFormatError("不是 RS-JYC 的 .JY 数据文件（开头不是 @RS-JYC）")
    length = struct.unpack_from("<i", content, LENGTH_OFFSET)[0]
    end = LENGTH_OFFSET + length
    if end > len(content) or (end - RECORDS_OFFSET) % RECORD_SIZE:
        raise JyFormatError(f"读数记录的长度不对（{length}），可能是不同版本的软件保存的文件")
    records = []
    for off in range(RECORDS_OFFSET, end, RECORD_SIZE):
        stage, loading, load, time, *values = _RECORD.unpack_from(content, off)
        records.append(JyRecord(stage, bool(loading), load, time, round(values[CHANNELS], 6)))
    tail = end
    stage_count = max((r.stage for r in records), default=0)
    stage_loads = [struct.unpack_from("<i", content, tail + STAGES_IN_TAIL + STAGE_SIZE * k)[0] // LOAD_SCALE
                   for k in range(stage_count)]
    return JyFile(
        project_name=_cstr(content[tail + FULL_NAME_IN_TAIL: tail + FULL_NAME_IN_TAIL + FULL_NAME_SIZE]),
        point_no=_cstr(content[POINT_OFFSET:POINT_OFFSET + POINT_SIZE]),
        test_time=datetime.fromtimestamp(struct.unpack_from("<i", content, TIME_OFFSET)[0], TZ).replace(tzinfo=None),
        plate_area=struct.unpack_from("<d", content, AREA_OFFSET)[0],
        plate_area_text=_cstr(content[tail + AREA_TEXT_IN_TAIL: tail + AREA_TEXT_IN_TAIL + AREA_TEXT_SIZE]),
        records=records,
        stage_loads=stage_loads,
        raw=content,
    )


def _gbk_field(text: str, size: int) -> bytes:
    """GBK 编码，截到 size - 1 字节（不截断半个汉字），末尾补 0。"""
    data = text.encode("gbk")
    cut = size - 1
    while len(data) > cut:
        data = data[:-1]
        try:
            data.decode("gbk")
        except UnicodeDecodeError:
            continue
    return data.ljust(size, b"\x00")


def _truncated_name(text: str) -> bytes:
    """文件头里的工程名称：软件直接截取前 31 字节（可能截在半个汉字处），末尾补 0。用户样例即如此。"""
    return text.encode("gbk")[:NAME_SIZE - 1].ljust(NAME_SIZE, b"\x00")


def _area_text(plate_area: float) -> str:
    """软件界面显示的面积文字：修约到 3 位小数（如 1.000、0.500）。用 Decimal 按项目规定修约，
    不用 float 格式化（0.5015 的 float 格式化得 0.501，GB/T 8170 应为 0.502）。"""
    return str(round_to(to_decimal(plate_area), 3))


def write_jy(template: JyFile, *, project_name: str, point_no: str, test_time: datetime,
             records: list[JyRecord], plate_area: float | None = None) -> bytes:
    """以 template 为模板生成新文件：替换工程名称、点号、测试时间、压板面积（不给则保留模板的）、读数记录和尾部荷载表，其余字节照抄。"""
    stages = sorted({r.stage for r in records})
    if stages != list(range(1, len(template.stage_loads) + 1)):
        raise JyFormatError(f"新数据有 {len(stages)} 级，模板是 {len(template.stage_loads)} 级：请用级数相同的 .JY 作模板")
    raw = template.raw
    tail = raw[template.records_end:]
    out = bytearray(raw[:RECORDS_OFFSET])
    out[NAME_OFFSET:NAME_OFFSET + NAME_SIZE] = _truncated_name(project_name)
    out[POINT_OFFSET:POINT_OFFSET + POINT_SIZE] = _gbk_field(point_no, POINT_SIZE)
    struct.pack_into("<i", out, TIME_OFFSET, int(test_time.replace(tzinfo=TZ).timestamp()))
    if plate_area is not None:
        if not plate_area > 0:
            raise JyFormatError(f"压板面积应大于 0，实际 {plate_area}")
        struct.pack_into("<d", out, AREA_OFFSET, plate_area)
    for r in records:
        values = [r.settlement] + [0.0] * (CHANNELS - 1) + [r.settlement]
        out += _RECORD.pack(r.stage, int(r.loading), r.load, r.time, *values)
    struct.pack_into("<i", out, LENGTH_OFFSET, len(out) - LENGTH_OFFSET)
    tail = bytearray(tail)
    tail[FULL_NAME_IN_TAIL:FULL_NAME_IN_TAIL + FULL_NAME_SIZE] = _gbk_field(project_name, FULL_NAME_SIZE)
    if plate_area is not None:
        tail[AREA_TEXT_IN_TAIL:AREA_TEXT_IN_TAIL + AREA_TEXT_SIZE] = _gbk_field(f"{_area_text(plate_area)} ㎡", AREA_TEXT_SIZE)
    loads = {r.stage: r.load for r in records}
    for k in range(1, len(stages) + 1):
        for copy in (0, STAGE_COPY):
            struct.pack_into("<i", tail, STAGES_IN_TAIL + STAGE_SIZE * (k - 1) + copy, loads[k] * LOAD_SCALE)
    return bytes(out + tail)
