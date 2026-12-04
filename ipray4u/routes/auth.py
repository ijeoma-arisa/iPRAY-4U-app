import hashlib
import logging
import re

from flask import (
    Blueprint, 
    render_template, 
    request, 
    flash,
    redirect,
    url_for,
    current_app,
    session,
)
from supabase_auth.errors import (
    AuthApiError,
    AuthRetryableError,
    AuthSessionMissingError,
    AuthUnknownError,
    AuthWeakPasswordError,
)
from ipray4u import limiter
from ipray4u.supabase_client import get_supabase
from ipray4u.db.profiles import ensure_profile_exists
from ipray4u.utils.password_recovery_logging import log_password_recovery_event

MIN_PASSWORD_LENGTH = 8
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
INVALID_EMAIL_MESSAGE = "Enter a valid email address."
PASSWORD_RESET_SENT_MESSAGE = (
    "If an account exists for that email, a password reset link has been sent. "
    "Please check your inbox and spam folder."
)
PASSWORD_RESET_RATE_LIMIT_MESSAGE = (
    "Too many password reset requests. Please wait before trying again."
)
PASSWORD_RESET_ERROR_MESSAGE = (
    "This password reset link is invalid, has expired, or has already been used. "
    "Please request a new reset link."
)
PASSWORD_RESET_UNAVAILABLE_MESSAGE = (
    "Password reset is temporarily unavailable. Please try again."
)
PASSWORD_RESET_VERIFICATION_RATE_LIMIT_MESSAGE = (
    "Too many password reset attempts. Please wait before trying again."
)
PASSWORD_RESET_VERIFICATION_FAILED_MESSAGE = (
    "We couldn't verify this password reset link. "
    "Please request a new reset link."
)
PASSWORD_RESET_WEAK_PASSWORD_MESSAGE = (
    "That password does not meet the password requirements. "
    "Please request a new reset link and choose a different password."
)
PASSWORD_RESET_SAME_PASSWORD_MESSAGE = (
    "Your new password must be different from your current password. "
    "Please request a new reset link."
)
PASSWORD_RESET_UPDATE_REJECTED_MESSAGE = (
    "Your password could not be updated. Please request a new reset link."
)
PASSWORD_RESET_UPDATE_UNCERTAIN_MESSAGE = (
    "We couldn't confirm whether your password was updated. "
    "Try signing in with your new password. If that doesn't work, "
    "request a new reset link."
)
PASSWORD_RESET_TOKEN_HASH_KEY = "password_reset_token_hash"

CONFIRMED_PASSWORD_REJECTION_CODES = frozenset({
    "same_password",
    "weak_password",
})

auth_blueprint = Blueprint("auth", __name__)


def _get_error_status(error: Exception) -> int | None:
    status = getattr(error, "status", None)
    return status if isinstance(status, int) else None


def _is_verification_rate_limit(error: Exception) -> bool:
    if not isinstance(error, AuthApiError):
        return False

    status = _get_error_status(error)
    if status is not None and status >= 500:
        return False
    if error.code == "over_request_rate_limit":
        return True

    return status == 429 and error.code is None


def _is_confirmed_password_rejection(error: Exception) -> bool:
    if isinstance(error, AuthSessionMissingError):
        return True

    status = _get_error_status(error)
    if status is None or status >= 500:
        return False

    if isinstance(error, AuthWeakPasswordError):
        return True

    return (
        isinstance(error, AuthApiError)
        and error.code in CONFIRMED_PASSWORD_REJECTION_CODES
    )


def _password_rejection_message(error: Exception) -> str:
    code = getattr(error, "code", None)
    if isinstance(error, AuthWeakPasswordError) or code == "weak_password":
        return PASSWORD_RESET_WEAK_PASSWORD_MESSAGE
    if code == "same_password":
        return PASSWORD_RESET_SAME_PASSWORD_MESSAGE
    return PASSWORD_RESET_UPDATE_REJECTED_MESSAGE


def _clear_recovery_session(supabase) -> None:
    try:
        supabase.auth.sign_out({"scope": "local"})
    except Exception as error:
        log_password_recovery_event(
            current_app.logger,
            level=logging.WARNING,
            stage="cleanup",
            category="cleanup_failed",
            outcome="not_applicable",
            error=error,
        )

def normalize_email(value: str) -> str:
    return value.strip().casefold()

def is_valid_email(email: str) -> bool:
    return bool(EMAIL_PATTERN.fullmatch(email))

def get_password_reset_email_key() -> str:
    email = normalize_email(request.form.get("email", ""))
    email_hash = hashlib.sha256(email.encode("utf-8")).hexdigest()
    return f"password-reset-email:{email_hash}"

@auth_blueprint.after_request
def prevent_auth_response_caching(response):
    response.headers["Cache-Control"] = "no-store"
    return response

@auth_blueprint.get("/verify")
def verify_page():
    return render_template("verify.html")

