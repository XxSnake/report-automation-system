"""识别手写原始记录表（扫描 PDF），把平均值列与 .JY 文件逐行比对（plate-load.md §10）。

用法（先装识别用的包：pip install -e ".[ocr]"）：

    python scripts/record_ocr_check.py 记录表.pdf 点号.JY --out 输出目录

输出目录中：
- cells.csv：每页每行 13 格的识别结果（主要结果；“候选”列为三种图像各自的识别结果）；
- cells.json：同上，供测试和以后的核对页面使用；
- compare.md：逐行比对表（行内自检结果、识别出的平均值、.JY 平均值），以及汇总。

扫描件、.JY 和输出含工程信息，不要放进仓库。
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from reportgen.common.rsjyc_jy import read_jy  # noqa: E402
from reportgen.report_types.plate_load.record_check import (  # noqa: E402
    COLUMNS,
    RELIABLE,
    compare,
    jy_sheet_readings,
    reading_rows,
)


def _num(v) -> str:
    return "" if v is None else f"{v:.2f}"


def write_cells(rows, out: Path) -> None:
    with open(out / "cells.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["页", "行", *COLUMNS, "候选"])
        for r in rows:
            w.writerow([r.page, r.row, *(r.text(c) for c in range(len(COLUMNS))),
                        " ; ".join("/".join(cell) for cell in r.cells if any(cell))])
    data = [{"page": r.page, "row": r.row, "cells": [list(c) for c in r.cells]} for r in rows]
    (out / "cells.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def write_compare(rows, jy, out: Path) -> str:
    sheet = reading_rows(rows)
    expected = jy_sheet_readings(jy.readings)
    result = compare(sheet, jy.readings)
    lines = [
        f"# 记录表识别与 .JY 比对：{jy.point_no}",
        "",
        f"记录表读数行 {len(sheet)} 行，.JY 读数（不含每级 0 分钟）{len(expected)} 条。",
    ]
    if len(sheet) != len(expected):
        lines.append("**行数不同，下面按顺序对应的结果不可靠，请先核对漏行、多行。**")
    status = Counter(c.sheet.status for c in result)
    same = sum(c.matches for c in result)
    lines += [
        f"识别出的平均值与 .JY 相同 {same} 行，不同 {len(result) - same} 行。"
        f"行内自检：{'，'.join(f'{k} {v} 行' for k, v in status.items())}。",
        "",
        "| 页 | 行 | 荷载 | 经过时间 | 1号表 | 2号表 | 3号表 | 4号表 | 四表平均 | 平均值 | 自检 | 取值 | .JY | 比对 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for c in result:
        s, j = c.sheet, c.jy
        lines.append(
            "| " + " | ".join([
                str(s.page), str(s.row), str(j.load) if j else "", str(j.minutes) if j else s.minutes_text,
                *(_num(g) for g in s.gauges), _num(s.gauge_mean), _num(s.average), s.status, _num(s.value),
                _num(j.average) if j else "", "相同" if c.matches else "**不同**",
            ]) + " |"
        )
    text = "\n".join(lines) + "\n"
    (out / "compare.md").write_text(text, encoding="utf-8")
    return lines[2] + "\n" + lines[3 if len(sheet) == len(expected) else 4]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("pdf", type=Path)
    ap.add_argument("jy", type=Path)
    ap.add_argument("--out", type=Path, default=Path("record_ocr_out"))
    args = ap.parse_args()

    from reportgen.report_types.plate_load.record_ocr import recognize_pdf

    args.out.mkdir(parents=True, exist_ok=True)
    rows = recognize_pdf(args.pdf)
    write_cells(rows, args.out)
    jy = read_jy(args.jy.read_bytes())
    print(write_compare(rows, jy, args.out))
    reliable = sum(1 for r in reading_rows(rows) if r.status == RELIABLE)
    print(f"自检一致 {reliable} 行；结果在 {args.out}")


if __name__ == "__main__":
    main()
