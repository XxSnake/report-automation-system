"""报告编号：固定前缀放本机设置（含公司代号，仓库公开不能写进代码），录入时只填年份和序号。

每种报告类型的前缀分开保存在本机设置 `report_types.<类型>.report_no_prefix`（design.md §9）。
项目里保存完整编号，以后改了前缀，旧项目的编号不变。
"""

from __future__ import annotations

from .settings import Settings


def report_no_prefix(settings: Settings, report_type: str) -> str:
    """某报告类型的报告编号前缀（如“XX-KQHJ-”），未设置时为空字符串。"""
    return str(settings.report_types.get(report_type, {}).get("report_no_prefix", "")).strip()


def set_report_no_prefix(settings: Settings, report_type: str, prefix: str) -> None:
    settings.section(report_type)["report_no_prefix"] = prefix.strip()


def join_report_no(prefix: str, suffix: str) -> str:
    """录入的“年份-编号”（如 2026-022）加上固定前缀得到完整报告编号。
    已经带前缀的（录入了完整编号）不重复加；没填写时为空。"""
    suffix = suffix.strip()
    if not suffix or not prefix or suffix.startswith(prefix):
        return suffix
    return prefix + suffix


def split_report_no(prefix: str, report_no: str) -> str:
    """完整报告编号 → 录入框里显示的部分（去掉固定前缀）；不以前缀开头的原样显示。"""
    if prefix and report_no.startswith(prefix):
        return report_no[len(prefix):]
    return report_no
