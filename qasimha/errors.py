"""Error model of the merchant API (docs/sdk-design.md section 5)."""


class QasimhaError(Exception):
    def __init__(self, message, *, code=None, http_status=None, request_id=None, errors=None, raw=None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.http_status = http_status
        self.request_id = request_id
        self.errors = list(errors or [])
        self.raw = raw

    def field_names(self):
        return [error.get("field") for error in self.errors if isinstance(error, dict) and error.get("field")]


class ConfigurationError(QasimhaError):
    pass


class ValidationError(QasimhaError):
    @classmethod
    def for_field(cls, field, message):
        return cls("%s: %s" % (field, message), code="VALIDATION_ERROR", errors=[{"field": field, "message": message}])


class AuthenticationError(QasimhaError):
    pass


class PermissionDeniedError(QasimhaError):
    pass


class NotFoundError(QasimhaError):
    pass


class ConflictError(QasimhaError):
    pass


class DuplicateOrderReferenceError(ConflictError):
    def __init__(self, message, *, existing_order_id=None, existing_payment_url=None, **kwargs):
        super().__init__(message, **kwargs)
        self.existing_order_id = existing_order_id
        self.existing_payment_url = existing_payment_url


class OrderDeclinedError(QasimhaError):
    def __init__(self, message, *, order_id=None, **kwargs):
        super().__init__(message, **kwargs)
        self.order_id = order_id


class RateLimitError(QasimhaError):
    def __init__(self, message, *, retry_after=None, **kwargs):
        super().__init__(message, **kwargs)
        self.retry_after = retry_after


class ApiError(QasimhaError):
    pass


class ServerError(ApiError):
    pass


class QasimhaConnectionError(QasimhaError):
    pass


class WebhookSignatureError(QasimhaError):
    def __init__(self, message, reason):
        super().__init__(message)
        self.reason = reason
