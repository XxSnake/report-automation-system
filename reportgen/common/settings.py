"""本机设置：公司信息（名称、地址、电话、Logo）、各报告类型的全局默认参数。

保存在 `data/settings.json`（data/ 已在 .gitignore 中忽略，不入库）。公司名称、仪器型号与编号
属于公司信息，仓库公开，所以只能放在本机设置里，不能写进代码或测试（design.md §6、§9）。

文件格式：
    {
      "company": "××有限公司",                 记录表、报告抬头的公司名称
      "company_address": "××省××市××路1号",   报告声明页的完整地址
      "company_address_short": "××市××路1号", 报告封面、页脚的简短地址
      "company_postcode": "000000",
      "company_phone": "0000-0000000",
      "company_fax": "0000-0000000",
      "cover_logo": "logo_cover.png",          报告封面 Logo 图片；相对路径相对于 data/ 目录
      "header_logo": "logo_header.png",        报告页眉 Logo 图片；未配置时输出保留模板的灰色占位图
      "report_types": {
        "indoor_air": {"params": {...}}       各报告类型自己的设置，结构由该模块定义
      }
    }

文件不存在时使用空设置：各报告类型退回代码中的默认值，公司信息为空（输出报告时报错提示）。
Logo 图片同样是公司信息，放在 data/ 下（不入库）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .storage import DEFAULT_DATA_DIR, write_json

SETTINGS_FILE = "settings.json"


# 公司信息字段：(字段名, 中文名称)。都是字符串，未填写时为空字符串。
COMPANY_FIELDS: tuple[tuple[str, str], ...] = (
    ("company", "公司名称"),
    ("company_address", "公司地址"),
    ("company_address_short", "公司简短地址（封面、页脚）"),
    ("company_postcode", "邮编"),
    ("company_phone", "电话"),
    ("company_fax", "传真"),
)
LOGO_FIELDS: tuple[tuple[str, str], ...] = (("cover_logo", "封面 Logo"), ("header_logo", "页眉 Logo"))


@dataclass
class Settings:
    company: str = ""  # 公司名称
    company_address: str = ""  # 完整地址（报告声明页）
    company_address_short: str = ""  # 简短地址（报告封面、页脚）
    company_postcode: str = ""  # 邮编
    company_phone: str = ""  # 电话
    company_fax: str = ""  # 传真
    cover_logo: str = ""  # 报告封面 Logo 图片路径；相对路径相对于 data/ 目录
    header_logo: str = ""  # 报告页眉 Logo 图片路径
    report_types: dict[str, dict] = field(default_factory=dict)  # 键为报告类型，如 "indoor_air"

    def section(self, report_type: str) -> dict:
        """某一报告类型的设置（不存在时新建一个空的）。"""
        return self.report_types.setdefault(report_type, {})

    def missing_company_fields(self) -> list[str]:
        """未填写的公司信息（中文名称），用于输出报告前的提示。"""
        return [label for name, label in COMPANY_FIELDS if not getattr(self, name).strip()]

    def logo_path(self, name: str, root: Path | str = DEFAULT_DATA_DIR) -> Path | None:
        """Logo 图片的路径（name 为 "cover_logo" 或 "header_logo"），未配置时为 None。"""
        value = getattr(self, name).strip()
        if not value:
            return None
        path = Path(value)
        return path if path.is_absolute() else Path(root) / path


def settings_path(root: Path | str = DEFAULT_DATA_DIR) -> Path:
    return Path(root) / SETTINGS_FILE


def load_settings(root: Path | str = DEFAULT_DATA_DIR) -> Settings:
    path = settings_path(root)
    if not path.exists():
        return Settings()
    return settings_from_dict(json.loads(path.read_text(encoding="utf-8")))


def settings_from_dict(doc: dict) -> Settings:
    """settings.json 的内容 → Settings。字段缺少时为空；类型不对时抛出 ValueError（中文提示）。"""
    if not isinstance(doc, dict):
        raise ValueError("设置文件格式不对")
    strings = {}
    for name, label in COMPANY_FIELDS + LOGO_FIELDS:
        value = doc.get(name, "")
        if not isinstance(value, str):
            raise ValueError(f"设置文件中“{label}”应为文字")
        strings[name] = value
    report_types = doc.get("report_types", {})
    if not isinstance(report_types, dict):
        raise ValueError("设置文件中 report_types 格式不对")
    return Settings(**strings, report_types=dict(report_types))


def save_settings(settings: Settings, root: Path | str = DEFAULT_DATA_DIR) -> Path:
    path = settings_path(root)
    doc = {name: getattr(settings, name) for name, _ in COMPANY_FIELDS + LOGO_FIELDS}
    write_json(path, doc | {"report_types": settings.report_types})
    return path
