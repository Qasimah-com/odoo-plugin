import hashlib
import hmac
from decimal import Decimal

import pytest

from qasimha import ConfigurationError, ValidationError, WebhookSignatureError, construct_event, verify_signature
from qasimha.webhook_verifier import read_header


def hex_hmac(secret, *parts):
    digest = hmac.new(secret.encode(), digestmod=hashlib.sha256)
    for part in parts:
        digest.update(part.encode() if isinstance(part, str) else part)
    return digest.hexdigest()


def test_fixture_vectors_match_the_recorded_digests(fixture):
    vectors = fixture("webhook-signature.json")
    secret = vectors["secret"]
    assert "sha256=" + hex_hmac(secret, vectors["v0"]["body"]) == vectors["v0"]["signatureHeader"]
    assert vectors["v1"]["signatureHeader"].endswith(hex_hmac(secret, "%d." % vectors["timestamp"], vectors["v1"]["body"]))


def test_v0_format_verifies_with_and_without_timestamp(fixture):
    vectors = fixture("webhook-signature.json")
    body = vectors["v0"]["body"].encode("utf-8")
    verify_signature(body, vectors["v0"]["signatureHeader"], vectors["secret"])
    verify_signature(
        body, vectors["v0"]["signatureHeader"], vectors["secret"],
        timestamp_header=vectors["v0"]["timestampHeader"], now=vectors["nowWithinTolerance"],
    )
    with pytest.raises(WebhookSignatureError) as caught:
        verify_signature(
            body, vectors["v0"]["signatureHeader"], vectors["secret"],
            timestamp_header=vectors["v0"]["timestampHeader"], now=vectors["nowOutsideTolerance"],
        )
    assert caught.value.reason == "timestamp_outside_tolerance"


def test_v1_format_and_rotated_secret(fixture):
    vectors = fixture("webhook-signature.json")
    body = vectors["v1"]["body"].encode("utf-8")
    verify_signature(body, vectors["v1"]["signatureHeader"], vectors["secret"], now=vectors["nowWithinTolerance"])
    verify_signature(body, vectors["v1"]["rotated"], vectors["secret"], now=vectors["nowWithinTolerance"])
    with pytest.raises(WebhookSignatureError) as caught:
        verify_signature(body, vectors["v1"]["signatureHeader"], vectors["secret"], now=vectors["nowOutsideTolerance"])
    assert caught.value.reason == "timestamp_outside_tolerance"
    verify_signature(body, vectors["v1"]["signatureHeader"], vectors["secret"], now=vectors["timestamp"] - vectors["tolerance"])
    with pytest.raises(WebhookSignatureError):
        verify_signature(body, vectors["v1"]["signatureHeader"], vectors["secret"], now=vectors["timestamp"] - vectors["tolerance"] - 1)


def test_mismatches(fixture):
    vectors = fixture("webhook-signature.json")
    body = vectors["v1"]["body"].encode("utf-8")
    with pytest.raises(WebhookSignatureError) as caught:
        verify_signature(body + b" ", vectors["v1"]["signatureHeader"], vectors["secret"], now=vectors["timestamp"])
    assert caught.value.reason == "signature_mismatch"
    with pytest.raises(WebhookSignatureError) as caught:
        verify_signature(body, vectors["v1"]["signatureHeader"], "whsec_other", now=vectors["timestamp"])
    assert caught.value.reason == "signature_mismatch"
    with pytest.raises(WebhookSignatureError) as caught:
        verify_signature(vectors["v0"]["body"].encode(), "sha256=" + "0" * 64, vectors["secret"])
    assert caught.value.reason == "signature_mismatch"


@pytest.mark.parametrize(
    "header, reason",
    [
        (None, "missing_header"),
        ("", "missing_header"),
        ("   ", "missing_header"),
        ("md5=abc", "malformed_header"),
        ("sha256=abc", "malformed_header"),
        ("sha256=" + "g" * 64, "malformed_header"),
        ("t=1758790800", "malformed_header"),
        ("v1=" + "a" * 64, "malformed_header"),
        ("t=1758790800,v1=zz", "malformed_header"),
        ("t=abc,v1=" + "a" * 64, "malformed_header"),
        ("t=1,t=2,v1=" + "a" * 64, "malformed_header"),
        ("t=1758790800,garbage", "malformed_header"),
    ],
)
def test_malformed_headers(header, reason):
    with pytest.raises(WebhookSignatureError) as caught:
        verify_signature(b"{}", header, "whsec_test", now=1758790800)
    assert caught.value.reason == reason


def test_secret_and_body_requirements():
    with pytest.raises(ConfigurationError):
        verify_signature(b"{}", "sha256=" + "0" * 64, "")
    with pytest.raises(ValidationError):
        verify_signature({"not": "bytes"}, "sha256=" + "0" * 64, "whsec_test")


def test_construct_event_from_both_bodies(fixture):
    vectors = fixture("webhook-signature.json")
    v0 = construct_event(vectors["v0"]["body"].encode(), vectors["v0"]["headers"], vectors["secret"], now=vectors["nowWithinTolerance"])
    assert v0.id == "evt_0123456789abcdef0123456789abcdef"
    assert v0.type == "order.completed"
    assert v0.order_id is None
    assert v0.order_reference_id == "ORDER-1"
    assert v0.status == "Confirmed"
    assert v0.amount == Decimal("1200.00") and v0.currency == "SAR"
    assert v0.occurred_at == "2026-09-25T09:00:00Z"

    lower = {key.lower(): value for key, value in vectors["v1"]["headers"].items()}
    v1 = construct_event(vectors["v1"]["body"], lower, vectors["secret"], now=vectors["nowWithinTolerance"])
    assert v1.id == "evt_1" and v1.type == "order.confirmed"
    assert v1.order_id == "9a2e6c4b-1111-4c2d-8a1f-000000000001"
    assert v1.order_reference_id == "ORDER-1" and v1.status == "Confirmed"
    assert v1.raw["data"]["order"]["totalAmount"] == Decimal("1200.00")


def test_construct_event_falls_back_to_headers_and_rejects_non_json():
    secret = "whsec_test"
    body = b'{"data":{"order":{"id":"o-1","orderReferenceId":"R-1","status":"Confirmed","totalAmount":10,"currencyCode":"SAR"}}}'
    headers = {"X-Qasimha-Signature": "sha256=" + hex_hmac(secret, body), "X-Qasimha-Event-Id": "evt_h", "X-Qasimha-Event": "order.confirmed"}
    event = construct_event(body, headers, secret)
    assert event.id == "evt_h" and event.type == "order.confirmed"
    assert event.order_id == "o-1" and event.order_reference_id == "R-1" and event.amount == Decimal(10)

    bad = b"not json"
    with pytest.raises(ValidationError):
        construct_event(bad, {"X-Qasimha-Signature": "sha256=" + hex_hmac(secret, bad)}, secret)
    array = b"[1]"
    with pytest.raises(ValidationError):
        construct_event(array, {"X-Qasimha-Signature": "sha256=" + hex_hmac(secret, array)}, secret)


def test_read_header_is_case_insensitive_and_flattens_lists():
    assert read_header({"x-qasimha-signature": ["a", "b"]}, "X-Qasimha-Signature") == "a,b"
    assert read_header({"X-QASIMHA-SIGNATURE": "  v  "}, "X-Qasimha-Signature") == "v"
    assert read_header({}, "X-Qasimha-Signature") is None
    assert read_header(None, "X-Qasimha-Signature") is None
