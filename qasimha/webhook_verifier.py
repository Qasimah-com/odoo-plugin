"""Webhook signature verification for both header formats (docs/sdk-design.md section 7)."""

import hashlib
import hmac
import json
import re
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Mapping, Optional

from .errors import ConfigurationError, ValidationError, WebhookSignatureError

DEFAULT_TOLERANCE = 300
SIGNATURE_HEADER = "X-Qasimha-Signature"
TIMESTAMP_HEADER = "X-Qasimha-Timestamp"
EVENT_ID_HEADER = "X-Qasimha-Event-Id"
EVENT_HEADER = "X-Qasimha-Event"

_HEX_64 = re.compile(r"^[0-9a-fA-F]{64}$")
_UNIX_SECONDS = re.compile(r"^\d{1,12}$")
_V1_FORMAT = re.compile(r"(^|,)\s*t=")


@dataclass(frozen=True)
class WebhookEvent:
    id: Optional[str]
    type: Optional[str]
    order_id: Optional[str]
    order_reference_id: Optional[str]
    status: Optional[str]
    amount: Optional[Decimal]
    currency: Optional[str]
    occurred_at: Optional[str]
    raw: Mapping[str, Any]


def read_header(headers, name):
    if headers is None:
        return None
    getter = getattr(headers, "get", None)
    value = None
    if callable(getter):
        value = getter(name)
        if value is None:
            value = getter(name.lower())
    if value is None:
        wanted = name.lower()
        for key, candidate in dict(headers).items():
            if str(key).lower() == wanted:
                value = candidate
                break
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        value = ",".join(str(part) for part in value)
    text = str(value).strip()
    return text or None


def _body_bytes(body):
    if isinstance(body, str):
        return body.encode("utf-8")
    if isinstance(body, (bytes, bytearray, memoryview)):
        return bytes(body)
    raise ValidationError("The webhook body must be the raw bytes as received")


def _hmac_hex(secret, *parts):
    digest = hmac.new(secret.encode("utf-8"), digestmod=hashlib.sha256)
    for part in parts:
        digest.update(part)
    return digest.hexdigest()


def _hex_equals(expected_hex, candidate_hex):
    try:
        expected = bytes.fromhex(expected_hex)
        candidate = bytes.fromhex(candidate_hex)
    except ValueError:
        return False
    if not expected or len(expected) != len(candidate):
        return False
    return hmac.compare_digest(expected, candidate)


def _now_seconds(now):
    if now is None:
        return int(time.time())
    return int(now)


def _parse_timestamp(value, label):
    if not _UNIX_SECONDS.match(value):
        raise WebhookSignatureError("%s is not a unix timestamp in seconds" % label, "malformed_header")
    return int(value)


def _check_tolerance(now, timestamp, tolerance):
    if abs(now - timestamp) > tolerance:
        raise WebhookSignatureError(
            "Delivery timestamp %d is outside the %d s tolerance (now %d)" % (timestamp, tolerance, now),
            "timestamp_outside_tolerance",
        )


def _verify_v0(header, body, secret, timestamp_header, now, tolerance):
    given = header[len("sha256="):].strip()
    if not _HEX_64.match(given):
        raise WebhookSignatureError("The sha256= signature is not a 64-character hex digest", "malformed_header")
    if timestamp_header:
        _check_tolerance(now, _parse_timestamp(timestamp_header.strip(), TIMESTAMP_HEADER), tolerance)
    if not _hex_equals(_hmac_hex(secret, body), given):
        raise WebhookSignatureError("The signature does not match the body", "signature_mismatch")


