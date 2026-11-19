from decimal import Decimal

import pytest

from qasimha import Outcome, evaluate, normalise_status
from qasimha.outcome_rule import is_paid


@pytest.mark.parametrize(
    "value, expected",
    [
        (5, "Confirmed"),
        ("5", "Confirmed"),
        ("confirmed", "Confirmed"),
        ("Confirmed", "Confirmed"),
        (12, "AwaitingCheckout"),
        (99, "99"),
        ("Brand-New", "Brand-New"),
        (None, None),
    ],
)
def test_normalise_status(value, expected):
    assert normalise_status(value) == expected


def test_paid_needs_status_reference_and_amount():
    assert evaluate("Confirmed", "S00042", Decimal("1200.00"), expected_reference="S00042", expected_total=1200) is Outcome.PAID
    assert evaluate(5, "S00042", 1200, expected_reference="S00042", expected_total="1200.00") is Outcome.PAID
    assert evaluate("Confirmed", "S00042", 1200, expected_reference="S00043", expected_total=1200) is Outcome.MISMATCH
    assert evaluate("Confirmed", "S00042", 1200, expected_reference="S00042", expected_total=1200.01) is Outcome.MISMATCH
    assert evaluate("Confirmed", "S00042", None, expected_reference="S00042", expected_total=1200) is Outcome.MISMATCH
    assert evaluate("Confirmed", "S00042", 1200, expected_reference="", expected_total=1200) is Outcome.MISMATCH


@pytest.mark.parametrize("status", ["FullyFulfilled", "PartiallyFulfilled", "PartiallyReversed", "FullyReversed", "Settled", 14])
def test_states_after_confirmation_stay_paid(status):
    assert is_paid(status, "S1", 10, expected_reference="S1", expected_total=10)


@pytest.mark.parametrize("status", ["Cancelled", "Expired", "Voided", 13, 4])
def test_closed_orders_are_cancelled(status):
    assert evaluate(status, "S1", 10, expected_reference="S1", expected_total=10) is Outcome.CANCELLED


def test_declined_and_open_orders():
    assert evaluate("Declined", "S1", 10, expected_reference="S1", expected_total=10) is Outcome.DECLINED
    for status in ("AwaitingCheckout", "New", "Approved", "Draft", "Updated", None, "SomethingNew"):
        assert evaluate(status, "S1", 10, expected_reference="S1", expected_total=10) is Outcome.PENDING
