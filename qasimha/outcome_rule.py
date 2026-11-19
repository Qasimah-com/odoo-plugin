"""The one rule that decides what a Qasimha order means for a store transaction."""

from enum import Enum

from . import money

STATUS_NAMES = {
    0: "Draft",
    1: "New",
    2: "Approved",
    3: "Declined",
    4: "Expired",
    5: "Confirmed",
    6: "FullyFulfilled",
    7: "PartiallyFulfilled",
    8: "FullyReversed",
    9: "PartiallyReversed",
    10: "Voided",
    11: "Updated",
    12: "AwaitingCheckout",
    13: "Cancelled",
    14: "Settled",
    15: "WrittenOff",
}
_BY_LOWER = {name.lower(): name for name in STATUS_NAMES.values()}

PAID_STATUSES = frozenset({
    "Confirmed",
    "FullyFulfilled",
    "PartiallyFulfilled",
    "FullyReversed",
    "PartiallyReversed",
    "Settled",
})
CANCELLED_STATUSES = frozenset({"Cancelled", "Expired", "Voided"})
DECLINED_STATUSES = frozenset({"Declined"})
OPEN_STATUSES = frozenset({"AwaitingCheckout", "New", "Approved", "Draft", "Updated"})


class Outcome(Enum):
    PAID = "paid"
    CANCELLED = "cancelled"
    DECLINED = "declined"
    PENDING = "pending"
    MISMATCH = "mismatch"


def normalise_status(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return STATUS_NAMES.get(value, str(value))
    text = str(value).strip()
    if text.isdigit():
        return STATUS_NAMES.get(int(text), text)
    return _BY_LOWER.get(text.lower(), text)


def is_paid(status, order_reference_id, total_amount, *, expected_reference, expected_total):
    return evaluate(status, order_reference_id, total_amount, expected_reference=expected_reference, expected_total=expected_total) is Outcome.PAID


def evaluate(status, order_reference_id, total_amount, *, expected_reference, expected_total):
    """Classify an order read back from the API against what the store sent.

    Paid needs all three: a status at or after Confirmed, the reference the store sent, and the
    store total to the halala. A confirmed order that fails the other two is a mismatch, never paid.
    """
    name = normalise_status(status)
    if name in PAID_STATUSES:
        if not expected_reference or order_reference_id != expected_reference:
            return Outcome.MISMATCH
        if total_amount is None or not money.same_amount(total_amount, expected_total):
            return Outcome.MISMATCH
        return Outcome.PAID
    if name in CANCELLED_STATUSES:
        return Outcome.CANCELLED
    if name in DECLINED_STATUSES:
        return Outcome.DECLINED
    return Outcome.PENDING
