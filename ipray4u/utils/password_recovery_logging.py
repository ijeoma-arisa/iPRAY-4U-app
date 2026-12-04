import logging

import httpx
from supabase_auth.errors import (
    AuthApiError,
    AuthRetryableError,
    AuthSessionMissingError,
    AuthUnknownError,
    AuthWeakPasswordError,
)


ALLOWED_STAGES = frozenset({"send", "client_init", "verify", "update", "cleanup"})
ALLOWED_CATEGORIES = frozenset({
    "cleanup_failed",
    "initialization_failed",
    "malformed_response",
    "policy_rejected",
    "rate_limited",
    "request_failed",
    "session_missing",
    "token_rejected",
    "update_uncertain",
    "verification_failed",
})
ALLOWED_OUTCOMES = frozenset({
    "confirmed_rejection",
    "not_applicable",
    "uncertain",
})
LOGGABLE_AUTH_ERROR_CODES = frozenset({
    "otp_expired",
    "over_email_send_rate_limit",
    "over_request_rate_limit",
    "request_timeout",
    "same_password",
    "unexpected_failure",
    "weak_password",
})
ALLOWED_LEVELS = frozenset({logging.INFO, logging.WARNING, logging.ERROR})


def _exception_label(error: Exception | None) -> str | None:
    if error is None:
        return None

    # Check specific SDK and HTTPX subclasses before their broader parents.
    if isinstance(error, AuthWeakPasswordError):
        return "auth_weak_password_error"
    if isinstance(error, AuthSessionMissingError):
        return "auth_session_missing_error"
    if isinstance(error, AuthRetryableError):
        return "auth_retryable_error"
    if isinstance(error, AuthUnknownError):
        return "auth_unknown_error"
    if isinstance(error, AuthApiError):
        return "auth_api_error"
    if isinstance(error, httpx.TimeoutException):
        return "httpx_timeout_error"
    if isinstance(error, httpx.TransportError):
        return "httpx_transport_error"
    if isinstance(error, ValueError):
        return "value_error"
    if isinstance(error, AttributeError):
        return "attribute_error"
    if isinstance(error, TypeError):
        return "type_error"
    if isinstance(error, TimeoutError):
        return "timeout_error"
    if isinstance(error, ConnectionError):
        return "connection_error"
    if isinstance(error, RuntimeError):
        return "runtime_error"
    return "unexpected_exception"


def _safe_sdk_code(error: Exception | None) -> str | None:
    if error is None:
        return None

    try:
        code = getattr(error, "code", None)
    except Exception:
        return "unrecognized"

    if code is None:
        return None
    if type(code) is not str:
        return "unrecognized"
    return code if code in LOGGABLE_AUTH_ERROR_CODES else "unrecognized"


def _safe_http_status(error: Exception | None) -> int | None:
    if error is None:
        return None

    try:
        status = getattr(error, "status", None)
    except Exception:
        return None

    if type(status) is not int:
        return None
    return status if 100 <= status <= 599 else None


def log_password_recovery_event(
    logger,
    *,
    level: int,
    stage: str,
    category: str,
    outcome: str,
    error: Exception | None = None,
) -> None:
    try:
        safe_level = level if level in ALLOWED_LEVELS else logging.WARNING
        safe_stage = stage if stage in ALLOWED_STAGES else "unknown"
        safe_category = category if category in ALLOWED_CATEGORIES else "unknown"
        safe_outcome = outcome if outcome in ALLOWED_OUTCOMES else "uncertain"

        fields = [
            "event=password_recovery",
            f"stage={safe_stage}",
            f"category={safe_category}",
            f"outcome={safe_outcome}",
        ]

        exception_type = _exception_label(error)
        if exception_type is not None:
            fields.append(f"exception_type={exception_type}")

        sdk_code = _safe_sdk_code(error)
        if sdk_code is not None:
            fields.append(f"sdk_code={sdk_code}")

        http_status = _safe_http_status(error)
        if http_status is not None:
            fields.append(f"http_status={http_status}")

        logger.log(safe_level, " ".join(fields))
    except Exception:
        # Diagnostics are best-effort and must never change an authentication result.
        pass
