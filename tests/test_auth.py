import os
import logging

import pytest
from supabase_auth.errors import (
    AuthApiError,
    AuthRetryableError,
    AuthSessionMissingError,
    AuthUnknownError,
    AuthWeakPasswordError,
)

from .helpers.assertions import assert_success_response
from ipray4u import create_app, limiter
from ipray4u.utils.success_messages import get_success
from ipray4u.routes.auth import (
    INVALID_EMAIL_MESSAGE,
    PASSWORD_RESET_ERROR_MESSAGE,
    PASSWORD_RESET_RATE_LIMIT_MESSAGE,
    PASSWORD_RESET_SAME_PASSWORD_MESSAGE,
    PASSWORD_RESET_SENT_MESSAGE,
    PASSWORD_RESET_TOKEN_HASH_KEY,
    PASSWORD_RESET_UNAVAILABLE_MESSAGE,
    PASSWORD_RESET_UPDATE_REJECTED_MESSAGE,
    PASSWORD_RESET_UPDATE_UNCERTAIN_MESSAGE,
    PASSWORD_RESET_VERIFICATION_FAILED_MESSAGE,
    PASSWORD_RESET_VERIFICATION_RATE_LIMIT_MESSAGE,
    PASSWORD_RESET_WEAK_PASSWORD_MESSAGE,
    get_password_reset_email_key,
)
from .helpers.urls import (
    SIGNUP_URL,
    VERIFY_URL,
    LOGIN_URL,
    LOGOUT_URL, 
    FORGOT_PASSWORD_URL,
    RESET_PASSWORD_URL,
    PRAYER_REQUESTS_URL,
)

# Signup Tests
# TODO: Add signup validation tests:
# - password mismatch
# - password too short
# - verify sign_up is not called on validation failure
    
def test_signup_page_loads(client):
    response = client.get(SIGNUP_URL)
    
    assert response.status_code == 200
    assert b"Sign Up" in response.data
    assert response.data.count(
        b'data-password-toggle="password confirm-password"'
    ) == 2
    assert b">Show<" not in response.data

def test_signup_with_valid_data_redirects_to_verify_page(
    client, 
    auth_form_data,
    mock_supabase,
    ):

    response = client.post(SIGNUP_URL, data=auth_form_data)
    
    assert response.status_code == 302
    assert response.headers["Location"] == VERIFY_URL
    
    mock_supabase.auth.sign_up.assert_called_once_with({
        "email": auth_form_data["email"],
        "password": auth_form_data["password"],
    })


def test_signup_normalizes_email_before_sending_to_supabase(
    client,
    auth_form_data,
    mock_supabase,
):
    auth_form_data["email"] = "  PERSON@EXAMPLE.COM  "

    response = client.post(SIGNUP_URL, data=auth_form_data)

    assert response.status_code == 302
    mock_supabase.auth.sign_up.assert_called_once_with({
        "email": "person@example.com",
        "password": auth_form_data["password"],
    })


def test_signup_rejects_invalid_email(client, auth_form_data, mock_supabase):
    auth_form_data["email"] = "  NOT-AN-EMAIL  "

    response = client.post(SIGNUP_URL, data=auth_form_data)

    assert response.status_code == 400
    assert INVALID_EMAIL_MESSAGE.encode() in response.data
    assert b'value="not-an-email"' in response.data
    assert b'value="test-password"' not in response.data
    mock_supabase.auth.sign_up.assert_not_called()


def test_signup_rejects_empty_email(client, auth_form_data, mock_supabase):
    auth_form_data["email"] = " "

    response = client.post(SIGNUP_URL, data=auth_form_data)

    assert response.status_code == 400
    assert INVALID_EMAIL_MESSAGE.encode() in response.data
    mock_supabase.auth.sign_up.assert_not_called()
    

# TODO: Add tests for verify.html / email verification flow
    
# Login Tests
def test_login_page_loads(client):
    response = client.get(LOGIN_URL)
    
    assert response.status_code == 200
    assert b"Log In" in response.data
    assert b'data-password-toggle="password"' in response.data
    assert b">Show<" not in response.data


def test_login_with_valid_credentials_sets_session_and_redirects(
    client,
    mock_login_response,
    auth_form_data,
    mock_supabase,
    ):
    
    mock_supabase.auth.sign_in_with_password.return_value = mock_login_response
    
    response = client.post(LOGIN_URL, data=auth_form_data)
    
    assert response.status_code == 302
    assert response.headers["Location"] == PRAYER_REQUESTS_URL
    
    mock_supabase.auth.sign_in_with_password.assert_called_once_with({
        "email": auth_form_data["email"],
        "password": auth_form_data["password"],
    })
    
    with client.session_transaction() as session:
        assert session["user_id"] == mock_login_response.user.id
        assert session["email"] == mock_login_response.user.email


def test_successful_login_does_not_render_flash_banner_on_reset_password(
    client,
    mock_login_response,
    auth_form_data,
    mock_supabase,
):
    mock_supabase.auth.sign_in_with_password.return_value = mock_login_response

    login_response = client.post(LOGIN_URL, data=auth_form_data)
    assert login_response.status_code == 302
    assert login_response.headers["Location"] == PRAYER_REQUESTS_URL

    prayer_requests_response = client.get(login_response.headers["Location"])
    assert prayer_requests_response.status_code == 200

    reset_response = client.get(
        f"{RESET_PASSWORD_URL}?token_hash=recovery-token&type=recovery",
        follow_redirects=True,
    )

    assert reset_response.status_code == 200
    assert b"Reset Password" in reset_response.data
    assert b'class="flash-messages"' not in reset_response.data
    mock_supabase.auth.verify_otp.assert_not_called()

    with client.session_transaction() as flask_session:
        assert flask_session["user_id"] == mock_login_response.user.id
        assert flask_session["email"] == mock_login_response.user.email
        assert flask_session[PASSWORD_RESET_TOKEN_HASH_KEY] == "recovery-token"


