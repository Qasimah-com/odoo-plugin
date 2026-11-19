"""Framework-independent client for the Qasimha merchant API.

Nothing in this package imports Odoo; the models under ``..models`` adapt it.
"""

from .client import (
    ENVIRONMENTS,
    VERSION,
    Client,
    Order,
    Session,
    environment_for_key,
    mask_key,
)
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
    WebhookSignatureError,
)
from .outcome_rule import Outcome, evaluate, normalise_status
from .request_builder import Address, Basket, Line, Person, build_session_request
from .return_url import ReturnParams, build_return_urls, new_token, parse_return_params
from .webhook_verifier import WebhookEvent, construct_event, verify_signature

__all__ = [
    "ENVIRONMENTS",
    "VERSION",
    "Address",
    "ApiError",
    "AuthenticationError",
    "Basket",
    "Client",
    "ConfigurationError",
    "ConflictError",
    "DuplicateOrderReferenceError",
    "Line",
    "NotFoundError",
    "Order",
    "OrderDeclinedError",
    "Outcome",
    "PermissionDeniedError",
    "Person",
    "QasimhaConnectionError",
    "QasimhaError",
    "RateLimitError",
    "ReturnParams",
    "ServerError",
    "Session",
    "ValidationError",
    "WebhookEvent",
    "WebhookSignatureError",
    "build_return_urls",
    "build_session_request",
    "construct_event",
    "environment_for_key",
    "evaluate",
    "mask_key",
    "new_token",
    "normalise_status",
    "parse_return_params",
    "verify_signature",
]
