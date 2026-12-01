"""表单取值：字符串 → Decimal / 日期，不经过 float。"""

from datetime import date
from decimal import Decimal as D

import pytest

from reportgen.web.forms import FieldError, parse_date, parse_decimal, parse_int, split_names


@pytest.mark.parametrize(
    ("text", "expected"),
    [("0.0200", "0.0200"), ("60.0", "60.0"), (" 12 ", "12"), ("-0.003", "-0.003"), (".5", "0.5"),
     ("０．１２", "0.12"), ("８０", "80"), ("－1", "-1")],
)
def test_parse_decimal_keeps_digits(text, expected):
    value = parse_decimal(text)
    assert isinstance(value, D)
    assert str(value) == expected


@pytest.mark.parametrize("text", ["abc", "1e3", "1,000", "0.1.2", "NaN", "Infinity", "--1", "1 2"])
def test_parse_decimal_rejects(text):
    with pytest.raises(FieldError):
        parse_decimal(text)


def test_parse_decimal_empty_and_sign_checks():
    assert parse_decimal("") is None and parse_decimal(None) is None and parse_decimal("  ") is None
    with pytest.raises(FieldError, match="必须大于 0"):
        parse_decimal("0", positive=True)
    with pytest.raises(FieldError, match="不能为负数"):
        parse_decimal("-1", nonnegative=True)


def test_parse_int():
    assert parse_int("7") == 7 and parse_int("") is None
    for bad in ("0", "1.5", "x"):
        with pytest.raises(FieldError):
            parse_int(bad)


def test_parse_date_formats():
    for text in ("2026-11-20", "2026.11.20", "2026/11/20", "2026年11月20日"):
        assert parse_date(text) == date(2026, 11, 20)
    assert parse_date("") is None
    with pytest.raises(FieldError):
        parse_date("2026-02-30")
    with pytest.raises(FieldError):
        parse_date("11/20")


def test_split_names():
    assert split_names("检测员甲、检测员乙，检测员丙 检测员丁") == ["检测员甲", "检测员乙", "检测员丙", "检测员丁"]
    assert split_names("") == []