def test_login_normalizes_email_before_sending_credentials(
    client,
    mock_login_response,
    auth_form_data,
    mock_supabase,
):
    auth_form_data["email"] = "  TEST@example.com  "
    mock_supabase.auth.sign_in_with_password.return_value = mock_login_response

    response = client.post(LOGIN_URL, data=auth_form_data)

    assert response.status_code == 302
    mock_supabase.auth.sign_in_with_password.assert_called_once_with({
        "email": "test@example.com",
        "password": auth_form_data["password"],
    })


def test_login_with_invalid_credentials_rerenders_login_and_does_not_set_session(
    client, 
    auth_form_data,
    mock_supabase,
    mocker,
    ):
    
    class FakeAuthApiError(Exception):
        pass
    
    mocker.patch("ipray4u.routes.auth.AuthApiError", FakeAuthApiError)
    
    mock_supabase.auth.sign_in_with_password.side_effect = FakeAuthApiError()
    
    auth_form_data["email"] = "  TEST@example.com  "

    response = client.post(LOGIN_URL, data=auth_form_data)
    
    assert response.status_code == 401
    assert b"Invalid email or password" in response.data
    assert b'value="test@example.com"' in response.data
    assert b'value="test-password"' not in response.data
    
    with client.session_transaction() as session:
        assert "user_id" not in session
        assert "email" not in session


def test_login_rejects_malformed_email_without_calling_supabase(
    client,
    auth_form_data,
    mock_supabase,
):
    auth_form_data["email"] = "  NOT-AN-EMAIL  "

    response = client.post(LOGIN_URL, data=auth_form_data)

    assert response.status_code == 401
    assert b"Invalid email or password." in response.data
    assert b'value="not-an-email"' in response.data
    assert b"value=\"test-password\"" not in response.data
    mock_supabase.auth.sign_in_with_password.assert_not_called()


def test_login_rejects_empty_email_without_calling_supabase(
    client,
    auth_form_data,
    mock_supabase,
):
    auth_form_data["email"] = " "

    response = client.post(LOGIN_URL, data=auth_form_data)

    assert response.status_code == 401
    assert b"Invalid email or password." in response.data
    assert b'value=""' in response.data
    assert b"value=\"test-password\"" not in response.data
    mock_supabase.auth.sign_in_with_password.assert_not_called()


def test_login_with_unexpected_error_redirects_to_login_and_does_not_set_session(
    client,
    auth_form_data,
    mock_supabase,
    ):
    mock_supabase.auth.sign_in_with_password.side_effect = Exception("Network error")
    
    response = client.post(LOGIN_URL, data=auth_form_data)
    
    assert response.status_code == 302
    assert response.headers["Location"] == LOGIN_URL
    
    with client.session_transaction() as session:
        assert "user_id" not in session
        assert "email" not in session


# Password Reset Tests
def test_forgot_password_page_loads(client):
    response = client.get(FORGOT_PASSWORD_URL)

    assert response.status_code == 200
    assert b"Forgot Password" in response.data
    assert b"forgot-password.js" in response.data


def test_forgot_password_script_loads(client):
    response = client.get("/static/js/forgot-password.js")

    assert response.status_code == 200


def test_reset_password_page_loads(client):
    with client.session_transaction() as flask_session:
        flask_session[PASSWORD_RESET_TOKEN_HASH_KEY] = "recovery-token"

    response = client.get(RESET_PASSWORD_URL)

    assert response.status_code == 200
    assert b"Reset Password" in response.data
    assert response.data.count(
        b'data-password-toggle="password confirm-password"'
    ) == 2
    assert b">Show<" not in response.data
    assert b"reset-password.js" in response.data
    assert b">Request a new reset link</a>" in response.data
    assert f'href="{FORGOT_PASSWORD_URL}"'.encode() in response.data


def test_forgot_password_page_preserves_stored_recovery_token(client):
    with client.session_transaction() as flask_session:
        flask_session[PASSWORD_RESET_TOKEN_HASH_KEY] = "recovery-token"

    response = client.get(FORGOT_PASSWORD_URL)

    assert response.status_code == 200
    with client.session_transaction() as flask_session:
        assert flask_session[PASSWORD_RESET_TOKEN_HASH_KEY] == "recovery-token"


def test_forgot_password_sends_reset_email(client, mock_supabase):
    with client.session_transaction() as flask_session:
        flask_session[PASSWORD_RESET_TOKEN_HASH_KEY] = "stale-token"

    response = client.post(
        FORGOT_PASSWORD_URL,
        data={"email": "  PERSON@example.com  "},
    )

    assert response.status_code == 302
    assert response.headers["Location"] == FORGOT_PASSWORD_URL
    mock_supabase.auth.reset_password_for_email.assert_called_once_with(
        "person@example.com",
        {"redirect_to": "https://test.ipray4u.example/reset-password"},
    )

    with client.session_transaction() as flask_session:
        assert PASSWORD_RESET_TOKEN_HASH_KEY not in flask_session


