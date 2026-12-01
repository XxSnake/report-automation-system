"""表单取值：浏览器提交的都是字符串，在这里转成 Decimal、日期等，不经过 float。

格式不对时抛出 FieldError（中文提示），由页面显示在对应输入框旁边。空字符串表示"未录入"，返回 None。
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from decimal import Decimal, InvalidOperation

# 允许的数字写法：可带负号，整数或小数（".5" 也可以）；不接受科学计数法、千分位逗号
_NUMBER = re.compile(r"^-?(\d+(\.\d*)?|\.\d+)$")


class FieldError(ValueError):
    """某个输入框的值格式不对。"""


def normalize(text: str | None) -> str:
    """去掉首尾空白，全角数字、小数点、负号转成半角（中文输入法下常见）。"""
    if text is None:
        return ""
    text = unicodedata.normalize("NFKC", text).strip()
    return text.replace("。", ".").replace("−", "-").replace("－", "-")


def parse_decimal(text: str | None, *, positive: bool = False, nonnegative: bool = False) -> Decimal | None:
    """字符串 → Decimal（保留录入时的小数位，如 "60.0"）；空字符串为 None。"""
    s = normalize(text)
    if not s:
        return None
    if not _NUMBER.match(s):
        raise FieldError(f"“{s}”不是数字")
    try:
        value = Decimal(s)
    except InvalidOperation:
        raise FieldError(f"“{s}”不是数字") from None
    if positive and value <= 0:
        raise FieldError("必须大于 0")
    if nonnegative and value < 0:
        raise FieldError("不能为负数")
    return value


def parse_int(text: str | None, *, minimum: int = 1) -> int | None:
    s = normalize(text)
    if not s:
        return None
    if not s.isdigit():
        raise FieldError(f"“{s}”不是整数")
    value = int(s)
    if value < minimum:
        raise FieldError(f"至少为 {minimum}")
    return value


def parse_date(text: str | None) -> date | None:
    """日期：YYYY-MM-DD（浏览器日期控件的格式），也接受 2026.11.20、2026/11/20。"""
    s = normalize(text)
    if not s:
        return None
    m = re.match(r"^(\d{4})[-./年](\d{1,2})[-./月](\d{1,2})日?$", s)
    if not m:
        raise FieldError(f"“{s}”不是日期，请按 2026-11-20 的格式填写")
    try:
        return date(*map(int, m.groups()))
    except ValueError:
        raise FieldError(f"“{s}”不是有效的日期") from None


def split_names(text: str | None) -> list[str]:
    """检测人员等名单：用顿号、逗号、空格分隔。"""
    return [name for name in re.split(r"[、,，;；\s]+", normalize(text)) if name]


def fmt(value: object) -> str:
    """模型中的值 → 输入框里显示的字符串（None 为空）。Decimal 保留原有写法。"""
    if value is None:
        return ""
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


class FormReader:
    """从提交的表单逐项取值，收集格式错误：errors 的键为输入框 name。"""

    def __init__(self, form):
        self.form = form
        self.errors: dict[str, str] = {}

    def text(self, name: str) -> str:
        return (self.form.get(name) or "").strip()

    def _parse(self, name: str, parser, **kwargs):
        try:
            return parser(self.form.get(name), **kwargs)
        except FieldError as e:
            self.errors[name] = str(e)
            return None

    def decimal(self, name: str, *, required: bool = False, **kwargs) -> Decimal | None:
        value = self._parse(name, parse_decimal, **kwargs)
        if value is None and required and name not in self.errors:
            self.errors[name] = "必须填写"
        return value

    def integer(self, name: str, **kwargs) -> int | None:
        return self._parse(name, parse_int, **kwargs)

    def date(self, name: str) -> date | None:
        return self._parse(name, parse_date)

    def raw(self) -> dict[str, str]:
        """原样的表单值，格式有错时用来把用户填的内容放回页面。"""
        return {k: v for k, v in self.form.items() if isinstance(v, str)}
