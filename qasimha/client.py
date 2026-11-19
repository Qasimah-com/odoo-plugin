"""HTTP client for the merchant API (docs/sdk-design.md sections 2-6, 8-10)."""

import json
import platform
import random as random_module
import re
import time
import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from email.utils import parsedate_to_datetime
from typing import Any, Mapping, Optional
from urllib.parse import quote, urlencode, urlsplit

import requests

from . import money
from .errors import (
    ApiError,
    AuthenticationError,
    ConfigurationError,
    ConflictError,
    DuplicateOrderReferenceError,
    NotFoundError,
    OrderDeclinedError,
    PermissionDeniedError,
    QasimhaConnectionError,
    QasimhaError,
    RateLimitError,
    ServerError,
    ValidationError,
)
from .outcome_rule import normalise_status

VERSION = "1.0.0"
API_PREFIX = "/api/v1"
ENVIRONMENTS = {
    "production": "https://api.qasimha.com",
    "sandbox": "https://api-uat.qasimha.com",
}
DEFAULT_TIMEOUT = 30.0
DEFAULT_MAX_RETRIES = 2
MAX_RETRIES = 5
RETRYABLE_STATUSES = {429, 502, 503, 504}
MAX_BACKOFF_MS = 8000
MAX_RETRY_AFTER_MS = 30000
WEBHOOK_EVENTS = (
    "order.confirmed",
    "order.declined",
    "order.fulfilled",
    "order.partially_fulfilled",
    "order.refunded",
    "order.partially_refunded",
    "order.voided",
    "order.cancelled",
    "order.expired",
)

_KEY = re.compile(r"^sk_(test|live)_[A-Za-z0-9]+$")
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}


def environment_for_key(api_key):
    if not isinstance(api_key, str) or not _KEY.match(api_key):
        raise ConfigurationError("The API key must look like sk_test_... or sk_live_...")
    return "production" if api_key.startswith("sk_live_") else "sandbox"


def mask_key(api_key):
    if not isinstance(api_key, str) or not api_key:
        return ""
    prefix = api_key[:8] if _KEY.match(api_key) else api_key[:3]
    return "%s…%s" % (prefix, api_key[-4:])


def backoff_ms(retry_index, random):
    return min(2 ** retry_index * 500, MAX_BACKOFF_MS) + int(random() * 250)


def parse_retry_after(value, now=None):
    if value is None:
        return None
    text = str(value).strip()
    if re.match(r"^\d+$", text):
        return int(text)
    try:
        moment = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        return None
    if moment is None:
        return None
    if moment.tzinfo is None:
        return None
    now_seconds = time.time() if now is None else now
    return max(0, int(moment.timestamp() - now_seconds + 0.999))


@dataclass
class Response:
    status: int
    headers: Mapping[str, str]
    envelope: Optional[Mapping[str, Any]]
    text: str
    request_id: Optional[str]
    replayed: bool
    attempt: int

    @property
    def data(self):
        data = self.envelope.get("data") if self.envelope else None
        return data if isinstance(data, Mapping) else {}

    @property
    def code(self):
        return self.envelope.get("code") if self.envelope else None

    @property
    def ok(self):
        if not 200 <= self.status < 300:
            return False
        if self.envelope is None:
            return True
        success = self.envelope.get("success", self.envelope.get("isSuccess"))
        return success is not False


@dataclass
class Session:
    order_id: Optional[str]
    payment_url: Optional[str]
    provider_session_id: Optional[str]
    status: Optional[str]
    request_id: Optional[str] = None
    replayed: bool = False


@dataclass
class Order:
    id: Optional[str]
    order_reference_id: Optional[str]
    status: Optional[str]
    total_amount: Optional[Decimal]
    currency_code: Optional[str]
    payment_url: Optional[str]
    captured_amount: Optional[Decimal]
    refunded_amount: Optional[Decimal]
    refundable_amount: Optional[Decimal]
    request_id: Optional[str] = None
    raw: Mapping[str, Any] = field(default_factory=dict)


def _string(data, key):
    value = data.get(key)
    return value if isinstance(value, str) and value else None


def _decimal(data, key):
    value = data.get(key)
    if value is None or isinstance(value, bool):
        return None
    try:
        return money.to_decimal(value)
    except (TypeError, ValueError):
        return None


def order_from_data(data, request_id=None):
    return Order(
        id=_string(data, "id"),
        order_reference_id=_string(data, "orderReferenceId"),
        status=normalise_status(data.get("status")),
        total_amount=_decimal(data, "totalAmount"),
        currency_code=_string(data, "currencyCode"),
        payment_url=_string(data, "paymentUrl"),
        captured_amount=_decimal(data, "capturedAmount"),
        refunded_amount=_decimal(data, "refundedAmount"),
        refundable_amount=_decimal(data, "refundableAmount"),
        request_id=request_id,
        raw=data,
    )


