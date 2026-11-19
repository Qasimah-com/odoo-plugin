from decimal import Decimal

import pytest

from qasimha import money


@pytest.mark.parametrize(
    "value, expected",
    [
        (Decimal("1302.10"), 130210),
        ("1302.1", 130210),
        (1302.1, 130210),
        (250, 25000),
        (Decimal("0.005"), 1),
        (Decimal("0.004"), 0),
        (Decimal("33.335"), 3334),
    ],
)
def test_halalas_rounds_half_up(value, expected):
    assert money.halalas(value) == expected


@pytest.mark.parametrize("value", [True, None, "abc", float("nan"), float("inf"), object()])
def test_halalas_rejects_non_amounts(value):
    with pytest.raises((TypeError, ValueError)):
        money.halalas(value)


def test_two_decimal_check():
    assert money.is_two_decimals("12.30")
    assert money.is_two_decimals(12)
    assert money.is_two_decimals(Decimal("0.01"))
    assert not money.is_two_decimals("12.345")
    assert not money.is_two_decimals(None)
    assert not money.is_two_decimals("x")


def test_amount_and_format_round_trip():
    assert money.amount(130210) == 1302.1
    assert money.format_halalas(130210) == "1302.10"
    assert money.format_halalas(5) == "0.05"
    assert money.halalas(money.amount(123456)) == 123456


def test_same_amount_compares_to_the_halala():
    assert money.same_amount(Decimal("1200.00"), 1200)
    assert money.same_amount("1200.004", 1200.0)
    assert not money.same_amount("1200.01", 1200)
    assert not money.same_amount("x", 1200)
