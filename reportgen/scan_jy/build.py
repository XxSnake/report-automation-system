"""由识别结果生成 .JY（docs/scan-to-jy.md §4）。

每级先写 0 分钟一条（取上一级最后的平均值，第 1 级为 0），再写各次读数；读数只写平均值（录在通道 1 和平均值），
与用户在 RS 软件中的录入方式、软件保存的文件一致。有看不清的格子时不生成。
"""

from __future__ import annotations

from decimal import Decimal

from reportgen.common.rsjyc_jy import JyFile, JyRecord, write_jy

from .transcript import Transcript


def records(t: Transcript) -> list[JyRecord]:
    out: list[JyRecord] = []
    last = Decimal(0)
    for k, s in enumerate(t.stages, start=1):
        out.append(JyRecord(k, s.loading, s.load, 0, float(last)))
        for r in s.readings:
            if r.avg is None:
                raise ValueError(f"第 {k} 级 {s.load}kN {r.time}min 的平均值看不清，确认后才能生成")
            out.append(JyRecord(k, s.loading, s.load, r.time, float(r.avg)))
            last = r.avg
    return out


def build(t: Transcript, template: JyFile) -> bytes:
    return write_jy(template, project_name=t.project_name, point_no=t.point_no, test_time=t.test_time,
                    plate_area=float(t.plate_area), records=records(t))


def summary(t: Transcript) -> list[tuple[int, int, Decimal, Decimal]]:
    """各级汇总（与 RS 软件导出的汇总表对照用）：(级数, 荷载, 本级沉降, 累计沉降)。"""
    rows = []
    last = Decimal(0)
    for k, s in enumerate(t.stages, start=1):
        final = s.readings[-1].avg if s.readings and s.readings[-1].avg is not None else last
        rows.append((k, s.load, final - last, final))
        last = final
    return rows