@auth_blueprint.get("/signup")
def signup_page():
    return render_template("signup.html")

@auth_blueprint.post("/signup")
def signup_user():   
    email = normalize_email(request.form.get("email", ""))
    password = request.form.get("password", "")
    confirm_password = request.form.get("confirm-password", "")

    if not is_valid_email(email):
        flash(INVALID_EMAIL_MESSAGE, "error")
        return render_template("signup.html", email=email), 400
    
    if not password or len(password) < MIN_PASSWORD_LENGTH:
        flash(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.", "error")
        return render_template("signup.html", email=email), 400
    
    if password != confirm_password:
        flash("Passwords do not match.", "error")
        return render_template("signup.html", email=email), 400

    supabase = get_supabase()
    supabase.auth.sign_up(
        {
            "email": email,
            "password": password,
        }
    )
    
    flash("Account created. Check your email to verify your account.", "info")
    
    return redirect(url_for("auth.verify_page"))
        
@auth_blueprint.get("/login")
def login_page():
    return render_template("login.html")

@auth_blueprint.get("/forgot-password")
def forgot_password_page():
    return render_template("forgot-password.html")

@auth_blueprint.post("/forgot-password")
@limiter.limit("5 per hour", error_message=PASSWORD_RESET_RATE_LIMIT_MESSAGE)
@limiter.limit(
    "1 per minute",
    key_func=get_password_reset_email_key,
    error_message=PASSWORD_RESET_RATE_LIMIT_MESSAGE,
    deduct_when=lambda response: response.status_code < 400,
)
def forgot_password():
    email = normalize_email(request.form.get("email", ""))

    if not is_valid_email(email):
        flash(INVALID_EMAIL_MESSAGE, "error")
        return render_template("forgot-password.html", email=email), 400

    session.pop(PASSWORD_RESET_TOKEN_HASH_KEY, None)
    reset_url = (
        f"{current_app.config['APP_BASE_URL'].rstrip('/')}"
        f"{url_for('auth.reset_password_page')}"
    )

    try:
        get_supabase().auth.reset_password_for_email(
            email,
            {"redirect_to": reset_url},
        )
    except Exception as error:
        # The response must remain identical so it cannot reveal account existence.
        log_password_recovery_event(
            current_app.logger,
            level=logging.ERROR,
            stage="send",
            category="request_failed",
            outcome="uncertain",
            error=error,
        )

    flash(PASSWORD_RESET_SENT_MESSAGE, "success")
    return redirect(url_for("auth.forgot_password_page"))

#TODO: Improve password recovery UX:
# Verify recovery tokens before displaying the reset-password form
# so expired, reused, or invalid links redirect immediately to Forgot Password page
# instead of allowing password entry only to reject it afterwards.
 
@auth_blueprint.get("/reset-password")
def reset_password_page():
    token_hash = request.args.get("token_hash", "").strip()
    recovery_type = request.args.get("type", "").strip()

    if token_hash or recovery_type:
        if not token_hash or recovery_type != "recovery":
            session.pop(PASSWORD_RESET_TOKEN_HASH_KEY, None)
            flash(PASSWORD_RESET_ERROR_MESSAGE, "error")
            return redirect(url_for("auth.forgot_password_page"))

        session[PASSWORD_RESET_TOKEN_HASH_KEY] = token_hash
        return redirect(url_for("auth.reset_password_page"))

    if not session.get(PASSWORD_RESET_TOKEN_HASH_KEY):
        flash(PASSWORD_RESET_ERROR_MESSAGE, "error")
        return redirect(url_for("auth.forgot_password_page"))

    return render_template("reset-password.html")

@auth_blueprint.post("/reset-password")
def reset_password():
    password = request.form.get("password", "")
    confirm_password = request.form.get("confirm-password", "")
    token_hash = session.get(PASSWORD_RESET_TOKEN_HASH_KEY)

    if not password or len(password) < MIN_PASSWORD_LENGTH:
        flash(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.", "error")
        return render_template("reset-password.html"), 400

    if password != confirm_password:
        flash("Passwords do not match.", "error")
        return render_template("reset-password.html"), 400

    if not token_hash:
        flash(PASSWORD_RESET_ERROR_MESSAGE, "error")
        return redirect(url_for("auth.forgot_password_page"))

    try:
        supabase = get_supabase()
    except Exception as error:
        log_password_recovery_event(
            current_app.logger,
            level=logging.ERROR,
            stage="client_init",
            category="initialization_failed",
            outcome="not_applicable",
            error=error,
        )
        flash(PASSWORD_RESET_UNAVAILABLE_MESSAGE, "error")
        return redirect(url_for("auth.reset_password_page"))

    try:
        response = supabase.auth.verify_otp(
            {
                "token_hash": token_hash,
                "type": "recovery",
            }
        )
    except Exception as error:
        if _is_verification_rate_limit(error):
            # Supabase documents 429 as a rate-limit rejection, but does not
            # document the server's token-consumption ordering. Retain the
            # token for a later manual attempt without guaranteeing reusability.
            log_password_recovery_event(
                current_app.logger,
                level=logging.WARNING,
                stage="verify",
                category="rate_limited",
                outcome="confirmed_rejection",
                error=error,
            )
            flash(PASSWORD_RESET_VERIFICATION_RATE_LIMIT_MESSAGE, "error")
            return redirect(url_for("auth.reset_password_page"))

        # Transport, parsing, callback, and unknown failures can happen after
        # Supabase consumes the OTP or establishes the in-memory session.
        session.pop(PASSWORD_RESET_TOKEN_HASH_KEY, None)
        if isinstance(error, AuthApiError) and error.code == "otp_expired":
            log_password_recovery_event(
                current_app.logger,
                level=logging.INFO,
                stage="verify",
                category="token_rejected",
                outcome="confirmed_rejection",
                error=error,
            )
            flash(PASSWORD_RESET_ERROR_MESSAGE, "error")
        else:
            if isinstance(error, (AuthRetryableError, AuthUnknownError)) or not isinstance(
                error, AuthApiError
            ):
                _clear_recovery_session(supabase)
            log_password_recovery_event(
                current_app.logger,
                level=logging.ERROR,
                stage="verify",
                category="verification_failed",
                outcome="uncertain",
                error=error,
            )
            flash(PASSWORD_RESET_VERIFICATION_FAILED_MESSAGE, "error")
        return redirect(url_for("auth.forgot_password_page"))

    try:
        recovery_session = response.session
    except Exception as error:
        session.pop(PASSWORD_RESET_TOKEN_HASH_KEY, None)
        _clear_recovery_session(supabase)
        log_password_recovery_event(
            current_app.logger,
            level=logging.ERROR,
            stage="verify",
            category="malformed_response",
            outcome="uncertain",
            error=error,
        )
        flash(PASSWORD_RESET_VERIFICATION_FAILED_MESSAGE, "error")
        return redirect(url_for("auth.forgot_password_page"))

    if not recovery_session:
        session.pop(PASSWORD_RESET_TOKEN_HASH_KEY, None)
        _clear_recovery_session(supabase)
        log_password_recovery_event(
            current_app.logger,
            level=logging.ERROR,
            stage="verify",
            category="session_missing",
            outcome="uncertain",
        )
        flash(PASSWORD_RESET_VERIFICATION_FAILED_MESSAGE, "error")
        return redirect(url_for("auth.forgot_password_page"))

    # Verification is one-time. From this point forward the Flask token must
    # never be offered for resubmission, regardless of the update outcome.
    session.pop(PASSWORD_RESET_TOKEN_HASH_KEY, None)
    try:
        supabase.auth.update_user({"password": password})
    except Exception as error:
        if _is_confirmed_password_rejection(error):
            category = (
                "session_missing"
                if isinstance(error, AuthSessionMissingError)
                else "policy_rejected"
            )
            log_password_recovery_event(
                current_app.logger,
                level=logging.WARNING,
                stage="update",
                category=category,
                outcome="confirmed_rejection",
                error=error,
            )
            flash(_password_rejection_message(error), "error")
            destination = "auth.forgot_password_page"
        else:
            # Unrecognized API errors, 5xx responses, timeouts, transport
            # errors, and response-processing failures are outcome-uncertain.
            log_password_recovery_event(
                current_app.logger,
                level=logging.ERROR,
                stage="update",
                category="update_uncertain",
                outcome="uncertain",
                error=error,
            )
            flash(PASSWORD_RESET_UPDATE_UNCERTAIN_MESSAGE, "error")
            destination = "auth.login_page"

        _clear_recovery_session(supabase)
        return redirect(url_for(destination))

    _clear_recovery_session(supabase)

    flash("Password updated. You can now log in.", "success")
    return redirect(url_for("auth.login_page"))

@auth_blueprint.post("/login")
def login_user():
    supabase = get_supabase()
    email = normalize_email(request.form.get("email", ""))

    if not is_valid_email(email):
        flash("Invalid email or password.", "error")
        return render_template("login.html", email=email), 401
    
    try:
        response = supabase.auth.sign_in_with_password(
            {
                "email": email,
                "password": request.form.get("password"),
            }
        )
        
        user_id = response.user.id
        email = response.user.email
        
        ensure_profile_exists(user_id)
        
        session["user_id"] = user_id
        session["email"] = email
        
        flash("Welcome back!", "success")
        return redirect(url_for("pages.prayer_requests_page"))
        
    except AuthApiError:
        flash("Invalid email or password.", "error")
        return render_template("login.html", email=email), 401
    
    except Exception:
        current_app.logger.exception("Unexpected error during login")
        flash("Something went wrong. Please try again.", "error")
        return redirect(url_for("auth.login_page"))

@auth_blueprint.post("/logout")
def logout_user():
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("auth.login_page"))
