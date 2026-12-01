"""项目存储（阶段一）：每个项目一个 JSON 文件，默认存放在 data/ 目录。

文件格式：
    {
      "report_type": "indoor_air",   报告类型，读取时核对
      "schema_version": 4,           录入数据结构版本（每种报告类型各自编号），结构变化时递增并在读取时迁移
      "data": {...}                  报告类型模块 models.to_dict 的结果，文件名为 data["id"]
    }

数值在 data 中以字符串保存（见各报告类型的 models.py），保证 Decimal 读回不丢精度。
data/ 已在 .gitignore 中忽略，不要提交真实项目数据。
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Generic, TypeVar

DEFAULT_DATA_DIR = Path("data")
# 程序文件夹（仓库根目录）。录入界面固定使用这里的 data/ 和 output/，与从哪个文件夹、哪个快捷方式启动无关，
# 避免“换个地方启动，设置和项目都不见了”。
PROJECT_ROOT = Path(__file__).resolve().parents[2]
# 室内空气的数据版本（各报告类型的版本号各自独立，见 ProjectStore 的 schema_version 参数）：
# 2：室内空气测点读数改为按房间保存、参建单位改为 4 个固定角色（design.md §9）。
#    版本 1 时尚无真实项目数据，不提供迁移，读到旧文件直接提示版本不受支持。
# 3：室内空气色谱项目改为录入组分量（μg），去掉“名义体积”；提供 2 → 3 的迁移。
# 4：室内空气房间由录入具体面积改为选择面积档；提供 3 → 4 的迁移。
SCHEMA_VERSION = 4

_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

T = TypeVar("T")


def write_json(path: Path, doc: dict) -> None:
    """写 JSON 文件（UTF-8、中文不转义）。先写临时文件再替换，避免写到一半中断导致文件损坏。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


class ProjectStore(Generic[T]):
    """某一报告类型的项目存储。

    to_dict / from_dict 由报告类型模块提供，存储层不关心项目内部结构，只要求 data 中有 "id"。
    """

    def __init__(
        self,
        report_type: str,
        to_dict: Callable[[T], dict],
        from_dict: Callable[[dict], T],
        root: Path | str = DEFAULT_DATA_DIR,
        migrations: dict[int, Callable[[dict], dict]] | None = None,
        schema_version: int = SCHEMA_VERSION,
    ):
        self.report_type = report_type
        self._to_dict = to_dict
        self._from_dict = from_dict
        self.root = Path(root)
        # 旧版本数据的迁移：键为旧版本号 v，函数把版本 v 的 data 转成版本 v+1
        self._migrations = migrations or {}
        # 本报告类型当前的数据版本。各类型结构变化互不影响，各自递增（默认值是室内空气的版本）
        self.schema_version = schema_version

    def path_for(self, project_id: str) -> Path:
        # id 会成为文件名，限制字符以免写到 data/ 之外
        if not _ID_PATTERN.match(project_id):
            raise ValueError(f"项目编号只能包含字母、数字、下划线和连字符：{project_id!r}")
        return self.root / f"{project_id}.json"

    def save(self, project: T) -> Path:
        data = self._to_dict(project)
        path = self.path_for(data["id"])
        doc = {"report_type": self.report_type, "schema_version": self.schema_version, "data": data}
        write_json(path, doc)
        return path

    def load(self, project_id: str) -> T:
        path = self.path_for(project_id)
        if not path.exists():
            raise FileNotFoundError(f"找不到项目：{project_id}")
        doc = json.loads(path.read_text(encoding="utf-8"))
        if doc.get("report_type") != self.report_type:
            raise ValueError(f"项目 {project_id} 的报告类型是 {doc.get('report_type')!r}，不是 {self.report_type!r}")
        version, data = doc.get("schema_version"), doc["data"]
        while version != self.schema_version and version in self._migrations:
            data = self._migrations[version](data)
            version += 1
        if version != self.schema_version:
            raise ValueError(f"项目 {project_id} 的数据版本 {doc.get('schema_version')!r} 不受支持")
        return self._from_dict(data)

    def list_ids(self) -> list[str]:
        """本报告类型的全部项目编号。"""
        if not self.root.exists():
            return []
        ids = []
        for path in sorted(self.root.glob("*.json")):
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if doc.get("report_type") == self.report_type:
                ids.append(path.stem)
        return ids

    def delete(self, project_id: str) -> None:
        self.path_for(project_id).unlink()


def read_report_type(path: Path) -> str | None:
    """项目文件的报告类型（首页列出全部项目时用）；文件损坏、不是项目文件时为 None。"""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    value = doc.get("report_type") if isinstance(doc, dict) else None
    return value if isinstance(value, str) else None
