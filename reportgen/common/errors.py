"""各报告类型共用的异常。"""

from __future__ import annotations


class ValidationError(ValueError):
    """录入数据不完整或不一致，`errors` 为逐条的中文提示。"""

    def __init__(self, errors: list[str]):
        super().__init__("；".join(errors))
        self.errors = errors
