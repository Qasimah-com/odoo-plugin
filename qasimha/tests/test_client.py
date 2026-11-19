import json
import re
import uuid
from decimal import Decimal

import pytest
import requests
import responses

from qasimha import (
    ENVIRONMENTS,
    AuthenticationError,
    Client,
    ConfigurationError,
    DuplicateOrderReferenceError,
    NotFoundError,
    OrderDeclinedError,
    PermissionDeniedError,
    QasimhaConnectionError,
    RateLimitError,
    ServerError,
    ValidationError,
    environment_for_key,
    mask_key,
)
from qasimha.client import backoff_ms, parse_retry_after

SANDBOX = ENVIRONMENTS["sandbox"]
UUID4 = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")


def make_client(**overrides):
    options = {"sleep": lambda seconds: None, "random": lambda: 0.0}
    options.update(overrides)
    return Client("sk_test_abc123", **options)


def envelope(code="SUCCESS", data=None, success=True, message="ok", errors=None):
    return {"success": success, "uuid": "req-1", "code": code, "message": message, "data": data, "errors": errors}


def test_environment_and_masking():
    assert environment_for_key("sk_test_abc") == "sandbox"
    assert environment_for_key("sk_live_abc") == "production"
    assert Client("sk_live_abc").base_url == "https://api.qasimha.com"
    assert Client("sk_test_abc").base_url == "https://api-uat.qasimha.com"
    assert mask_key("sk_live_FAKEWXYZ") == "sk_live_…WXYZ"
    assert mask_key("") == ""
    assert "sk_test_abc123" not in repr(make_client())


@pytest.mark.parametrize(
    "kwargs",
    [
        {"api_key": "pk_test_abc"},
        {"api_key": ""},
        {"api_key": "sk_live_abc", "environment": "sandbox"},
        {"api_key": "sk_test_abc", "environment": "production"},
        {"api_key": "sk_test_abc", "environment": "staging"},
        {"api_key": "sk_test_abc", "base_url": "http://shop.example"},
        {"api_key": "sk_test_abc", "timeout": 0},
        {"api_key": "sk_test_abc", "max_retries": 6},
    ],
)
def test_configuration_errors(kwargs):
    with pytest.raises(ConfigurationError):
        Client(**kwargs)


def test_local_http_override_is_allowed():
    client = Client("sk_test_abc", base_url="http://localhost:5000/")
    assert client.base_url == "http://localhost:5000"


@responses.activate
def test_post_headers_and_session_mapping():
    responses.post(
        SANDBOX + "/api/v1/pay/session/create",
        status=201,
        json=envelope("SESSION_CREATED", {
            "installmentId": "ord-1", "paymentUrl": "https://pay.example/pay/ord-1?lang=ar", "providerSessionId": "", "status": "AwaitingCheckout",
        }),
    )
    client = make_client(language="ar_001", user_agent_suffix="odoo/17.0")
    session = client.create_session({"orderReferenceId": "S1", "totalAmount": 1200.0})
    assert session.order_id == "ord-1"
    assert session.payment_url == "https://pay.example/pay/ord-1?lang=ar"
    assert session.status == "AwaitingCheckout"
    assert session.request_id == "req-1"
    sent = responses.calls[0].request
    assert sent.headers["X-Api-Key"] == "sk_test_abc123"
    assert sent.headers["Accept"] == "application/json"
    assert sent.headers["Accept-Language"] == "ar"
    assert sent.headers["Content-Type"] == "application/json; charset=utf-8"
    assert sent.headers["User-Agent"].startswith("qasimha-odoo/1.0.0 (python/")
    assert sent.headers["User-Agent"].endswith(" odoo/17.0")
    assert UUID4.match(sent.headers["Idempotency-Key"])
    assert UUID4.match(sent.headers["X-Correlation-Id"])
    assert uuid.UUID(sent.headers["Idempotency-Key"]).version == 4
    assert json.loads(sent.body) == {"orderReferenceId": "S1", "totalAmount": 1200.0}


@responses.activate
def test_get_requests_carry_no_idempotency_key():
    responses.get(SANDBOX + "/api/v1/merchant/orders/counts", json=envelope(data={"all": 3, "captured": 1}))
    assert make_client().order_counts() == {"all": 3, "captured": 1}
    assert "Idempotency-Key" not in responses.calls[0].request.headers


@responses.activate
def test_duplicate_reference_on_first_attempt_raises_with_existing_url():
    responses.post(
        SANDBOX + "/api/v1/pay/session/create",
        status=409,
        json=envelope(
            "DUPLICATE_ORDER_REFERENCE", {"installmentId": "ord-9", "paymentUrl": "https://pay.example/pay/ord-9"},
            success=False, message="Duplicate",
        ),
    )
    with pytest.raises(DuplicateOrderReferenceError) as caught:
        make_client().create_session({"orderReferenceId": "S1"})
    assert caught.value.existing_order_id == "ord-9"
    assert caught.value.existing_payment_url == "https://pay.example/pay/ord-9"
    assert caught.value.http_status == 409 and caught.value.request_id == "req-1"


