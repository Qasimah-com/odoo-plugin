"""The module's own return routes and their parameters (docs/return-url-contract.md).

The hosted checkout appends ``orderId``, ``orderReferenceId`` and ``status`` to whichever URL it
navigates to. Those are hints for logging only; the outcome is always read back from the API.
"""

import re
import secrets
from dataclasses import dataclass
from typing import Mapping, Optional
from urllib.parse import urlencode, urlsplit

from .errors import ConfigurationError

RETURN_PATH = "/payment/qasimha/return"
CANCEL_PATH = "/payment/qasimha/cancel"
WEBHOOK_PATH = "/payment/qasimha/webhook"
MAX_URL_LENGTH = 1024
OUTCOMES = ("success", "failure", "cancel")

_TOKEN = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}


@dataclass(frozen=True)
class ReturnParams:
    reference: Optional[str]
    token: Optional[str]
    outcome: Optional[str]
    hosted_order_id: Optional[str]
    hosted_status: Optional[str]

    @property
    def is_well_formed(self):
        return bool(self.reference) and bool(self.token) and self.outcome in OUTCOMES


def new_token():
    return secrets.token_urlsafe(32)


def is_token(value):
    return isinstance(value, str) and bool(_TOKEN.match(value))


def check_base_url(base_url):
    parts = urlsplit(base_url or "")
    host = (parts.hostname or "").lower()
    if parts.scheme == "https" and host:
        return
    if parts.scheme == "http" and host in _LOCAL_HOSTS:
        return
    raise ConfigurationError(
        "The store must be served over HTTPS for Qasimha to send the shopper back to it (web.base.url is '%s')"
        % (base_url or "")
    )


def build_return_urls(base_url, reference, token):
    if not reference or len(reference) > 255:
        raise ConfigurationError("A transaction reference of at most 255 characters is required")
    if not is_token(token):
        raise ConfigurationError("The return token is malformed")
    check_base_url(base_url)
    root = base_url.rstrip("/")

    def url(path, outcome):
        query = urlencode({"reference": reference, "token": token, "outcome": outcome})
        result = "%s%s?%s" % (root, path, query)
        if len(result) > MAX_URL_LENGTH:
            raise ConfigurationError("The return URL exceeds %d characters" % MAX_URL_LENGTH)
        return result

    return {
        "success": url(RETURN_PATH, "success"),
        "failure": url(RETURN_PATH, "failure"),
        "cancel": url(CANCEL_PATH, "cancel"),
    }


def _first(params, key):
    value = params.get(key) if isinstance(params, Mapping) else None
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def parse_return_params(params, default_outcome=None):
    reference = _first(params, "reference")
    token = _first(params, "token")
    outcome = _first(params, "outcome") or default_outcome
    hosted_status = _first(params, "status")
    return ReturnParams(
        reference=reference if reference and len(reference) <= 255 else None,
        token=token if is_token(token) else None,
        outcome=outcome if outcome in OUTCOMES else None,
        hosted_order_id=_first(params, "orderId"),
        hosted_status=hosted_status.lower()[:32] if hosted_status else None,
    )