def map_error(response):
    envelope = response.envelope or {}
    code = envelope.get("code")
    data = response.data
    status = response.status
    init = {
        "code": code,
        "http_status": status,
        "request_id": response.request_id,
        "errors": envelope.get("errors") or [],
        "raw": response.envelope if response.envelope is not None else response.text,
    }
    message = envelope.get("message") or (
        "Unexpected redirect (HTTP %d)" % status if 300 <= status < 400 else "Request failed with HTTP %d%s" % (status, " %s" % code if code else "")
    )
    if 200 <= status < 300:
        return ApiError(message, **init)
    if status == 400:
        return ValidationError(message, **init)
    if status == 401:
        return AuthenticationError(envelope.get("message") or "The API key was rejected (401)", **init)
    if status == 403:
        return PermissionDeniedError(envelope.get("message") or "The API key lacks the scope this call needs (403)", **init)
    if status == 404:
        return NotFoundError(message, **init)
    if status == 409:
        if code == "DUPLICATE_ORDER_REFERENCE":
            return DuplicateOrderReferenceError(
                message,
                existing_order_id=_string(data, "installmentId"),
                existing_payment_url=_string(data, "paymentUrl"),
                **init,
            )
        return ConflictError(message, **init)
    if status == 422 and code == "ORDER_DECLINED":
        return OrderDeclinedError(message, order_id=_string(data, "installmentId"), **init)
    if status == 429:
        return RateLimitError(message, retry_after=parse_retry_after(response.headers.get("Retry-After")), **init)
    if status >= 500:
        return ServerError(message, **init)
    return ApiError(message, **init)


