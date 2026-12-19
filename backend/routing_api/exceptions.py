"""Custom exceptions and sanitized DRF exception handling."""

from __future__ import annotations

import logging
from typing import Any

from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler

logger = logging.getLogger(__name__)


class ExternalServiceError(Exception):
    """Base exception for upstream API failures with safe client messages."""

    status_code: int = status.HTTP_502_BAD_GATEWAY
    error_code: str = "upstream_error"

    def __init__(self, message: str, status_code: int | None = None, error_code: str | None = None):
        super().__init__(message)
        if status_code is not None:
            self.status_code = status_code
        if error_code is not None:
            self.error_code = error_code


class MissingApiCredentialsError(ExternalServiceError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    error_code = "missing_api_credentials"


class UpstreamTimeoutError(ExternalServiceError):
    status_code = status.HTTP_504_GATEWAY_TIMEOUT
    error_code = "upstream_timeout"


class UpstreamRateLimitError(ExternalServiceError):
    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    error_code = "upstream_rate_limit"

    def __init__(self, message: str, retry_after: int | None = None):
        self.retry_after = retry_after
        super().__init__(message)


class QuotaExceededError(UpstreamRateLimitError):
    error_code = "upstream_quota_exhausted"

    def __init__(self, provider: str, retry_after: int | None):
        message = (
            f"The demo's {provider} usage limit is temporarily exhausted. Try again later."
            if retry_after is not None
            else f"This {provider} request exceeds the demo's per-window usage limit."
        )
        super().__init__(message, retry_after=retry_after)


class QuotaUnavailableError(ExternalServiceError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    error_code = "upstream_quota_unavailable"

    def __init__(self):
        super().__init__("The demo's provider usage tracker is unavailable. Try again shortly.")


class UpstreamAuthError(ExternalServiceError):
    status_code = status.HTTP_502_BAD_GATEWAY
    error_code = "upstream_auth_error"


class UnexpectedUpstreamResponseError(ExternalServiceError):
    status_code = status.HTTP_502_BAD_GATEWAY
    error_code = "unexpected_upstream_response"


def custom_exception_handler(exc: Exception, context: dict[str, Any]) -> Response:
    """Return consistent, sanitized JSON error responses without stack traces."""
    if isinstance(exc, ExternalServiceError):
        headers = {}
        if isinstance(exc, UpstreamRateLimitError) and exc.retry_after is not None:
            headers["Retry-After"] = str(exc.retry_after)
        return Response(
            {
                "error": exc.error_code,
                "message": str(exc),
            },
            status=exc.status_code,
            headers=headers,
        )

    response = exception_handler(exc, context)
    if response is not None:
        return Response(
            {
                "error": "validation_error" if response.status_code == 400 else "request_error",
                "message": "Invalid request parameters." if response.status_code == 400 else "Request failed.",
                "details": response.data,
            },
            status=response.status_code,
            headers=response.headers,
        )

    logger.exception("Unhandled server exception in routing_api")
    return Response(
        {
            "error": "internal_server_error",
            "message": "An unexpected internal error occurred.",
        },
        status=status.HTTP_500_INTERNAL_SERVER_ERROR,
    )
