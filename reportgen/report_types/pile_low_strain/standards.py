"""基桩低应变法桩身完整性检测：规范常量。

依据《建筑基桩检测技术规范》JGJ 106-2014：
- 第 3.5.1 条、表 3.5.1：桩身完整性分为Ⅰ～Ⅳ类（分类原则见 CATEGORY_PRINCIPLES）；
- 第 8 章：低应变法（报告“五、检测方法”的流程、公式和判定表，模板中已有原文）。
"""

from __future__ import annotations

import unicodedata
from enum import Enum

STANDARD = "JGJ 106-2014"  # 统一写法（pile-low-strain.md §5）
STANDARD_TITLE = "《建筑基桩检测技术规范》"


class Category(Enum):
    """桩身完整性类别（JGJ 106-2014 表 3.5.1）。值为报告中的写法（罗马数字）。"""

    I = "Ⅰ"
    II = "Ⅱ"
    III = "Ⅲ"
    IV = "Ⅳ"

    @property
    def label(self) -> str:
        """“Ⅰ类桩”。"""
        return f"{self.value}类桩"

    @property
    def integrity(self) -> str:
        """仪器软件汇总表“桩身完整性”一栏与类别对应的写法（pile-low-strain.md §1.1）。"""
        return INTEGRITY_TEXT[self]

    @property
    def severe(self) -> bool:
        """Ⅲ、Ⅳ类桩：需要用户填写补充结论（pile-low-strain.md §2）。"""
        return self in (Category.III, Category.IV)


CATEGORY_ORDER: tuple[Category, ...] = (Category.I, Category.II, Category.III, Category.IV)

INTEGRITY_TEXT: dict[Category, str] = {
    Category.I: "桩身完整",
    Category.II: "桩身有轻微缺陷",
    Category.III: "桩身有明显缺陷",
    Category.IV: "桩身存在严重缺陷",
}

# JGJ 106-2014 表 3.5.1 的分类原则（报告“五、检测方法 4、桩身完整性分类”表中已有原文，这里供核对）
CATEGORY_PRINCIPLES: dict[Category, str] = {
    Category.I: "桩身完整",
    Category.II: "桩身有轻微缺陷，不会影响桩身结构承载力的正常发挥",
    Category.III: "桩身有明显缺陷，对桩身结构承载力有影响",
    Category.IV: "桩身存在严重缺陷",
}

_CATEGORY_WORDS = {"I": Category.I, "II": Category.II, "III": Category.III, "IV": Category.IV,
                   "1": Category.I, "2": Category.II, "3": Category.III, "4": Category.IV}


def parse_category(text: str) -> Category:
    """类别写法统一为Ⅰ～Ⅳ：兼容罗马数字“Ⅰ”、字母“I、II、III、IV”、数字“1～4”，可带“类”“类桩”。
    其他写法抛出 ValueError（中文提示）。"""
    # NFKC 会把罗马数字“Ⅱ”(U+2161) 变成字母“II”，统一后再查表
    s = unicodedata.normalize("NFKC", text or "").strip().upper().replace(" ", "")
    for suffix in ("类桩", "类"):
        s = s.removesuffix(suffix)
    try:
        return _CATEGORY_WORDS[s]
    except KeyError:
        raise ValueError(f"类别“{text.strip()}”无法识别，应为Ⅰ、Ⅱ、Ⅲ、Ⅳ（或 I～IV、1～4）") from None


# 百分比（各类桩占比、抽检比例）保留 2 位小数，按 GB/T 8170 修约（用户 2026-12-01 确定）
PERCENT_DECIMALS = 2
# 检测时混凝土强度达到设计强度的百分比，默认 100%（pile-low-strain.md §2）
DEFAULT_STRENGTH_PERCENT = "100"
