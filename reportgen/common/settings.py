"""本机设置：公司名称、各报告类型的全局默认参数。

保存在 `data/settings.json`（data/ 已在 .gitignore 中忽略，不入库）。公司名称、仪器型号与编号
属于公司信息，仓库公开，所以只能放在本机设置里，不能写进代码或测试（design.md §6、§9）。

文件格式：
    {
      "company": "××有限公司",                 记录表、报告抬头的公司名称
      "report_types": {
        "indoor_air": {"params": {...}}       各报告类型自己的设置，结构由该模块定义
      }
    }

文件不存在时使用空设置：各报告类型退回代码中的默认值，公司名称为空（输出时报错提示）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .storage import DEFAULT_DATA_DIR, write_json

SETTINGS_FILE = "settings.json"


@dataclass
class Settings:
    company: str = ""  # 公司名称
    report_types: dict[str, dict] = field(default_factory=dict)  # 键为报告类型，如 "indoor_air"

    def section(self, report_type: str) -> dict:
        """某一报告类型的设置（不存在时新建一个空的）。"""
        return self.report_types.setdefault(report_type, {})


def settings_path(root: Path | str = DEFAULT_DATA_DIR) -> Path:
    return Path(root) / SETTINGS_FILE


def load_settings(root: Path | str = DEFAULT_DATA_DIR) -> Settings:
    path = settings_path(root)
    if not path.exists():
        return Settings()
    doc = json.loads(path.read_text(encoding="utf-8"))
    return Settings(company=doc.get("company", ""), report_types=dict(doc.get("report_types", {})))


def save_settings(settings: Settings, root: Path | str = DEFAULT_DATA_DIR) -> Path:
    path = settings_path(root)
    write_json(path, {"company": settings.company, "report_types": settings.report_types})
    return path