class Client:
    def __init__(
        self,
        api_key,
        *,
        environment=None,
        base_url=None,
        timeout=DEFAULT_TIMEOUT,
        max_retries=DEFAULT_MAX_RETRIES,
        language="en",
        user_agent_suffix=None,
        logger=None,
        session=None,
        sleep=time.sleep,
        random=random_module.random,
    ):
        key_environment = environment_for_key(api_key)
        if environment is not None:
            if environment not in ENVIRONMENTS:
                raise ConfigurationError("environment must be 'sandbox' or 'production'")
            if environment != key_environment:
                raise ConfigurationError(
                    "The API key prefix (%s) does not match the %s environment" % (api_key[:8], environment)
                )
        self.environment = environment or key_environment
        if base_url is not None:
            parts = urlsplit(base_url)
            if parts.scheme != "https" and not (parts.scheme == "http" and (parts.hostname or "").lower() in _LOCAL_HOSTS):
                raise ConfigurationError("baseUrl must use https")
            self.base_url = base_url.rstrip("/")
        else:
            self.base_url = ENVIRONMENTS[self.environment]
        if not isinstance(timeout, (int, float)) or timeout <= 0:
            raise ConfigurationError("timeout must be positive")
        if not isinstance(max_retries, int) or max_retries < 0 or max_retries > MAX_RETRIES:
            raise ConfigurationError("maxRetries must be between 0 and %d" % MAX_RETRIES)
        self._api_key = api_key
        self.timeout = float(timeout)
        self.max_retries = max_retries
        self.language = "ar" if str(language).lower().startswith("ar") else "en"
        self.user_agent = "qasimha-odoo/%s (python/%s; %s)%s" % (
            VERSION,
            platform.python_version(),
            platform.system() or "unknown",
            " %s" % user_agent_suffix if user_agent_suffix else "",
        )
        self._logger = logger
        self._session = session or requests.Session()
        self._sleep = sleep
        self._random = random

    def __repr__(self):
        return "<Client %s %s>" % (self.environment, self.masked_key())

    def masked_key(self):
        return mask_key(self._api_key)

    # --- transport -------------------------------------------------------------------------

    def request(self, method, path, *, query=None, body=None, idempotency_key=None):
        response = self.send(method, path, query=query, body=body, idempotency_key=idempotency_key)
        if not response.ok:
            raise map_error(response)
        return response

    def send(self, method, path, *, query=None, body=None, idempotency_key=None):
        correlation_id = str(uuid.uuid4())
        if method != "GET" and idempotency_key is not False:
            idempotency_key = idempotency_key or str(uuid.uuid4())
        else:
            idempotency_key = None
        retries_allowed = method == "GET" or idempotency_key is not None
        max_attempts = self.max_retries + 1 if retries_allowed else 1
        url = self._url(path, query)
        log_path = urlsplit(url).path
        payload = None if body is None else json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        headers = self._headers(payload is not None, correlation_id, idempotency_key)

        for attempt in range(1, max_attempts + 1):
            started = time.monotonic()
            try:
                response = self._attempt(method, url, headers, payload, attempt)
            except requests.exceptions.RequestException as error:
                self._log(
                    "warning", "request failed", method=method, path=log_path, status=None, durationMs=self._elapsed(started),
                    requestId=None, attempt=attempt, code=None, error=error.__class__.__name__,
                )
                if attempt >= max_attempts:
                    raise QasimhaConnectionError("%s %s failed: %s" % (method, log_path, error.__class__.__name__)) from error
                self._pause(method, log_path, attempt, None)
                continue
            ok = response.ok
            self._log(
                "debug" if ok else "warning", "request completed" if ok else "request rejected", method=method, path=log_path,
                status=response.status, durationMs=self._elapsed(started), requestId=response.request_id, attempt=attempt, code=response.code,
            )
            if ok or attempt >= max_attempts or not self._is_retryable(response):
                return response
            self._pause(method, log_path, attempt, response)
        raise QasimhaConnectionError("%s %s exhausted its attempts" % (method, log_path))

    def _attempt(self, method, url, headers, payload, attempt):
        raw = self._session.request(
            method,
            url,
            headers=headers,
            data=payload,
            timeout=self.timeout,
            allow_redirects=False,
        )
        text = raw.text if raw.content else ""
        envelope = None
        if text:
            try:
                parsed = json.loads(text, parse_float=Decimal)
            except ValueError:
                parsed = None
            if isinstance(parsed, Mapping):
                envelope = parsed
        request_id = (envelope or {}).get("uuid") or raw.headers.get("X-Request-Id")
        return Response(
            status=raw.status_code,
            headers=raw.headers,
            envelope=envelope,
            text=text,
            request_id=request_id if isinstance(request_id, str) else None,
            replayed=str(raw.headers.get("Idempotent-Replay", "")).lower() == "true",
            attempt=attempt,
        )

    @staticmethod
    def _is_retryable(response):
        if response.status in RETRYABLE_STATUSES:
            return True
        return response.status == 409 and response.code == "REQUEST_IN_PROGRESS"

    def _pause(self, method, path, attempt, response):
        delay_ms = backoff_ms(attempt - 1, self._random)
        if response is not None and response.status == 429:
            retry_after = parse_retry_after(response.headers.get("Retry-After"))
            if retry_after is not None:
                delay_ms = min(retry_after * 1000, MAX_RETRY_AFTER_MS)
        self._log(
            "info", "retrying request", method=method, path=path, status=response.status if response else None,
            requestId=response.request_id if response else None, attempt=attempt, code=response.code if response else None, delayMs=delay_ms,
        )
        self._sleep(delay_ms / 1000.0)

    def _url(self, path, query):
        url = "%s%s%s" % (self.base_url, API_PREFIX, path)
        if query:
            items = [(key, value) for key, value in query.items() if value is not None]
            if items:
                url = "%s?%s" % (url, urlencode(items))
        return url

    def _headers(self, has_body, correlation_id, idempotency_key):
        headers = {
            "X-Api-Key": self._api_key,
            "Accept": "application/json",
            "Accept-Language": self.language,
            "User-Agent": self.user_agent,
            "X-Correlation-Id": correlation_id,
        }
        if has_body:
            headers["Content-Type"] = "application/json; charset=utf-8"
        if idempotency_key is not None:
            headers["Idempotency-Key"] = idempotency_key
        return headers

    @staticmethod
    def _elapsed(started):
        return int((time.monotonic() - started) * 1000)

    def _log(self, level, message, **fields):
        if self._logger is not None:
            self._logger(level, message, fields)

    # --- checkout --------------------------------------------------------------------------

    def create_session(self, payload, *, idempotency_key=None):
        response = self.send("POST", "/pay/session/create", body=payload, idempotency_key=idempotency_key)
        if not response.ok:
            error = map_error(response)
            if isinstance(error, DuplicateOrderReferenceError) and response.attempt > 1 and error.existing_order_id:
                self._log(
                    "info", "duplicate reference on retry treated as the earlier success", path="/pay/session/create",
                    requestId=response.request_id, attempt=response.attempt, code=response.code,
                )
                return Session(
                    order_id=error.existing_order_id,
                    payment_url=error.existing_payment_url,
                    provider_session_id=None,
                    status=normalise_status(response.data.get("status")),
                    request_id=response.request_id,
                    replayed=True,
                )
            raise error
        data = response.data
        return Session(
            order_id=_string(data, "installmentId") or _string(data, "orderId") or _string(data, "id"),
            payment_url=_string(data, "paymentUrl"),
            provider_session_id=_string(data, "providerSessionId"),
            status=normalise_status(data.get("status")),
            request_id=response.request_id,
            replayed=response.replayed,
        )

    # --- orders ----------------------------------------------------------------------------

    def get_order(self, order_id):
        if not order_id:
            raise ValidationError.for_field("Id", "an order id is required")
        response = self.request("GET", "/merchant/orders/%s" % quote(str(order_id), safe=""))
        return order_from_data(response.data, response.request_id)

    def get_order_by_reference(self, reference):
        if not reference:
            raise ValidationError.for_field("OrderReferenceId", "a reference is required")
        encoded = "/".join(quote(segment, safe="") for segment in str(reference).split("/"))
        response = self.request("GET", "/merchant/orders/by-reference/%s" % encoded)
        return order_from_data(response.data, response.request_id)

    def list_orders(self, *, status=None, search=None, page=1, page_size=20):
        response = self.request("GET", "/merchant/orders", query={"status": status, "search": search, "page": page, "pageSize": page_size})
        data = response.data
        rows = data.get("data") or data.get("items") or []
        return {
            "items": [order_from_data(row) for row in rows if isinstance(row, Mapping)],
            "pagination": data.get("pagination") or {},
            "request_id": response.request_id,
        }

    def order_counts(self):
        response = self.request("GET", "/merchant/orders/counts")
        return dict(response.data)

    def capture_order(self, order_id):
        response = self.request("POST", "/merchant/orders/%s/capture" % quote(str(order_id), safe=""))
        return dict(response.data)

    def cancel_order(self, order_id):
        response = self.request("POST", "/merchant/orders/%s/cancel" % quote(str(order_id), safe=""))
        return dict(response.data)

    def refund_order(self, order_id, amount, reason=None):
        if not money.is_two_decimals(amount) or money.halalas(amount) <= 0:
            raise ValidationError.for_field("Amount", "the refund amount must be positive with at most two decimals")
        body = {"amount": money.amount(money.halalas(amount))}
        if reason:
            body["reason"] = str(reason)[:500]
        response = self.request("POST", "/merchant/orders/%s/refund" % quote(str(order_id), safe=""), body=body)
        return dict(response.data)

    def fulfill_order(self, order_id, shipped_amount, *, shipping_company=None, tracking_number=None, tracking_url=None):
        if not money.is_two_decimals(shipped_amount) or money.halalas(shipped_amount) <= 0:
            raise ValidationError.for_field("ShippedAmount", "the shipped amount must be positive with at most two decimals")
        body = {"shippedAmount": money.amount(money.halalas(shipped_amount))}
        if shipping_company:
            body["shippingCompany"] = str(shipping_company)[:255]
        if tracking_number:
            body["trackingNumber"] = str(tracking_number)[:255]
        if tracking_url:
            body["trackingUrl"] = str(tracking_url)[:2048]
        response = self.request("POST", "/merchant/orders/%s/fulfill" % quote(str(order_id), safe=""), body=body)
        return dict(response.data)

    # --- webhook endpoints -----------------------------------------------------------------

    def create_webhook_endpoint(self, url, *, description=None, events=None):
        if not isinstance(url, str) or urlsplit(url).scheme != "https":
            raise ValidationError.for_field("Url", "the webhook URL must use https")
        events = list(events) if events is not None else list(WEBHOOK_EVENTS)
        unknown = [event for event in events if event not in WEBHOOK_EVENTS and event != "order.completed"]
        if unknown:
            raise ValidationError.for_field("Events", "unknown event %s" % unknown[0])
        body = {"url": url, "events": events}
        if description:
            body["description"] = str(description)[:255]
        response = self.request("POST", "/merchant/webhooks", body=body)
        return dict(response.data)

    def list_webhook_endpoints(self):
        response = self.request("GET", "/merchant/webhooks")
        data = self.envelope_list(response)
        return [dict(row) for row in data if isinstance(row, Mapping)]

    @staticmethod
    def envelope_list(response):
        data = response.envelope.get("data") if response.envelope else None
        return data if isinstance(data, list) else []


def describe(error):
    """Log-safe description of an API error: code, status and request id, never a key or PII."""
    if isinstance(error, QasimhaError):
        return "%s code=%s status=%s request=%s" % (error.__class__.__name__, error.code, error.http_status, error.request_id)
    return error.__class__.__name__
