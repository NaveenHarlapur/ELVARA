"""ELVARA - Smart Medicine Return and Safe Disposal Platform.

Phase 5 — OCR-Based Medicine Information Extraction: Preserves the landing page,
auth, dashboards, Supabase profiles, and medicine return request system while
adding local Tesseract OCR + OpenCV packaging scanning with human verification.
"""

from __future__ import annotations

import getpass
import logging
import os
import secrets
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import click
from flask import Flask, jsonify, render_template, render_template_string, request
from werkzeug.security import generate_password_hash

from admin import admin_bp
from admin_service import get_admin_dashboard_overview
from auth import (
    EMAIL_REGEX,
    admin_required,
    auth_bp,
    get_csrf_token,
    load_current_user,
    student_required,
    validate_password_strength,
)
from database import (
    DuplicateEmailError,
    create_user,
    ensure_admin_from_env,
    init_db,
    list_users,
)
from ocr import ocr_bp
from returns import SAFETY_NOTICE_TEXT, returns_bp
from returns_service import (
    MAX_IMAGE_BYTES,
    compute_return_stats,
    list_user_medicine_returns,
)
from supabase_config import (
    SupabaseConnectionError,
    SupabaseNotConfiguredError,
    is_supabase_configured,
)
from supabase_service import (
    DuplicateProfileError,
    SupabaseValidationError,
    create_user_profile,
    get_user_profile_by_id,
)

logger = logging.getLogger(__name__)
if not logging.getLogger().handlers:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

PROJECT_META: dict[str, Any] = {
    "name": "ELVARA",
    "tagline": "Smart Medicine Return and Safe Disposal Platform",
    "phase": "Phase 5 — OCR Scanning",
    "description": (
        "A responsible medicine return platform designed to help households "
        "identify unused or expired medicine packaging and route it toward "
        "safe, authorized disposal."
    ),
}

HOW_IT_WORKS_STEPS: list[dict[str, str]] = [
    {
        "number": "01",
        "title": "Scan medicine packaging.",
        "summary": (
            "Photograph the outer box or blister foil clearly so key printed "
            "information—such as the medicine name, strength, and batch "
            "label—can be surfaced accurately."
        ),
        "note": "Guided image capture · Packaging labels only",
        "icon": "scan",
    },
    {
        "number": "02",
        "title": "Verify medicine details and expiry date.",
        "summary": (
            "Review the identified details against your physical packaging. "
            "Confirm the expiry date and correct any unclear text before "
            "moving forward."
        ),
        "note": "Human confirmation required at every return",
        "icon": "verify",
    },
    {
        "number": "03",
        "title": "Submit a medicine return request.",
        "summary": (
            "Log your verified items into a structured return request ready "
            "to be routed to an authorized pharmaceutical collection and safe "
            "disposal channel."
        ),
        "note": "Traceable handoff · Designed for safe disposal",
        "icon": "return",
    },
]

WHY_ELVARA_PILLARS: list[dict[str, str]] = [
    {
        "index": "I",
        "title": "Protect water and soil",
        "body": (
            "Flushing unused tablets or discarding them in household waste "
            "allows active pharmaceutical compounds to enter local waterways, "
            "soil, and ecosystems over time."
        ),
    },
    {
        "index": "II",
        "title": "Prevent accidental harm",
        "body": (
            "Expired or unlabeled strips lingering in home cabinets increase "
            "the risk of mistaken ingestion, particularly for children, older "
            "adults, and shared households."
        ),
    },
    {
        "index": "III",
        "title": "Bridge the disposal gap",
        "body": (
            "Most people want to dispose of medicines responsibly but lack a "
            "clear, trustworthy path. Structured return requests turn a "
            "confusing chore into a safe civic habit."
        ),
    },
]