@responses.activate
def test_duplicate_reference_on_retry_is_the_earlier_success():
    url = SANDBOX + "/api/v1/pay/session/create"
    responses.post(url, status=503, json=envelope("UNAVAILABLE", success=False))
    responses.post(url, status=409, json=envelope(
        "DUPLICATE_ORDER_REFERENCE",
        {"installmentId": "ord-9", "paymentUrl": "https://pay.example/pay/ord-9", "status": "AwaitingCheckout"},
        success=False,
    ))
    session = make_client().create_session({"orderReferenceId": "S1"})
    assert session.order_id == "ord-9" and session.replayed is True and session.status == "AwaitingCheckout"
    keys = {call.request.headers["Idempotency-Key"] for call in responses.calls}
    assert len(keys) == 1


@responses.activate
def test_declined_and_validation_errors():
    url = SANDBOX + "/api/v1/pay/session/create"
    responses.post(url, status=422, json=envelope("ORDER_DECLINED", {"installmentId": "ord-d"}, success=False, message="Declined"))
    with pytest.raises(OrderDeclinedError) as caught:
        make_client().create_session({})
    assert caught.value.order_id == "ord-d"
    responses.post(url, status=400, json=envelope(
        "VALIDATION_ERROR", success=False, message="Invalid", errors=[{"field": "Items[0].Quantity", "message": "must be >= 1"}],
    ))
    with pytest.raises(ValidationError) as caught:
        make_client().create_session({})
    assert caught.value.field_names() == ["Items[0].Quantity"]
    assert caught.value.message == "Invalid"


@responses.activate
def test_empty_401_and_403_bodies():
    responses.get(SANDBOX + "/api/v1/merchant/orders/counts", status=401, body="", headers={"WWW-Authenticate": 'ApiKey realm="merchant-api"'})
    with pytest.raises(AuthenticationError) as caught:
        make_client().order_counts()
    assert caught.value.http_status == 401 and caught.value.code is None
    responses.get(SANDBOX + "/api/v1/merchant/orders/counts", status=403, body="")
    with pytest.raises(PermissionDeniedError):
        make_client().order_counts()
    responses.get(SANDBOX + "/api/v1/merchant/orders/x", status=404, json=envelope("NOT_FOUND", success=False, message="No order"))
    with pytest.raises(NotFoundError):
        make_client().get_order("x")


@responses.activate
def test_retries_on_429_honour_retry_after_and_stop_on_500():
    url = SANDBOX + "/api/v1/merchant/orders/counts"
    responses.get(url, status=429, json=envelope("RATE_LIMITED", success=False), headers={"Retry-After": "2"})
    responses.get(url, status=502, body="bad gateway")
    responses.get(url, json=envelope(data={"all": 1}))
    sleeps = []
    client = make_client(sleep=sleeps.append)
    assert client.order_counts() == {"all": 1}
    assert sleeps == [2.0, 1.0]
    assert len(responses.calls) == 3

    responses.get(url, status=500, json=envelope("SERVER_ERROR", success=False, message="boom"))
    with pytest.raises(ServerError):
        client.order_counts()
    assert len(responses.calls) == 4


@responses.activate
def test_rate_limit_error_after_exhausting_retries():
    url = SANDBOX + "/api/v1/merchant/orders/counts"
    for _ in range(3):
        responses.get(url, status=429, json=envelope("RATE_LIMITED", success=False, message="slow down"), headers={"Retry-After": "1"})
    with pytest.raises(RateLimitError) as caught:
        make_client().order_counts()
    assert caught.value.retry_after == 1
    assert len(responses.calls) == 3


@responses.activate
def test_connection_errors_are_retried_then_raised():
    url = SANDBOX + "/api/v1/merchant/orders/counts"
    responses.get(url, body=requests.exceptions.ConnectTimeout("timed out"))
    responses.get(url, body=requests.exceptions.ConnectionError("refused"))
    responses.get(url, body=requests.exceptions.ConnectionError("refused"))
    logs = []
    with pytest.raises(QasimhaConnectionError) as caught:
        make_client(logger=lambda level, message, fields: logs.append((level, message, fields))).order_counts()
    assert "sk_test" not in str(caught.value)
    assert len(responses.calls) == 3
    assert [entry[1] for entry in logs] == ["request failed", "retrying request", "request failed", "retrying request", "request failed"]
    assert all("sk_test" not in json.dumps(entry[2]) for entry in logs)


