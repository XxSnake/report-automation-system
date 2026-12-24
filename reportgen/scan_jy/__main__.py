"""命令行（技能 .claude/skills/scan-to-jy 按这些步骤调用）：

    python -m reportgen.scan_jy prepare <扫描件.pdf> <输出文件夹>    切成放大的行图，供识别
    python -m reportgen.scan_jy check <识别结果.json>                 核对，列出可疑的格子
    python -m reportgen.scan_jy build <识别结果.json> -o <输出.JY> [--template <模板.JY>]
    python -m reportgen.scan_jy show <文件.JY>                        列出 .JY 中的工程名称、点号和各级读数
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from reportgen.common.rsjyc_jy import read_jy

from . import build as builder
from . import checks, transcript

TEMPLATES = Path(__file__).parent / "templates"
DEFAULT_TEMPLATE = TEMPLATES / "plate_kN_1.000m2.JY"  # 平板载荷，荷载 kN，压板 1.000㎡，9 级加载 + 5 级卸载


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m reportgen.scan_jy")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("source", type=Path)
    p.add_argument("out_dir", type=Path)
    c = sub.add_parser("check")
    c.add_argument("transcript", type=Path)
    b = sub.add_parser("build")
    b.add_argument("transcript", type=Path)
    b.add_argument("-o", "--output", type=Path, required=True)
    b.add_argument("--template", type=Path, default=DEFAULT_TEMPLATE)
    b.add_argument("--force", action="store_true", help="核对有问题也生成（人已确认这些问题不是认错）")
    s = sub.add_parser("show")
    s.add_argument("jy", type=Path)
    args = ap.parse_args(argv)

    if args.cmd == "prepare":
        from .prepare import prepare  # 需要 numpy、Pillow

        for path in prepare(args.source, args.out_dir):
            print(path)
        return 0
    if args.cmd == "show":
        j = read_jy(args.jy.read_bytes())
        print(f"工程名称：{j.project_name}\n试验点号：{j.point_no}\n测试时间：{j.test_time:%Y-%m-%d %H:%M}\n压板面积：{j.plate_area:g} ㎡（软件显示“{j.plate_area_text}”）")
        for r in j.records:
            print(f"第{r.stage:>2}级 {'加载' if r.loading else '卸载'} {r.load:>6}  {r.time:>4}min  {r.settlement:.2f}")
        return 0
    t = transcript.load(args.transcript)
    issues = checks.check(t)
    for i in issues:
        print(f"[核对] {i}")
    if args.cmd == "check":
        print(f"共 {len(issues)} 处需要核对" if issues else "核对通过")
        return 1 if issues else 0
    if issues and not args.force:
        print("核对有问题，没有生成。确认无误后加 --force", file=sys.stderr)
        return 1
    content = builder.build(t, read_jy(args.template.read_bytes()))
    args.output.write_bytes(content)
    print(f"已生成 {args.output}")
    print("级数  荷载  本级沉降  累计沉降（与 RS 软件导出的汇总表对照）")
    for k, load, step, total in builder.summary(t):
        print(f"{k:>3} {load:>6} {step:>9} {total:>9}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