def _load_or_create_secret_key(instance_path: Path) -> str:
    """Read SECRET_KEY from environment or persist a generated local key."""
    env_key = os.environ.get("SECRET_KEY")
    if env_key:
        return env_key

    instance_path.mkdir(parents=True, exist_ok=True)
    key_file = instance_path / ".secret_key"
    if key_file.exists():
        stored = key_file.read_text(encoding="utf-8").strip()
        if stored:
            return stored

    generated = secrets.token_hex(32)
    key_file.write_text(generated, encoding="utf-8")
    return generated


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    """Create and configure the Flask application instance."""
    app = Flask(__name__, instance_relative_config=True)
    instance_dir = Path(app.instance_path)
    default_db = instance_dir / "elvara.db"

    app.config.from_mapping(
        SECRET_KEY=_load_or_create_secret_key(instance_dir),
        DATABASE=str(default_db),
        SUPABASE_SYNC_ENABLED=True,
        # Allow slightly above 5 MB image for multipart form overhead.
        MAX_CONTENT_LENGTH=MAX_IMAGE_BYTES + 1024 * 1024,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=(
            os.environ.get("FLASK_ENV") == "production"
            or os.environ.get("SESSION_COOKIE_SECURE") == "1"
        ),
        PERMANENT_SESSION_LIFETIME=timedelta(hours=2),
    )

    if test_config is not None:
        app.config.update(test_config)

    # Initialize SQLite schema & optional env-configured admin account.
    init_db(app.config["DATABASE"])
    if not app.config.get("TESTING"):
        ensure_admin_from_env(app.config["DATABASE"])

    # Register blueprints.
    app.register_blueprint(auth_bp)
    app.register_blueprint(returns_bp)
    app.register_blueprint(ocr_bp)
    app.register_blueprint(admin_bp)

    # Preserve existing url_for('admin_dashboard') references across templates.
    app.add_url_rule(
        "/admin",
        endpoint="admin_dashboard",
        view_func=app.view_functions["admin.overview"],
        methods=["GET"],
    )

    @app.after_request
    def prevent_protected_cache(response: Any) -> Any:
        """Prevent browsers from caching protected pages after logout."""
        path = request.path or ""
        is_protected = (
            path.startswith("/admin")
            or path.startswith("/dashboard")
            or path.startswith("/returns")
            or path.startswith("/ocr")
            or load_current_user() is not None
        )
        if is_protected and not path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private, max-age=0"
            response.headers["Pragma"] = "no-cache"
            response.headers["Expires"] = "0"
        return response

    @app.context_processor
    def inject_globals() -> dict[str, Any]:
        return {
            "project": PROJECT_META,
            "current_year": datetime.now().year,
            "current_user": load_current_user(),
            "csrf_token": get_csrf_token,
        }

    # -----------------------------------------------------------------------
    # Public Routes
    # -----------------------------------------------------------------------
    @app.route("/")
    def home() -> str:
        """Render the ELVARA landing page."""
        return render_template(
            "index.html",
            steps=HOW_IT_WORKS_STEPS,
            pillars=WHY_ELVARA_PILLARS,
        )

    @app.route("/health")
    def health() -> tuple[Any, int]:
        """Lightweight readiness check for local verification (no secrets exposed)."""
        return (
            jsonify(
                {
                    "status": "ok",
                    "app": PROJECT_META["name"],
                    "phase": PROJECT_META["phase"],
                    "supabase_configured": is_supabase_configured(),
                }
            ),
            200,
        )

    # -----------------------------------------------------------------------
    # Protected Dashboards
    # -----------------------------------------------------------------------
    @app.route("/dashboard")
    @student_required
    def dashboard() -> str:
        """Protected dashboard for authenticated users.

        Fetches profile details and medicine return requests from Supabase
        PostgreSQL using the user's linked UUID, falling back cleanly to the
        local SQLite record if Supabase is unconfigured or unreachable.
        """
        local_user = load_current_user()
        assert local_user is not None

        profile = local_user
        profile_source = "sqlite"
        profile_notice: str | None = None
        all_returns: list[dict[str, Any]] = []
        returns_notice: str | None = None

        supabase_id = local_user.get("supabase_id")
        if supabase_id and app.config.get("SUPABASE_SYNC_ENABLED", True):
            try:
                cloud_profile = get_user_profile_by_id(supabase_id)
            except SupabaseNotConfiguredError:
                logger.info("Supabase not configured; displaying local profile for dashboard.")
                profile_notice = "Supabase credentials are not configured; showing your local account record."
            except (SupabaseConnectionError, SupabaseValidationError) as exc:
                logger.warning("Could not load Supabase profile for id=%s: %s", supabase_id, exc)
                profile_notice = "Unable to reach Supabase right now; showing your local account record."
            else:
                if cloud_profile is not None:
                    # Keep role authoritative from local auth record during hybrid phase.
                    profile = {
                        **local_user,
                        "id": cloud_profile.get("id", supabase_id),
                        "full_name": cloud_profile.get("full_name") or local_user["full_name"],
                        "email": cloud_profile.get("email") or local_user["email"],
                        "phone": cloud_profile.get("phone") or local_user["phone"],
                        "created_at": cloud_profile.get("created_at") or local_user["created_at"],
                        "updated_at": cloud_profile.get("updated_at"),
                    }
                    profile_source = "supabase"
                else:
                    profile_notice = "Your profile has not been synced to Supabase yet; showing your local record."

            try:
                all_returns = list_user_medicine_returns(supabase_id)
            except SupabaseNotConfiguredError:
                returns_notice = "Connect Supabase via .env to submit and track cloud medicine return requests."
            except SupabaseConnectionError as exc:
                logger.warning("Could not load medicine returns for id=%s: %s", supabase_id, exc)
                returns_notice = "Unable to load your medicine return requests from Supabase right now."
        elif not supabase_id:
            profile_notice = "Legacy local account not yet linked to Supabase."

        return_stats = compute_return_stats(all_returns)
        recent_returns = all_returns[:5]

        return render_template(
            "dashboard.html",
            user=profile,
            profile_source=profile_source,
            profile_notice=profile_notice,
            return_stats=return_stats,
            recent_returns=recent_returns,
            returns_notice=returns_notice,
            safety_notice=SAFETY_NOTICE_TEXT,
        )

    # -----------------------------------------------------------------------
    # CLI Command: Secure Admin Bootstrap
    # -----------------------------------------------------------------------
    @app.cli.command("create-admin")
    @click.option("--name", default=None, help="Admin full name.")
    @click.option("--email", default=None, help="Admin email address.")
    @click.option("--phone", default=None, help="Admin phone number.")
    def create_admin_cmd(name: str | None, email: str | None, phone: str | None) -> None:
        """Securely create an Administrator account via CLI or env vars."""
        admin_name = (name or os.environ.get("ELVARA_ADMIN_NAME") or click.prompt("Admin full name")).strip()
        admin_email = (email or os.environ.get("ELVARA_ADMIN_EMAIL") or click.prompt("Admin email")).strip().lower()
        admin_phone = (phone or os.environ.get("ELVARA_ADMIN_PHONE") or click.prompt("Admin phone")).strip()
        admin_password = os.environ.get("ELVARA_ADMIN_PASSWORD") or getpass.getpass("Admin password: ")

        if not EMAIL_REGEX.match(admin_email):
            raise click.ClickException("Please enter a valid email address.")
        pw_error = validate_password_strength(admin_password)
        if pw_error:
            raise click.ClickException(pw_error)

        try:
            created = create_user(
                app.config["DATABASE"],
                full_name=admin_name,
                email=admin_email,
                phone=admin_phone,
                password_hash=generate_password_hash(admin_password),
                role="admin",
            )
        except DuplicateEmailError as exc:
            raise click.ClickException(str(exc)) from exc

        try:
            create_user_profile(
                user_id=created["supabase_id"],
                full_name=created["full_name"],
                email=created["email"],
                phone=created["phone"],
                role="admin",
            )
            sync_status = "synced to Supabase"
        except (SupabaseNotConfiguredError, SupabaseConnectionError, DuplicateProfileError, SupabaseValidationError) as exc:
            sync_status = f"local only ({type(exc).__name__})"

        click.echo(f"Created admin account: {created['email']} (id={created['id']}, {sync_status})")

    @app.errorhandler(413)
    def payload_too_large(_error: Exception) -> Any:
        """Handle oversized file uploads cleanly without crashing."""
        if (
            request.headers.get("X-Requested-With") == "XMLHttpRequest"
            or "application/json" in request.headers.get("Accept", "")
        ):
            return (
                jsonify(
                    {
                        "ok": False,
                        "error": "Uploaded image is too large. Please upload a JPG, JPEG, or PNG image under 5 MB.",
                    }
                ),
                413,
            )
        template = """
        {% extends "base.html" %}
        {% block title %}File Too Large — ELVARA{% endblock %}
        {% block content %}
        <section class="not-found">
          <div class="container not-found__inner">
            <p class="eyebrow"><span class="eyebrow__rule" aria-hidden="true"></span>Error 413</p>
            <h1 class="not-found__title">Uploaded image is too large.</h1>
            <p class="not-found__body">
              Uploaded images must be 5 MB or smaller. Please choose a smaller
              packaging photo and try again.
            </p>
            <div class="hero__actions">
              <a href="{{ url_for('ocr.scan_page') }}" class="btn btn--primary">Back to OCR Scanner</a>
              <a href="{{ url_for('returns.new_request') }}" class="btn btn--soft">Back to Return Form</a>
            </div>
          </div>
        </section>
        {% endblock %}
        """
        return render_template_string(template), 413

    @app.errorhandler(404)
    def page_not_found(_error: Exception) -> tuple[str, int]:
        """Render a clean editorial 404 response extending base layout."""
        template = """
        {% extends "base.html" %}
        {% block title %}Page Not Found — ELVARA{% endblock %}
        {% block content %}
        <section class="not-found">
          <div class="container not-found__inner">
            <p class="eyebrow"><span class="eyebrow__rule" aria-hidden="true"></span>Error 404</p>
            <h1 class="not-found__title">This page could not be found.</h1>
            <p class="not-found__body">
              The route you requested is not available in this phase of ELVARA.
              Return to the homepage to explore the platform overview.
            </p>
            <a href="{{ url_for('home') }}" class="btn btn--primary">Back to Home</a>
          </div>
        </section>
        {% endblock %}
        """
        return render_template_string(template), 404

    return app


app = create_app()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    debug = os.environ.get("FLASK_DEBUG", "1") == "1"
    app.run(host="127.0.0.1", port=port, debug=debug)
