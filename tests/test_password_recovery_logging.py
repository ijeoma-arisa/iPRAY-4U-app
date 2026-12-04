import logging

import httpx
import pytest
from supabase_auth.errors import (
    AuthApiError,
    AuthRetryableError,
    AuthSessionMissingError,
    AuthUnknownError,
    AuthWeakPasswordError,
)

from ipray4u.utils.password_recovery_logging import log_password_recovery_event


def _log_error(caplog, error, *, level=logging.ERROR):
    logger = logging.getLogger("tests.password_recovery")
    with caplog.at_level(logging.INFO, logger=logger.name):
        log_password_recovery_event(
            logger,
            level=level,
            stage="verify",
            category="verification_failed",
            outcome="uncertain",
            error=error,
        )
    return caplog.records[-1]


@pytest.mark.parametrize(
    ("error", "label"),
    [
        (AuthWeakPasswordError("secret", 422, ["secret"]), "auth_weak_password_error"),
        (AuthSessionMissingError(), "auth_session_missing_error"),
        (AuthRetryableError("secret", 503), "auth_retryable_error"),
        (AuthUnknownError("secret", ValueError("secret")), "auth_unknown_error"),
        (AuthApiError("secret", 403, "otp_expired"), "auth_api_error"),
        (httpx.ReadTimeout("secret"), "httpx_timeout_error"),
        (httpx.ConnectError("secret"), "httpx_transport_error"),
        (ValueError("secret"), "value_error"),
        (AttributeError("secret"), "attribute_error"),
        (TypeError("secret"), "type_error"),
        (TimeoutError("secret"), "timeout_error"),
        (ConnectionError("secret"), "connection_error"),
        (RuntimeError("secret"), "runtime_error"),
        (KeyError("secret"), "unexpected_exception"),
    ],
)
def test_exception_types_use_fixed_allowlisted_labels(caplog, error, label):
    record = _log_error(caplog, error)

    assert f"exception_type={label}" in record.getMessage()
    assert "secret" not in record.getMessage()
    assert record.exc_info is None


def test_specific_httpx_timeout_label_precedes_transport_parent(caplog):
    record = _log_error(caplog, httpx.ConnectTimeout("SENTINEL-secret"))

    assert "exception_type=httpx_timeout_error" in record.getMessage()
    assert "httpx_transport_error" not in record.getMessage()


def test_sdk_code_is_allowlisted_and_status_is_strictly_validated(caplog):
    record = _log_error(
        caplog,
        AuthApiError("SENTINEL-message", 403, "otp_expired"),
    )

    assert "sdk_code=otp_expired" in record.getMessage()
    assert "http_status=403" in record.getMessage()
    assert "SENTINEL" not in record.getMessage()


@pytest.mark.parametrize("status", [None, True, False, "500", 99, 600, -1])
def test_invalid_http_status_is_omitted(caplog, status):
    record = _log_error(caplog, AuthApiError("secret", status, "otp_expired"))

    assert "http_status=" not in record.getMessage()
    assert "sdk_code=otp_expired" in record.getMessage()


@pytest.mark.parametrize(
    "code",
    [
        "SENTINEL-unknown-code",
        123,
        ("SENTINEL-hashable-code",),
        ["unhashable-secret"],
    ],
)
def test_unknown_or_malformed_sdk_code_is_not_logged_verbatim(caplog, code):
    record = _log_error(caplog, AuthApiError("secret", 422, code))

    assert "sdk_code=unrecognized" in record.getMessage()
    assert "SENTINEL" not in record.getMessage()
    assert "unhashable-secret" not in record.getMessage()
    assert "http_status=422" in record.getMessage()


def test_string_subclass_sdk_code_is_rejected_without_formatting(caplog):
    class HostileString(str):
        def __str__(self):
            raise RuntimeError("SENTINEL-str-secret")

        def __format__(self, _format_spec):
            raise RuntimeError("SENTINEL-format-secret")

    record = _log_error(caplog, AuthApiError("secret", 422, HostileString("weak_password")))

    assert "sdk_code=unrecognized" in record.getMessage()
    assert "SENTINEL" not in record.getMessage()


def test_integer_subclass_http_status_is_omitted_without_formatting(caplog):
    class HostileInteger(int):
        def __str__(self):
            raise RuntimeError("SENTINEL-str-secret")

        def __format__(self, _format_spec):
            raise RuntimeError("SENTINEL-format-secret")

    record = _log_error(caplog, AuthApiError("secret", HostileInteger(422), "weak_password"))

    assert "sdk_code=weak_password" in record.getMessage()
    assert "http_status=" not in record.getMessage()
    assert "SENTINEL" not in record.getMessage()


def test_metadata_property_failures_preserve_other_safe_fields(caplog):
    class RaisingMetadataError(Exception):
        @property
        def code(self):
            raise RuntimeError("SENTINEL-code-secret")

        @property
        def status(self):
            raise RuntimeError("SENTINEL-status-secret")

    record = _log_error(caplog, RaisingMetadataError("SENTINEL-message"))

    message = record.getMessage()
    assert "event=password_recovery" in message
    assert "stage=verify" in message
    assert "category=verification_failed" in message
    assert "exception_type=unexpected_exception" in message
    assert "sdk_code=unrecognized" in message
    assert "http_status=" not in message
    assert "SENTINEL" not in message


def test_raising_code_property_preserves_valid_status(caplog):
    class RaisingCodeError(Exception):
        @property
        def code(self):
            raise RuntimeError("SENTINEL-code-secret")

        status = 503

    record = _log_error(caplog, RaisingCodeError("SENTINEL-message"))

    assert "sdk_code=unrecognized" in record.getMessage()
    assert "http_status=503" in record.getMessage()
    assert "SENTINEL" not in record.getMessage()


def test_raising_status_property_preserves_valid_sdk_code(caplog):
    class RaisingStatusError(Exception):
        code = "request_timeout"

        @property
        def status(self):
            raise RuntimeError("SENTINEL-status-secret")

    record = _log_error(caplog, RaisingStatusError("SENTINEL-message"))

    assert "sdk_code=request_timeout" in record.getMessage()
    assert "http_status=" not in record.getMessage()
    assert "SENTINEL" not in record.getMessage()


def test_unknown_exception_class_name_is_not_logged(caplog):
    sentinel_exception = type("SENTINELSecretException", (Exception,), {})

    record = _log_error(caplog, sentinel_exception("SENTINEL-message"))

    assert "exception_type=unexpected_exception" in record.getMessage()
    assert "SENTINEL" not in record.getMessage()


def test_invalid_internal_fields_use_safe_fallbacks(caplog):
    logger = logging.getLogger("tests.password_recovery.invalid_fields")
    with caplog.at_level(logging.INFO, logger=logger.name):
        log_password_recovery_event(
            logger,
            level=logging.CRITICAL,
            stage="SENTINEL-stage",
            category="SENTINEL-category",
            outcome="SENTINEL-outcome",
        )

    record = caplog.records[-1]
    assert record.levelno == logging.WARNING
    assert record.getMessage() == (
        "event=password_recovery stage=unknown category=unknown outcome=uncertain"
    )


def test_logger_failure_is_suppressed():
    class FailingLogger:
        def log(self, *_args, **_kwargs):
            raise RuntimeError("SENTINEL-logger-secret")

    log_password_recovery_event(
        FailingLogger(),
        level=logging.ERROR,
        stage="update",
        category="update_uncertain",
        outcome="uncertain",
        error=RuntimeError("SENTINEL-error-secret"),
    )
