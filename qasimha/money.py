"""Amounts as whole halalas; the API takes JSON numbers with at most two decimals."""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

HALALA = Decimal("0.01")
ONE = Decimal("1")


def to_decimal(value):
    if isinstance(value, bool):
        raise TypeError("a boolean is not an amount")
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, int):
        result = Decimal(value)
    elif isinstance(value, float):
        result = Decimal(repr(value))
    elif isinstance(value, str):
        try:
            result = Decimal(value.strip())
        except InvalidOperation as error:
            raise ValueError("'%s' is not an amount" % value) from error
    else:
        raise TypeError("%s is not an amount" % type(value).__name__)
    if not result.is_finite():
        raise ValueError("an amount must be finite")
    return result


def halalas(value):
    """Whole halalas after rounding half-up to two decimals."""
    return int((to_decimal(value) * 100).quantize(ONE, rounding=ROUND_HALF_UP))


def is_two_decimals(value):
    try:
        decimal = to_decimal(value)
    except (TypeError, ValueError):
        return False
    return decimal == decimal.quantize(HALALA)


def amount(halala_count):
    """The JSON number for a halala count."""
    return float(Decimal(int(halala_count)) / 100)


def format_halalas(halala_count):
    return str((Decimal(int(halala_count)) / 100).quantize(HALALA))


def same_amount(left, right):
    """Two amounts are equal when they agree to the halala."""
    try:
        return halalas(left) == halalas(right)
    except (TypeError, ValueError):
        return False