def _verify_v1(header, body, secret, now, tolerance):
    timestamp = None
    signatures = []
    for part in header.split(","):
        element = part.strip()
        if not element:
            continue
        separator = element.find("=")
        if separator <= 0:
            raise WebhookSignatureError('Unreadable signature element "%s"' % element, "malformed_header")
        key = element[:separator].strip()
        value = element[separator + 1:].strip()
        if key == "t":
            if timestamp is not None:
                raise WebhookSignatureError("More than one t= element", "malformed_header")
            timestamp = value
        elif key == "v1":
            if not _HEX_64.match(value):
                raise WebhookSignatureError("A v1= signature is not a 64-character hex digest", "malformed_header")
            signatures.append(value)
    if timestamp is None:
        raise WebhookSignatureError("The signature header has no t= element", "malformed_header")
    if not signatures:
        raise WebhookSignatureError("The signature header has no v1= element", "malformed_header")
    _check_tolerance(now, _parse_timestamp(timestamp, "t="), tolerance)
    expected = _hmac_hex(secret, ("%s." % timestamp).encode("utf-8"), body)
    matched = False
    for candidate in signatures:
        if _hex_equals(expected, candidate):
            matched = True
    if not matched:
        raise WebhookSignatureError("No v1= signature matches the body", "signature_mismatch")


def verify_signature(raw_body, signature_header, secret, *, timestamp_header=None, tolerance=DEFAULT_TOLERANCE, now=None):
    if not isinstance(secret, str) or not secret:
        raise ConfigurationError("A webhook secret is required to verify a signature")
    header = signature_header.strip() if isinstance(signature_header, str) else None
    if not header:
        raise WebhookSignatureError("The delivery carries no %s header" % SIGNATURE_HEADER, "missing_header")
    body = _body_bytes(raw_body)
    now_seconds = _now_seconds(now)
    if header.startswith("sha256="):
        _verify_v0(header, body, secret, timestamp_header, now_seconds, tolerance)
        return
    if _V1_FORMAT.search(header):
        _verify_v1(header, body, secret, now_seconds, tolerance)
        return
    raise WebhookSignatureError("The signature header is neither sha256=... nor t=...,v1=...", "malformed_header")


def _string(mapping, key):
    value = mapping.get(key) if isinstance(mapping, Mapping) else None
    return value if isinstance(value, str) and value else None


def _decimal(mapping, key):
    value = mapping.get(key) if isinstance(mapping, Mapping) else None
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (int, float)):
        return Decimal(repr(value)) if isinstance(value, float) else Decimal(value)
    return None


def construct_event(raw_body, headers, secret, *, tolerance=DEFAULT_TOLERANCE, now=None):
    verify_signature(
        raw_body,
        read_header(headers, SIGNATURE_HEADER),
        secret,
        timestamp_header=read_header(headers, TIMESTAMP_HEADER),
        tolerance=tolerance,
        now=now,
    )
    try:
        parsed = json.loads(_body_bytes(raw_body).decode("utf-8"), parse_float=Decimal)
    except (UnicodeDecodeError, ValueError) as error:
        raise ValidationError("The webhook body is not valid JSON") from error
    if not isinstance(parsed, Mapping):
        raise ValidationError("The webhook body is not a JSON object")
    data = parsed.get("data")
    order = data.get("order") if isinstance(data, Mapping) else None
    order = order if isinstance(order, Mapping) else {}
    return WebhookEvent(
        id=_string(parsed, "eventId") or _string(parsed, "id") or read_header(headers, EVENT_ID_HEADER),
        type=_string(parsed, "eventType") or _string(parsed, "type") or read_header(headers, EVENT_HEADER),
        order_id=_string(parsed, "orderId") or _string(order, "id"),
        order_reference_id=_string(parsed, "orderReferenceId") or _string(order, "orderReferenceId"),
        status=_string(parsed, "status") or _string(order, "status"),
        amount=_decimal(parsed, "amount") if "amount" in parsed else _decimal(order, "totalAmount"),
        currency=_string(parsed, "currency") or _string(order, "currencyCode"),
        occurred_at=_string(parsed, "occurredAt") or _string(parsed, "createdAt"),
        raw=parsed,
    )
