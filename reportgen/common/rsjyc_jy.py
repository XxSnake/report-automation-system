"""读取 RS-JYC 静载荷测试仪软件的数据文件（.JY）。

.JY 是软件“保存”“打开”用的二进制文件，里面是一个试验点（桩）的全部原始读数，导出的 Word 汇总表就是由它算出来的。
格式没有公开文档，下面是用 2026-12-16 用户上传的一个平板载荷点（3-13#，荷载 kN）对照 Word 汇总表解出来的，
只写已经核对过的字段：

- 偏移 0：魔数 ``@RS-JYC\\0``（8 字节）；
- 偏移 12～43：工程名称，GBK，定长 32 字节（长名称被截断，可能截在半个汉字上）；
- 偏移 44～59：试验点号（桩号），GBK，定长 16 字节，0 结尾；
- 偏移 60：int32，像是测试开始时间的 Unix 时间戳（日期与 Word 的测试日期相同，时区未核对，暂不读取）；
- 偏移 644 起：读数记录，每条 120 字节（小端）：
  int32 级数（从 1 起，加载、卸载连续编号）、int32 加载 1 / 卸载 0、int32 荷载、int32 本级经过时间(min)，
  其后 13 个 double：12 个通道（百分表）读数和平均值（mm）。没有用到的通道为 0。
  记录之后是其他数据（第一个 int32 不是合理的级数），读到那里为止。

软件里只录了通道 1（填的是手写记录的“平均值”），所以平均值 = 通道 1。

读数以 double 存储，用 ``repr`` 的最短写法转成 Decimal（0.31 存为 0.30999…，读出 0.31），不参与 float 计算。
用户已在软件里打开过改动后的 .JY（改点号和一个读数），能正常打开（2026-12-16），说明以上字段的理解是对的。
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from decimal import Decimal

MAGIC = b"@RS-JYC\0"
NAME_OFFSET, NAME_SIZE = 12, 32
POINT_OFFSET, POINT_SIZE = 44, 16
RECORDS_OFFSET = 644
RECORD_SIZE = 120
CHANNELS = 12
MAX_STAGE = 100  # 级数超过它就不是读数记录了


class JyFormatError(ValueError):
    """不是 RS-JYC 的 .JY 文件，或结构与已知格式不符。"""


@dataclass(frozen=True)
class JyReading:
    """一次读数。"""

    stage: int  # 级数，从 1 起
    loading: bool  # True 加载，False 卸载
    load: int  # 荷载（单位同导出 Word 的表头：kN 或 kPa）
    minutes: int  # 本级经过时间 (min)，0 为加（卸）载后的初读数
    channels: tuple[Decimal, ...]  # 12 个通道的读数 (mm)
    average: Decimal  # 平均值 (mm)


@dataclass(frozen=True)
class JyFile:
    project_name: str  # 可能被截断
    point_no: str
    readings: list[JyReading]


def _text(raw: bytes) -> str:
    return raw.split(b"\0", 1)[0].decode("gbk", errors="replace").strip()


def _dec(x: float) -> Decimal:
    return Decimal(repr(x))


def read_jy(content: bytes) -> JyFile:
    if not content.startswith(MAGIC):
        raise JyFormatError("不是 RS-JYC 的 .JY 文件（文件头不对）")
    if len(content) < RECORDS_OFFSET + RECORD_SIZE:
        raise JyFormatError(".JY 文件太短，没有读数记录")
    readings: list[JyReading] = []
    pos = RECORDS_OFFSET
    while pos + RECORD_SIZE <= len(content):
        stage, loading, load, minutes = struct.unpack_from("<4i", content, pos)
        if not (1 <= stage <= MAX_STAGE and loading in (0, 1) and load >= 0 and minutes >= 0):
            break
        values = struct.unpack_from(f"<{CHANNELS + 1}d", content, pos + 16)
        readings.append(
            JyReading(stage, loading == 1, load, minutes, tuple(_dec(v) for v in values[:CHANNELS]), _dec(values[-1]))
        )
        pos += RECORD_SIZE
    if not readings:
        raise JyFormatError(".JY 文件中没有读到读数记录")
    return JyFile(
        project_name=_text(content[NAME_OFFSET : NAME_OFFSET + NAME_SIZE]),
        point_no=_text(content[POINT_OFFSET : POINT_OFFSET + POINT_SIZE]),
        readings=readings,
    )