def test_forgot_password_rejects_invalid_email_and_preserves_value(
    client,
    mock_supabase,
):
    response = client.post(
        FORGOT_PASSWORD_URL,
        data={"email": "  BAD-EMAIL  "},
    )

    assert response.status_code == 400
    assert INVALID_EMAIL_MESSAGE.encode() in response.data
    assert b'value="bad-email"' in response.data
    mock_supabase.auth.reset_password_for_email.assert_not_called()


def test_forgot_password_rejects_empty_email(client, mock_supabase):
    response = client.post(
        FORGOT_PASSWORD_URL,
        data={"email": " "},
    )

    assert response.status_code == 400
    assert INVALID_EMAIL_MESSAGE.encode() in response.data
    mock_supabase.auth.reset_password_for_email.assert_not_called()


def test_forgot_password_success_message_mentions_spam_folder(
    client,
    mock_supabase,
):
    response = client.post(
        FORGOT_PASSWORD_URL,
        data={"email": "person@example.com"},
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert PASSWORD_RESET_SENT_MESSAGE.encode() in response.data
    assert b"spam folder" in response.data


def test_password_reset_email_rate_limit_key_hashes_normalized_email(app):
    with app.test_request_context(
        FORGOT_PASSWORD_URL,
        method="POST",
        data={"email": "  PERSON@example.com  "},
    ):
        key = get_password_reset_email_key()

    with app.test_request_context(
        FORGOT_PASSWORD_URL,
        method="POST",
        data={"email": "person@example.com"},
    ):
        normalized_key = get_password_reset_email_key()

    assert key == normalized_key
    assert "person@example.com" not in key
    assert key.startswith("password-reset-email:")


def test_auth_responses_are_not_cached(client):
    response = client.get(FORGOT_PASSWORD_URL)

    assert response.headers["Cache-Control"] == "no-store"


def test_forgot_password_does_not_reveal_account_existence(
    client,
    mock_supabase,
    caplog,
):
    successful_response = client.post(
        FORGOT_PASSWORD_URL,
        data={"email": "person@example.com"},
        follow_redirects=True,
    )

    mock_supabase.auth.reset_password_for_email.side_effect = Exception(
        "User not found"
    )

    missing_account_response = client.post(
        FORGOT_PASSWORD_URL,
        data={"email": "missing@example.com"},
        follow_redirects=True,
    )

    assert missing_account_response.status_code == 200
    assert missing_account_response.data == successful_response.data
    assert PASSWORD_RESET_SENT_MESSAGE.encode() in missing_account_response.data
    assert b"missing@example.com" not in missing_account_response.data
    assert b"User not found" not in missing_account_response.data
    assert "missing@example.com" not in caplog.text
    assert "User not found" not in caplog.text
    assert "event=password_recovery" in caplog.text
    assert "stage=send" in caplog.text
    assert "category=request_failed" in caplog.text
    assert "outcome=uncertain" in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


def test_forgot_password_is_rate_limited(mock_supabase):
    app = create_app({
        "APP_BASE_URL": "https://test.ipray4u.example",
        "TESTING": True,
        "DATABASE_URL": os.environ["TEST_DATABASE_URL"],
        "RATELIMIT_ENABLED": True,
        "RATELIMIT_STORAGE_URI": "memory://",
        "WTF_CSRF_ENABLED": False,
    })
    client = app.test_client()

    limiter.reset()

    try:
        responses = [
            client.post(
                FORGOT_PASSWORD_URL,
                data={"email": f"person-{index}@example.com"},
            )
            for index in range(6)
        ]
    finally:
        limiter.reset()

    assert all(response.status_code == 302 for response in responses[:5])
    assert responses[5].status_code == 429
    assert b"Forgot Password" in responses[5].data
    assert PASSWORD_RESET_RATE_LIMIT_MESSAGE.encode() in responses[5].data
    assert mock_supabase.auth.reset_password_for_email.call_count == 5


def test_forgot_password_is_rate_limited_by_email(mock_supabase):
    app = create_app({
        "APP_BASE_URL": "https://test.ipray4u.example",
        "TESTING": True,
        "DATABASE_URL": os.environ["TEST_DATABASE_URL"],
        "RATELIMIT_ENABLED": True,
        "RATELIMIT_STORAGE_URI": "memory://",
        "WTF_CSRF_ENABLED": False,
    })
    client = app.test_client()

    limiter.reset()

    try:
        first_response = client.post(
            FORGOT_PASSWORD_URL,
            data={"email": "  PERSON@example.com  "},
        )
        second_response = client.post(
            FORGOT_PASSWORD_URL,
            data={"email": "person@example.com"},
        )
    finally:
        limiter.reset()

    assert first_response.status_code == 302
    assert second_response.status_code == 429
    assert PASSWORD_RESET_RATE_LIMIT_MESSAGE.encode() in second_response.data
    mock_supabase.auth.reset_password_for_email.assert_called_once()


def test_reset_password_stores_recovery_token_hash(client, mock_supabase):
    with client.session_transaction() as flask_session:
        flask_session["user_id"] = "existing-user-id"
        flask_session["email"] = "existing@example.com"
        flask_session["unrelated"] = "preserved"

    response = client.get(
        f"{RESET_PASSWORD_URL}?token_hash=recovery-token&type=recovery"
    )

    assert response.status_code == 302
    assert response.headers["Location"] == RESET_PASSWORD_URL

    with client.session_transaction() as flask_session:
        assert flask_session[PASSWORD_RESET_TOKEN_HASH_KEY] == "recovery-token"
        assert flask_session["user_id"] == "existing-user-id"
        assert flask_session["email"] == "existing@example.com"
        assert flask_session["unrelated"] == "preserved"

    mock_supabase.auth.verify_otp.assert_not_called()


def test_reset_password_rejects_invalid_recovery_type(client):
    response = client.get(
        f"{RESET_PASSWORD_URL}?token_hash=recovery-token&type=invite",
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert PASSWORD_RESET_ERROR_MESSAGE.encode() in response.data


def test_reset_password_page_redirects_without_recovery_token(client):
    response = client.get(RESET_PASSWORD_URL, follow_redirects=True)

    assert response.status_code == 200
    assert b"Forgot Password" in response.data
    assert PASSWORD_RESET_ERROR_MESSAGE.encode() in response.data


def test_reset_password_missing_recovery_session_does_not_update_user(
    client,
    mock_supabase,
):
    response = client.post(
        RESET_PASSWORD_URL,
        data={
            "password": "new-password",
            "confirm-password": "new-password",
        },
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert PASSWORD_RESET_ERROR_MESSAGE.encode() in response.data
    mock_supabase.auth.verify_otp.assert_not_called()
    mock_supabase.auth.update_user.assert_not_called()


def test_reset_password_too_short_does_not_update_user(
    client,
    mock_supabase,
    mocker,
):
    with client.session_transaction() as flask_session:
        flask_session[PASSWORD_RESET_TOKEN_HASH_KEY] = "recovery-token"

    get_supabase = mocker.patch(
        "ipray4u.routes.auth.get_supabase",
        return_value=mock_supabase,
    )
    response = client.post(
        RESET_PASSWORD_URL,
        data={"password": "short", "confirm-password": "short"},
    )

    assert response.status_code == 400
    assert b"Password must be at least 8 characters" in response.data
    mock_supabase.auth.verify_otp.assert_not_called()
    mock_supabase.auth.update_user.assert_not_called()
    mock_supabase.auth.sign_out.assert_not_called()
    get_supabase.assert_not_called()
    with client.session_transaction() as flask_session:
        assert flask_session[PASSWORD_RESET_TOKEN_HASH_KEY] == "recovery-token"


def test_reset_password_preserves_eight_character_minimum(client, mock_supabase):
    with client.session_transaction() as flask_session:
        flask_session[PASSWORD_RESET_TOKEN_HASH_KEY] = "recovery-token"

    response = client.post(
        RESET_PASSWORD_URL,
        data={"password": "1234567", "confirm-password": "1234567"},
    )

    assert response.status_code == 400
    assert b"Password must be at least 8 characters" in response.data
    mock_supabase.auth.verify_otp.assert_not_called()


def test_reset_password_mismatch_does_not_update_user(
    client,
    mock_supabase,
    mocker,
):
    with client.session_transaction() as flask_session:
        flask_session[PASSWORD_RESET_TOKEN_HASH_KEY] = "recovery-token"

    get_supabase = mocker.patch(
        "ipray4u.routes.auth.get_supabase",
        return_value=mock_supabase,
    )
    response = client.post(
        RESET_PASSWORD_URL,
        data={
            "password": "new-password",
            "confirm-password": "different-password",
        },
    )

    assert response.status_code == 400
    assert b"Passwords do not match" in response.data
    mock_supabase.auth.verify_otp.assert_not_called()
    mock_supabase.auth.update_user.assert_not_called()
    mock_supabase.auth.sign_out.assert_not_called()
    get_supabase.assert_not_called()
    with client.session_transaction() as flask_session:
        assert flask_session[PASSWORD_RESET_TOKEN_HASH_KEY] == "recovery-token"


def test_reset_password_updates_user_and_redirects_to_login(client, mock_supabase):
    with client.session_transaction() as flask_session:
        flask_session[PASSWORD_RESET_TOKEN_HASH_KEY] = "recovery-token"

    mock_supabase.auth.verify_otp.return_value.session = object()

    response = client.post(
        RESET_PASSWORD_URL,
        data={
            "password": "new-password",
            "confirm-password": "new-password",
        },
    )

    assert response.status_code == 302
    assert response.headers["Location"] == LOGIN_URL
    mock_supabase.auth.verify_otp.assert_called_once_with(
        {
            "token_hash": "recovery-token",
            "type": "recovery",
        }
    )
    mock_supabase.auth.update_user.assert_called_once_with(
        {"password": "new-password"}
    )
    mock_supabase.auth.sign_out.assert_called_once_with({"scope": "local"})

    with client.session_transaction() as flask_session:
        assert PASSWORD_RESET_TOKEN_HASH_KEY not in flask_session


def test_reset_password_unknown_update_failure_has_uncertain_outcome(
    client,
    mock_supabase,
    caplog,
):
    with client.session_transaction() as flask_session:
        flask_session[PASSWORD_RESET_TOKEN_HASH_KEY] = "recovery-token"

    mock_supabase.auth.verify_otp.return_value.session = object()
    mock_supabase.auth.update_user.side_effect = Exception(
        "Sensitive Supabase update error"
    )

    response = client.post(
        RESET_PASSWORD_URL,
        data={
            "password": "new-password",
            "confirm-password": "new-password",
        },
    )

    assert response.status_code == 302
    assert response.headers["Location"] == LOGIN_URL
    follow_up = client.get(LOGIN_URL)
    assert b"confirm whether your password was updated" in follow_up.data
    assert b"Try signing in with your new password" in follow_up.data
    assert b"Sensitive Supabase update error" not in response.data
    assert "Sensitive Supabase update error" not in caplog.text
    mock_supabase.auth.sign_out.assert_called_once_with({"scope": "local"})

    with client.session_transaction() as flask_session:
        assert PASSWORD_RESET_TOKEN_HASH_KEY not in flask_session


def test_reset_password_unknown_verification_failure_is_safe(
    client,
    mock_supabase,
    caplog,
):
    with client.session_transaction() as flask_session:
        flask_session[PASSWORD_RESET_TOKEN_HASH_KEY] = "recovery-token"

    mock_supabase.auth.verify_otp.side_effect = Exception(
        "Sensitive Supabase verification error"
    )

    response = client.post(
        RESET_PASSWORD_URL,
        data={
            "password": "new-password",
            "confirm-password": "new-password",
        },
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert b"verify this password reset link" in response.data
    assert b"Sensitive Supabase verification error" not in response.data
    assert "Sensitive Supabase verification error" not in caplog.text
    mock_supabase.auth.update_user.assert_not_called()
    mock_supabase.auth.sign_out.assert_called_once_with({"scope": "local"})

    with client.session_transaction() as flask_session:
        assert PASSWORD_RESET_TOKEN_HASH_KEY not in flask_session


def _store_recovery_token(client, token="recovery-token"):
    with client.session_transaction() as flask_session:
        flask_session[PASSWORD_RESET_TOKEN_HASH_KEY] = token


def _post_password_reset(client, follow_redirects=False):
    return client.post(
        RESET_PASSWORD_URL,
        data={
            "password": "new-password",
            "confirm-password": "new-password",
        },
        follow_redirects=follow_redirects,
    )


def test_reset_password_client_initialization_failure_retains_token(
    client,
    mocker,
    caplog,
):
    sentinel = "SENTINEL-client-secret"
    _store_recovery_token(client)
    get_supabase = mocker.patch(
        "ipray4u.routes.auth.get_supabase",
        side_effect=Exception(sentinel),
    )

    response = _post_password_reset(client)

    assert response.status_code == 302
    assert response.headers["Location"] == RESET_PASSWORD_URL
    follow_up = client.get(RESET_PASSWORD_URL)
    assert PASSWORD_RESET_UNAVAILABLE_MESSAGE.encode() in follow_up.data
    assert sentinel.encode() not in follow_up.data
    assert sentinel not in caplog.text
    assert "stage=client_init" in caplog.text
    assert "category=initialization_failed" in caplog.text
    assert "exception_type=unexpected_exception" in caplog.text
    get_supabase.assert_called_once()
    with client.session_transaction() as flask_session:
        assert flask_session[PASSWORD_RESET_TOKEN_HASH_KEY] == "recovery-token"


def test_reset_password_expired_token_is_removed(client, mock_supabase, caplog):
    caplog.set_level(logging.INFO)
    _store_recovery_token(client)
    mock_supabase.auth.verify_otp.side_effect = AuthApiError(
        "SENTINEL-expired-detail", 403, "otp_expired"
    )

    response = _post_password_reset(client, follow_redirects=True)

    assert PASSWORD_RESET_ERROR_MESSAGE.encode() in response.data
    mock_supabase.auth.update_user.assert_not_called()
    mock_supabase.auth.sign_out.assert_not_called()
    assert "stage=verify" in caplog.text
    assert "category=token_rejected" in caplog.text
    assert "outcome=confirmed_rejection" in caplog.text
    assert "sdk_code=otp_expired" in caplog.text
    assert "SENTINEL-expired-detail" not in caplog.text
    event_record = next(
        record for record in caplog.records if "category=token_rejected" in record.message
    )
    assert event_record.levelno == logging.INFO
    with client.session_transaction() as flask_session:
        assert PASSWORD_RESET_TOKEN_HASH_KEY not in flask_session


@pytest.mark.parametrize(
    "error",
    [
        AuthApiError("SENTINEL-rate-code", 400, "over_request_rate_limit"),
        AuthApiError("SENTINEL-rate-status", 429, None),
    ],
    ids=["recognized-code", "status-only-429"],
)
def test_reset_password_verification_rate_limit_retains_token(
    client,
    mock_supabase,
    caplog,
    error,
):
    _store_recovery_token(client)
    mock_supabase.auth.verify_otp.side_effect = error

    response = _post_password_reset(client)

    assert response.status_code == 302
    assert response.headers["Location"] == RESET_PASSWORD_URL
    follow_up = client.get(RESET_PASSWORD_URL)
    assert PASSWORD_RESET_VERIFICATION_RATE_LIMIT_MESSAGE.encode() in follow_up.data
    mock_supabase.auth.update_user.assert_not_called()
    mock_supabase.auth.sign_out.assert_not_called()
    assert "category=rate_limited" in caplog.text
    assert "outcome=confirmed_rejection" in caplog.text
    event_record = next(
        record for record in caplog.records if "category=rate_limited" in record.message
    )
    assert event_record.levelno == logging.WARNING
    with client.session_transaction() as flask_session:
        assert flask_session[PASSWORD_RESET_TOKEN_HASH_KEY] == "recovery-token"


def test_reset_password_conflicting_rate_limit_metadata_is_conservative(
    client,
    mock_supabase,
):
    _store_recovery_token(client)
    mock_supabase.auth.verify_otp.side_effect = AuthApiError(
        "SENTINEL-conflicting-rate-detail", 429, "otp_expired"
    )

    response = _post_password_reset(client)

    assert response.status_code == 302
    assert response.headers["Location"] == FORGOT_PASSWORD_URL
    mock_supabase.auth.update_user.assert_not_called()
    with client.session_transaction() as flask_session:
        assert PASSWORD_RESET_TOKEN_HASH_KEY not in flask_session


def test_reset_password_unknown_403_is_not_called_expired(client, mock_supabase):
    _store_recovery_token(client)
    mock_supabase.auth.verify_otp.side_effect = AuthApiError(
        "SENTINEL-forbidden-detail", 403, None
    )

    response = _post_password_reset(client, follow_redirects=True)

    assert b"verify this password reset link" in response.data
    assert PASSWORD_RESET_ERROR_MESSAGE.encode() not in response.data
    mock_supabase.auth.sign_out.assert_not_called()
    mock_supabase.auth.update_user.assert_not_called()
    with client.session_transaction() as flask_session:
        assert PASSWORD_RESET_TOKEN_HASH_KEY not in flask_session


@pytest.mark.parametrize(
    "error",
    [
        AuthRetryableError("SENTINEL-retryable", 503),
        AuthUnknownError("SENTINEL-unknown", ValueError("SENTINEL-inner")),
        RuntimeError("SENTINEL-runtime"),
    ],
    ids=["retryable", "unknown", "raw"],
)
def test_reset_password_ambiguous_verification_failure_cleans_up(
    client,
    mock_supabase,
    caplog,
    error,
):
    _store_recovery_token(client, "SENTINEL-recovery-token")
    mock_supabase.auth.verify_otp.side_effect = error

    response = _post_password_reset(client, follow_redirects=True)

    assert b"verify this password reset link" in response.data
    mock_supabase.auth.update_user.assert_not_called()
    mock_supabase.auth.sign_out.assert_called_once_with({"scope": "local"})
    assert "SENTINEL" not in caplog.text
    assert "category=verification_failed" in caplog.text
    assert "outcome=uncertain" in caplog.text
    assert b"SENTINEL" not in response.data
    with client.session_transaction() as flask_session:
        assert PASSWORD_RESET_TOKEN_HASH_KEY not in flask_session


@pytest.mark.parametrize(
    "verification_response",
    [None, object()],
    ids=["none-response", "missing-session-attribute"],
)
def test_reset_password_malformed_verification_response_cleans_up(
    client,
    mock_supabase,
    verification_response,
):
    _store_recovery_token(client)
    mock_supabase.auth.verify_otp.return_value = verification_response

    response = _post_password_reset(client)

    assert response.status_code == 302
    assert response.headers["Location"] == FORGOT_PASSWORD_URL
    mock_supabase.auth.update_user.assert_not_called()
    mock_supabase.auth.sign_out.assert_called_once_with({"scope": "local"})
    with client.session_transaction() as flask_session:
        assert PASSWORD_RESET_TOKEN_HASH_KEY not in flask_session


def test_reset_password_missing_verified_session_cleans_up(
    client,
    mock_supabase,
    caplog,
):
    _store_recovery_token(client)
    mock_supabase.auth.verify_otp.return_value.session = None

    response = _post_password_reset(client, follow_redirects=True)

    assert b"verify this password reset link" in response.data
    mock_supabase.auth.update_user.assert_not_called()
    mock_supabase.auth.sign_out.assert_called_once_with({"scope": "local"})
    assert "stage=verify" in caplog.text
    assert "category=session_missing" in caplog.text
    event_record = next(
        record for record in caplog.records if "category=session_missing" in record.message
    )
    assert event_record.levelno == logging.ERROR


def test_reset_password_malformed_verification_response_does_not_expose_error(
    client,
    mock_supabase,
    caplog,
):
    class MalformedResponse:
        @property
        def session(self):
            raise ValueError("SENTINEL-malformed-response-secret")

    _store_recovery_token(client, "SENTINEL-recovery-token")
    mock_supabase.auth.verify_otp.return_value = MalformedResponse()

    response = _post_password_reset(client, follow_redirects=True)

    assert b"verify this password reset link" in response.data
    assert b"SENTINEL" not in response.data
    assert "SENTINEL" not in caplog.text
    assert "category=malformed_response" in caplog.text
    assert "outcome=uncertain" in caplog.text
    mock_supabase.auth.update_user.assert_not_called()
    mock_supabase.auth.sign_out.assert_called_once_with({"scope": "local"})


@pytest.mark.parametrize(
    ("error", "message", "category"),
    [
        (
            AuthWeakPasswordError("SENTINEL-weak", 422, ["length"]),
            PASSWORD_RESET_WEAK_PASSWORD_MESSAGE,
            "policy_rejected",
        ),
        (
            AuthApiError("SENTINEL-weak", 422, "weak_password"),
            PASSWORD_RESET_WEAK_PASSWORD_MESSAGE,
            "policy_rejected",
        ),
        (
            AuthApiError("SENTINEL-same", 422, "same_password"),
            PASSWORD_RESET_SAME_PASSWORD_MESSAGE,
            "policy_rejected",
        ),
        (
            AuthSessionMissingError(),
            PASSWORD_RESET_UPDATE_REJECTED_MESSAGE,
            "session_missing",
        ),
    ],
    ids=["weak-class", "weak-code", "same-password", "missing-session"],
)
def test_reset_password_confirmed_update_rejection_requests_new_link(
    client,
    mock_supabase,
    caplog,
    error,
    message,
    category,
):
    _store_recovery_token(client)
    mock_supabase.auth.verify_otp.return_value.session = object()
    mock_supabase.auth.update_user.side_effect = error

    response = _post_password_reset(client)

    assert response.status_code == 302
    assert response.headers["Location"] == FORGOT_PASSWORD_URL
    follow_up = client.get(FORGOT_PASSWORD_URL)
    assert message.encode() in follow_up.data
    assert b"SENTINEL" not in follow_up.data
    assert "SENTINEL" not in caplog.text
    assert f"category={category}" in caplog.text
    assert "outcome=confirmed_rejection" in caplog.text
    event_record = next(
        record for record in caplog.records if f"category={category}" in record.message
    )
    assert event_record.levelno == logging.WARNING
    mock_supabase.auth.verify_otp.assert_called_once()
    mock_supabase.auth.update_user.assert_called_once()
    mock_supabase.auth.sign_out.assert_called_once_with({"scope": "local"})
    with client.session_transaction() as flask_session:
        assert PASSWORD_RESET_TOKEN_HASH_KEY not in flask_session


@pytest.mark.parametrize(
    "error",
    [
        AuthApiError("SENTINEL-unrecognized", 422, "validation_failed"),
        AuthApiError("SENTINEL-server", 500, "unexpected_failure"),
        AuthRetryableError("SENTINEL-gateway", 503),
        AuthUnknownError("SENTINEL-parse", ValueError("SENTINEL-body")),
        AuthApiError("SENTINEL-conflict", 500, "weak_password"),
        AuthApiError("SENTINEL-none-status", None, "weak_password"),
        AuthApiError("SENTINEL-string-status", "500", "same_password"),
    ],
    ids=[
        "unrecognized-api",
        "server-5xx",
        "retryable-5xx",
        "parse",
        "conflicting-5xx-and-rejection-code",
        "missing-status-and-rejection-code",
        "nonnumeric-status-and-rejection-code",
    ],
)
def test_reset_password_uncertain_update_errors_go_to_login(
    client,
    mock_supabase,
    caplog,
    error,
):
    _store_recovery_token(client, "SENTINEL-recovery-token")
    mock_supabase.auth.verify_otp.return_value.session = object()
    mock_supabase.auth.update_user.side_effect = error

    response = _post_password_reset(client)

    assert response.status_code == 302
    assert response.headers["Location"] == LOGIN_URL
    follow_up = client.get(LOGIN_URL)
    assert b"confirm whether your password was updated" in follow_up.data
    assert b"Try signing in with your new password" in follow_up.data
    assert b"SENTINEL" not in follow_up.data
    assert "SENTINEL" not in caplog.text
    assert "category=update_uncertain" in caplog.text
    assert "outcome=uncertain" in caplog.text
    event_record = next(
        record for record in caplog.records if "category=update_uncertain" in record.message
    )
    assert event_record.levelno == logging.ERROR
    mock_supabase.auth.sign_out.assert_called_once_with({"scope": "local"})
    mock_supabase.auth.verify_otp.assert_called_once()
    mock_supabase.auth.update_user.assert_called_once()
    with client.session_transaction() as flask_session:
        assert PASSWORD_RESET_TOKEN_HASH_KEY not in flask_session


def test_reset_password_mutation_then_response_failure_is_uncertain(
    client,
    mock_supabase,
    caplog,
):
    _store_recovery_token(client, "SENTINEL-recovery-token")
    mock_supabase.auth.verify_otp.return_value.session = object()
    mutation = {"completed": False}

    def mutate_then_fail(_attributes):
        mutation["completed"] = True
        raise AuthUnknownError(
            "SENTINEL-response-parsing-failed",
            ValueError("SENTINEL-bad-response"),
        )

    mock_supabase.auth.update_user.side_effect = mutate_then_fail

    response = _post_password_reset(client)

    assert mutation["completed"] is True
    assert response.headers["Location"] == LOGIN_URL
    follow_up = client.get(LOGIN_URL)
    assert b"confirm whether your password was updated" in follow_up.data
    assert b"Try signing in with your new password" in follow_up.data
    assert b"SENTINEL" not in follow_up.data
    assert "SENTINEL" not in caplog.text
    mock_supabase.auth.verify_otp.assert_called_once()
    mock_supabase.auth.update_user.assert_called_once()
    mock_supabase.auth.sign_out.assert_called_once_with({"scope": "local"})
    with client.session_transaction() as flask_session:
        assert PASSWORD_RESET_TOKEN_HASH_KEY not in flask_session


def test_reset_password_ambiguous_verification_cleanup_failure_preserves_result(
    client,
    mock_supabase,
    caplog,
):
    _store_recovery_token(client, "SENTINEL-recovery-token")
    mock_supabase.auth.verify_otp.side_effect = AuthUnknownError(
        "SENTINEL-verification-detail",
        ValueError("SENTINEL-response-detail"),
    )
    mock_supabase.auth.sign_out.side_effect = Exception("SENTINEL-cleanup-detail")

    response = _post_password_reset(client)

    assert response.status_code == 302
    assert response.headers["Location"] == FORGOT_PASSWORD_URL
    follow_up = client.get(FORGOT_PASSWORD_URL)
    assert b"verify this password reset link" in follow_up.data
    assert b"SENTINEL" not in follow_up.data
    assert "SENTINEL" not in caplog.text
    mock_supabase.auth.update_user.assert_not_called()
    mock_supabase.auth.sign_out.assert_called_once_with({"scope": "local"})
    with client.session_transaction() as flask_session:
        assert PASSWORD_RESET_TOKEN_HASH_KEY not in flask_session


def test_reset_password_cleanup_preserves_unrelated_flask_session_keys(
    client,
    mock_supabase,
):
    with client.session_transaction() as flask_session:
        flask_session[PASSWORD_RESET_TOKEN_HASH_KEY] = "recovery-token"
        flask_session["user_id"] = "existing-user"
        flask_session["email"] = "existing@example.com"
    mock_supabase.auth.verify_otp.return_value.session = object()

    response = _post_password_reset(client)

    assert response.headers["Location"] == LOGIN_URL
    with client.session_transaction() as flask_session:
        assert PASSWORD_RESET_TOKEN_HASH_KEY not in flask_session
        assert flask_session["user_id"] == "existing-user"
        assert flask_session["email"] == "existing@example.com"


@pytest.mark.parametrize(
    ("update_error", "expected_location", "expected_message"),
    [
        (None, LOGIN_URL, b"Password updated. You can now log in."),
        (
            AuthApiError("weak", 422, "weak_password"),
            FORGOT_PASSWORD_URL,
            PASSWORD_RESET_WEAK_PASSWORD_MESSAGE.encode(),
        ),
        (
            AuthApiError("server", 500, "unexpected_failure"),
            LOGIN_URL,
            PASSWORD_RESET_UPDATE_UNCERTAIN_MESSAGE.encode(),
        ),
    ],
    ids=["success", "confirmed-rejection", "uncertain"],
)
def test_reset_password_cleanup_failure_preserves_primary_outcome(
    client,
    mock_supabase,
    caplog,
    update_error,
    expected_location,
    expected_message,
):
    _store_recovery_token(client)
    mock_supabase.auth.verify_otp.return_value.session = object()
    if update_error:
        mock_supabase.auth.update_user.side_effect = update_error
    mock_supabase.auth.sign_out.side_effect = Exception("SENTINEL-cleanup-secret")

    response = _post_password_reset(client)

    assert response.status_code == 302
    assert response.headers["Location"] == expected_location
    follow_up = client.get(expected_location)
    if expected_message == PASSWORD_RESET_UPDATE_UNCERTAIN_MESSAGE.encode():
        assert b"confirm whether your password was updated" in follow_up.data
        assert b"Try signing in with your new password" in follow_up.data
    else:
        assert expected_message in follow_up.data
    assert "SENTINEL-cleanup-secret" not in caplog.text
    assert b"SENTINEL-cleanup-secret" not in follow_up.data
    assert "stage=cleanup" in caplog.text
    assert "category=cleanup_failed" in caplog.text


def test_auth_dependency_loggers_are_not_below_warning(app):
    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING
    assert logging.getLogger("httpcore").getEffectiveLevel() >= logging.WARNING


@pytest.mark.parametrize(
    ("root_level", "existing_level", "expected_level"),
    [
        (logging.DEBUG, logging.NOTSET, logging.WARNING),
        (logging.INFO, logging.NOTSET, logging.WARNING),
        (logging.WARNING, logging.NOTSET, logging.WARNING),
        (logging.DEBUG, logging.ERROR, logging.ERROR),
    ],
)
def test_auth_dependency_loggers_have_explicit_sticky_minimum(
    root_level,
    existing_level,
    expected_level,
):
    from ipray4u import _limit_auth_dependency_logging

    root_logger = logging.getLogger()
    dependency_loggers = [logging.getLogger("httpx"), logging.getLogger("httpcore")]
    original_root_level = root_logger.level
    original_levels = [logger.level for logger in dependency_loggers]

    try:
        root_logger.setLevel(root_level)
        for logger in dependency_loggers:
            logger.setLevel(existing_level)

        _limit_auth_dependency_logging()

        for logger in dependency_loggers:
            assert logger.level == expected_level
        root_logger.setLevel(logging.DEBUG)
        for logger in dependency_loggers:
            assert logger.getEffectiveLevel() == expected_level
    finally:
        root_logger.setLevel(original_root_level)
        for logger, original_level in zip(dependency_loggers, original_levels):
            logger.setLevel(original_level)


def test_password_reset_logger_failure_preserves_uncertain_update_outcome(
    app,
    client,
    mock_supabase,
    mocker,
):
    _store_recovery_token(client)
    mock_supabase.auth.verify_otp.return_value.session = object()
    mock_supabase.auth.update_user.side_effect = AuthUnknownError(
        "SENTINEL-update-secret",
        ValueError("SENTINEL-response-secret"),
    )
    mocker.patch.object(
        app.logger,
        "log",
        side_effect=RuntimeError("SENTINEL-logger-secret"),
    )

    response = _post_password_reset(client)

    assert response.status_code == 302
    assert response.headers["Location"] == LOGIN_URL
    follow_up = client.get(LOGIN_URL)
    assert b"confirm whether your password was updated" in follow_up.data
    mock_supabase.auth.verify_otp.assert_called_once()
    mock_supabase.auth.update_user.assert_called_once()
    mock_supabase.auth.sign_out.assert_called_once_with({"scope": "local"})
    with client.session_transaction() as flask_session:
        assert PASSWORD_RESET_TOKEN_HASH_KEY not in flask_session

# Logout Tests
def test_logout_clears_session_and_redirects_to_login(auth_client):
    response = auth_client.post(LOGOUT_URL)
    assert response.status_code == 302
    assert response.headers["Location"] == LOGIN_URL
    
    with auth_client.session_transaction() as session:
        assert "user_id" not in session
        assert "email" not in session
        

def test_logout_makes_protected_page_inaccessible(auth_client):
    response = auth_client.get(PRAYER_REQUESTS_URL)

    assert response.status_code == 200

    auth_client.post(LOGOUT_URL)

    response = auth_client.get(PRAYER_REQUESTS_URL)

    assert response.status_code == 302
    assert response.headers["Location"] == LOGIN_URL


def test_logout_get_method_not_allowed(auth_client):
    response = auth_client.get(LOGOUT_URL)
    
    assert response.status_code == 405
    
# TODO: Add CSRF Tests