@responses.activate
def test_two_decimal_success_with_success_false_is_an_error():
    responses.get(SANDBOX + "/api/v1/merchant/orders/counts", json=envelope("FAILED", success=False, message="nope"))
    with pytest.raises(Exception) as caught:
        make_client().order_counts()
    assert caught.value.code == "FAILED"


@responses.activate
def test_order_mapping_from_fixture(fixture):
    detail = fixture("order-detail.declined.json")
    responses.get(SANDBOX + "/api/v1/merchant/orders/5c4a3eb5-c2b1-4d0f-b32a-062c379cfeac", json=detail)
    order = make_client().get_order("5c4a3eb5-c2b1-4d0f-b32a-062c379cfeac")
    assert order.id == "5c4a3eb5-c2b1-4d0f-b32a-062c379cfeac"
    assert order.order_reference_id == "CART-101412-9299-G"
    assert order.status == "Declined"
    assert order.total_amount == Decimal("250.00")
    assert order.currency_code == "SAR" and order.payment_url is None
    assert order.refundable_amount == Decimal("0.00")
    assert order.request_id == detail["uuid"]
    assert order.raw["customer"]["name"] == "Noura Al-Shammari"


@responses.activate
def test_order_by_reference_encodes_segments(fixture):
    responses.get(SANDBOX + "/api/v1/merchant/orders/by-reference/S00042/2026%201", json=fixture("order-by-reference.json"))
    order = make_client().get_order_by_reference("S00042/2026 1")
    assert order.status == "Declined"
    assert responses.calls[0].request.url.endswith("/by-reference/S00042/2026%201")


@responses.activate
def test_list_orders_and_integer_statuses(fixture):
    listing = fixture("orders-list.json")
    listing["data"]["data"][0]["status"] = 5
    responses.get(SANDBOX + "/api/v1/merchant/orders", json=listing)
    page = make_client().list_orders(search="CART", page=1, page_size=2)
    assert page["items"][0].status == "Confirmed"
    assert page["pagination"]["totalItems"] == 19
    assert "search=CART" in responses.calls[0].request.url and "pageSize=2" in responses.calls[0].request.url


@responses.activate
def test_refund_cancel_fulfill_and_webhook_endpoint():
    responses.post(
        SANDBOX + "/api/v1/merchant/orders/o-1/refund",
        json=envelope("REFUNDED", {"id": "o-1", "status": "PartiallyReversed", "refundedAmount": 10.5}),
    )
    assert make_client().refund_order("o-1", Decimal("10.50"), reason="Damaged")["refundedAmount"] == Decimal("10.5")
    assert json.loads(responses.calls[0].request.body) == {"amount": 10.5, "reason": "Damaged"}
    with pytest.raises(ValidationError):
        make_client().refund_order("o-1", "10.555")
    with pytest.raises(ValidationError):
        make_client().refund_order("o-1", 0)

    responses.post(SANDBOX + "/api/v1/merchant/orders/o-1/cancel", json=envelope("CANCELLED", {"id": "o-1", "status": "Cancelled"}))
    assert make_client().cancel_order("o-1")["status"] == "Cancelled"

    responses.post(SANDBOX + "/api/v1/merchant/orders/o-1/fulfill", json=envelope("FULFILLED", {"id": "o-1", "status": "FullyFulfilled"}))
    make_client().fulfill_order("o-1", 214.25, shipping_company="Aramex", tracking_number="T1")
    assert json.loads(responses.calls[-1].request.body) == {"shippedAmount": 214.25, "shippingCompany": "Aramex", "trackingNumber": "T1"}

    responses.post(
        SANDBOX + "/api/v1/merchant/webhooks", status=201,
        json=envelope("WEBHOOK_CREATED", {"id": "wh-1", "secret": "whsec_x", "secretHint": "sec_x"}),
    )
    created = make_client().create_webhook_endpoint("https://shop.example/payment/qasimha/webhook", description="Odoo")
    assert created["secret"] == "whsec_x"
    body = json.loads(responses.calls[-1].request.body)
    assert body["url"] == "https://shop.example/payment/qasimha/webhook" and "order.confirmed" in body["events"]
    with pytest.raises(ValidationError):
        make_client().create_webhook_endpoint("http://shop.example/hook")
    with pytest.raises(ValidationError):
        make_client().create_webhook_endpoint("https://shop.example/hook", events=["order.teleported"])


def test_backoff_and_retry_after_parsing():
    assert backoff_ms(0, lambda: 0.0) == 500
    assert backoff_ms(1, lambda: 0.0) == 1000
    assert backoff_ms(10, lambda: 0.999) == 8000 + 249
    assert parse_retry_after("7") == 7
    assert parse_retry_after(None) is None
    assert parse_retry_after("garbage") is None
    assert parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT", now=1445412470) == 10
