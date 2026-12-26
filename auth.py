"""Authentication blueprint, validation, CSRF protection, and role guards.

Supports two roles: 'user' and 'admin'.
Public signup always assigns the 'user' role and ignores any tampered role input.
"""

from __future__ import annotations

import hmac
import logging
import re
import secrets
from functools import wraps
from typing import Any, Callable
from urllib.parse import urlparse

from flask import (
    Blueprint,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    render_template_string,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from database import DuplicateEmailError, create_user, get_user_by_email, get_user_by_id
from supabase_config import SupabaseConnectionError, SupabaseNotConfiguredError
from supabase_service import (
    DuplicateProfileError,
    SupabaseValidationError,
    create_user_profile,
)

logger = logging.getLogger(__name__)
auth_bp = Blueprint("auth", __name__)

EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_ALLOWED_REGEX = re.compile(r"^[0-9+\-\s()]+$")
MIN_PASSWORD_LENGTH = 8


# ---------------------------------------------------------------------------
# CSRF & Redirect Security Helpers
# ---------------------------------------------------------------------------
def get_csrf_token() -> str:
    """Return a per-session CSRF token, creating one if absent."""
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def validate_csrf() -> bool:
    """Validate the submitted CSRF token against the session token."""
    expected = session.get("_csrf_token")
    submitted = request.form.get("csrf_token", "")
    if not expected or not submitted:
        return False
    return hmac.compare_digest(expected, submitted)


def is_safe_redirect_url(target: str | None) -> bool:
    """Allow redirects strictly to local relative paths (prevents open redirects)."""
    if not target:
        return False
    if target.startswith("//") or "\\" in target:
        return False
    parsed = urlparse(target)
    return parsed.scheme == "" and parsed.netloc == "" and target.startswith("/")


# ---------------------------------------------------------------------------
# Session User Resolution & Authorization Decorators
# ---------------------------------------------------------------------------
def load_current_user() -> dict[str, Any] | None:
    """Resolve the active authenticated user from the database.

    Always verifies the authoritative role from the database and clears the
    session if the cached session role does not match (prevents stale or
    tampered role reuse).
    """
    if hasattr(g, "_current_user"):
        return g._current_user

    user_id = session.get("user_id")
    if user_id is None:
        g._current_user = None
        return None

    user = get_user_by_id(current_app.config["DATABASE"], user_id)
    if user is None:
        session.clear()
        g._current_user = None
        return None

    session_role = session.get("user_role")
    if session_role is not None and session_role != user.get("role"):
        session.clear()
        g._current_user = None
        return None

    g._current_user = user
    return user


def _render_forbidden() -> tuple[str, int]:
    """Render a clean editorial 403 Access Denied view."""
    template = """
    {% extends "base.html" %}
    {% block title %}Access Denied — ELVARA{% endblock %}
    {% block content %}
    <section class="not-found">
      <div class="container not-found__inner">
        <p class="eyebrow"><span class="eyebrow__rule" aria-hidden="true"></span>Error 403 &middot; Restricted</p>
        <h1 class="not-found__title">Administrator access is required.</h1>
        <p class="not-found__body">
          Your account does not have permission to view this page. Only authorized
          ELVARA administrators can open the admin dashboard.
        </p>
        <div class="hero__actions">
          <a href="{{ url_for('dashboard') }}" class="btn btn--primary">Go to My Dashboard</a>
          <a href="{{ url_for('home') }}" class="btn btn--soft">Back to Home</a>
        </div>
      </div>
    </section>
    {% endblock %}
    """
    return render_template_string(template), 403


def login_required(view: Callable[..., Any]) -> Callable[..., Any]:
    """Require an authenticated session before accessing the wrapped view."""

    @wraps(view)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        if load_current_user() is None:
            flash("Please log in to access that page.", "warning")
            return redirect(url_for("auth.login", next=request.path))
        return view(*args, **kwargs)

    return wrapped


def student_required(view: Callable[..., Any]) -> Callable[..., Any]:
    """Require an authenticated standard (student/household) account.

    Administrators are redirected to the Admin Console so student submission,
    OCR, and My Requests tools stay strictly separated from admin operations.
    """

    @wraps(view)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        user = load_current_user()
        if user is None:
            flash("Please log in to access that page.", "warning")
            return redirect(url_for("auth.login", next=request.path))
        if user.get("role") == "admin":
            flash("Student submission tools are restricted to student accounts.", "info")
            return redirect(url_for("admin_dashboard"))
        return view(*args, **kwargs)

    return wrapped


def admin_required(view: Callable[..., Any]) -> Callable[..., Any]:
    """Require an authenticated administrator session."""

    @wraps(view)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        user = load_current_user()
        if user is None:
            flash("Please log in with an administrator account to continue.", "warning")
            return redirect(url_for("auth.admin_login", next=request.path))
        if user.get("role") != "admin":
            return _render_forbidden()
        return view(*args, **kwargs)

    return wrapped


# ---------------------------------------------------------------------------
# Form Validation
# ---------------------------------------------------------------------------
def validate_password_strength(password: str) -> str | None:
    """Return an error string if password is too weak, else None."""
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters long."
    if not any(ch.isalpha() for ch in password):
        return "Password must include at least one letter."
    if not any(ch.isdigit() for ch in password):
        return "Password must include at least one number."
    return None


def validate_signup_form(form: dict[str, str]) -> list[str]:
    """Validate all registration inputs on the server side."""
    errors: list[str] = []

    full_name = form.get("full_name", "").strip()
    email = form.get("email", "").strip().lower()
    phone = form.get("phone", "").strip()
    password = form.get("password", "")
    confirm_password = form.get("confirm_password", "")

    if not full_name:
        errors.append("Full name is required.")
    elif len(full_name) < 2:
        errors.append("Full name must be at least 2 characters long.")

    if not email:
        errors.append("Email address is required.")
    elif not EMAIL_REGEX.match(email):
        errors.append("Please enter a valid email address.")

    digits_only = re.sub(r"\D", "", phone)
    if not phone:
        errors.append("Phone number is required.")
    elif not PHONE_ALLOWED_REGEX.match(phone) or len(digits_only) < 10 or len(digits_only) > 15:
        errors.append("Please enter a valid phone number (10 to 15 digits).")

    if not password:
        errors.append("Password is required.")
    else:
        pw_error = validate_password_strength(password)
        if pw_error:
            errors.append(pw_error)

    if not confirm_password:
        errors.append("Please confirm your password.")
    elif password and password != confirm_password:
        errors.append("Password and confirm password do not match.")

    return errors


# ---------------------------------------------------------------------------
# Routes: Signup, Login, Logout
# ---------------------------------------------------------------------------
@auth_bp.route("/signup", methods=["GET", "POST"])
def signup() -> Any:
    """Display and process the user registration form."""
    current = load_current_user()
    if current is not None:
        return redirect(url_for("admin_dashboard" if current.get("role") == "admin" else "dashboard"))

    form_data = {"full_name": "", "email": "", "phone": ""}
    errors: list[str] = []

    if request.method == "POST":
        if not validate_csrf():
            errors.append("Your session expired. Please submit the form again.")
            return render_template("auth/signup.html", errors=errors, form_data=form_data), 400

        form_data = {
            "full_name": request.form.get("full_name", "").strip(),
            "email": request.form.get("email", "").strip().lower(),
            "phone": request.form.get("phone", "").strip(),
        }
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        errors = validate_signup_form(
            {
                **form_data,
                "password": password,
                "confirm_password": confirm_password,
            }
        )

        db_path = current_app.config["DATABASE"]
        if not errors and get_user_by_email(db_path, form_data["email"]) is not None:
            errors.append("An account with this email address already exists.")

        if not errors:
            try:
                # Role is ALWAYS forced to 'user' for self-registration.
                # Passwords/hashes are stored ONLY in SQLite during this phase.
                local_user = create_user(
                    db_path,
                    full_name=form_data["full_name"],
                    email=form_data["email"],
                    phone=form_data["phone"],
                    password_hash=generate_password_hash(password),
                    role="user",
                )
            except DuplicateEmailError:
                errors.append("An account with this email address already exists.")
            else:
                sync_notice = _sync_profile_to_supabase(local_user)
                if sync_notice:
                    flash(sync_notice, "warning")
                else:
                    flash("Your ELVARA account has been created. Please log in.", "success")
                return redirect(url_for("auth.login"))

        return render_template("auth/signup.html", errors=errors, form_data=form_data), 400

    return render_template("auth/signup.html", errors=errors, form_data=form_data)


def _sync_profile_to_supabase(local_user: dict[str, Any]) -> str | None:
    """Sync non-sensitive profile fields to Supabase after SQLite signup.

    Never sends passwords or password hashes. Returns an optional warning
    message if cloud sync could not be completed, or None on success.
    """
    if not current_app.config.get("SUPABASE_SYNC_ENABLED", True):
        return None

    try:
        create_user_profile(
            user_id=local_user["supabase_id"],
            full_name=local_user["full_name"],
            email=local_user["email"],
            phone=local_user["phone"],
            role="user",
        )
        return None
    except DuplicateProfileError:
        logger.info("Supabase profile already exists for id=%s", local_user.get("supabase_id"))
        return None
    except SupabaseNotConfiguredError:
        logger.warning("Supabase credentials missing; skipping cloud profile sync on signup.")
        return (
            "Your ELVARA account was created locally, but cloud profile sync is "
            "currently unavailable (Supabase credentials not configured)."
        )
    except (SupabaseConnectionError, SupabaseValidationError) as exc:
        logger.warning("Supabase profile sync failed for id=%s: %s", local_user.get("supabase_id"), exc)
        return (
            "Your ELVARA account was created, but cloud profile sync failed "
            "temporarily. You can still log in while it is restored."
        )


@auth_bp.route("/login", methods=["GET", "POST"])
def login() -> Any:
    """Display and process the login form."""
    current = load_current_user()
    if current is not None:
        return redirect(url_for("admin_dashboard" if current["role"] == "admin" else "dashboard"))

    email = ""
    errors: list[str] = []
    next_url = request.args.get("next", "")

    if request.method == "POST":
        next_url = request.form.get("next", "")
        if not validate_csrf():
            errors.append("Your session expired. Please submit the form again.")
            return render_template("auth/login.html", errors=errors, email=email, next_url=next_url), 400

        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not email or not password:
            errors.append("Please enter both your email address and password.")
            return render_template("auth/login.html", errors=errors, email=email, next_url=next_url), 400

        user = get_user_by_email(current_app.config["DATABASE"], email, include_password=True)
        if user is None or not check_password_hash(user["password_hash"], password):
            errors.append("Invalid email address or password.")
            return render_template("auth/login.html", errors=errors, email=email, next_url=next_url), 401

        # Regenerate session cleanly to avoid fixation.
        session.clear()
        session.permanent = True
        session["user_id"] = user["id"]
        session["user_role"] = user["role"]
        session["user_name"] = user["full_name"]
        session["_csrf_token"] = secrets.token_urlsafe(32)

        flash(f"Welcome back, {user['full_name']}.", "success")

        if is_safe_redirect_url(next_url):
            # Only let admins follow /admin redirects.
            if next_url.startswith("/admin") and user["role"] != "admin":
                return redirect(url_for("dashboard"))
            return redirect(next_url)

        if user["role"] == "admin":
            return redirect(url_for("admin_dashboard"))
        return redirect(url_for("dashboard"))

    return render_template("auth/login.html", errors=errors, email=email, next_url=next_url)


@auth_bp.route("/admin/login", methods=["GET", "POST"])
def admin_login() -> Any:
    """Display and process the dedicated Administrator login form."""
    current = load_current_user()
    if current is not None:
        if current.get("role") == "admin":
            return redirect(url_for("admin_dashboard"))
        return _render_forbidden()

    email = ""
    errors: list[str] = []
    next_url = request.args.get("next", "")

    if request.method == "POST":
        next_url = request.form.get("next", "")
        if not validate_csrf():
            errors.append("Your session expired. Please submit the form again.")
            return render_template("auth/admin_login.html", errors=errors, email=email, next_url=next_url), 400

        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not email or not password:
            errors.append("Please enter both your administrator email and password.")
            return render_template("auth/admin_login.html", errors=errors, email=email, next_url=next_url), 400

        user = get_user_by_email(current_app.config["DATABASE"], email, include_password=True)
        if (
            user is None
            or user.get("role") != "admin"
            or not check_password_hash(user["password_hash"], password)
        ):
            errors.append("Invalid administrator credentials or insufficient privileges.")
            return render_template("auth/admin_login.html", errors=errors, email=email, next_url=next_url), 401

        # Regenerate session cleanly to prevent session fixation.
        session.clear()
        session.permanent = True
        session["user_id"] = user["id"]
        session["user_role"] = user["role"]
        session["user_name"] = user["full_name"]
        session["_csrf_token"] = secrets.token_urlsafe(32)

        flash(f"Welcome back, {user['full_name']}.", "success")

        if is_safe_redirect_url(next_url) and next_url.startswith("/admin"):
            return redirect(next_url)
        return redirect(url_for("admin_dashboard"))

    return render_template("auth/admin_login.html", errors=errors, email=email, next_url=next_url)


@auth_bp.route("/logout", methods=["POST"])
def logout() -> Any:
    """Clear the authenticated session and redirect to the landing page."""
    if not validate_csrf():
        flash("Could not verify your logout request. Please try again.", "warning")
        return redirect(url_for("home"))

    session.clear()
    flash("You have been logged out securely.", "info")
    return redirect(url_for("home"))
