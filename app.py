"""ELVARA - Smart Medicine Return and Safe Disposal Platform.

Phase 2 Authentication: Preserves the public landing page while adding
SQLite-backed user registration, login, logout, role-based access control,
a protected user dashboard, and a protected admin dashboard placeholder.
"""

from __future__ import annotations

import getpass
import os
import secrets
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import click
from flask import Flask, jsonify, render_template, render_template_string
from werkzeug.security import generate_password_hash

from auth import (
    EMAIL_REGEX,
    admin_required,
    auth_bp,
    get_csrf_token,
    load_current_user,
    login_required,
    validate_password_strength,
)
from database import (
    DuplicateEmailError,
    create_user,
    ensure_admin_from_env,
    init_db,
    list_users,
)

PROJECT_META: dict[str, Any] = {
    "name": "ELVARA",
    "tagline": "Smart Medicine Return and Safe Disposal Platform",
    "phase": "Phase 2 — Authentication",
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

    # Register authentication blueprint.
    app.register_blueprint(auth_bp)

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
        """Lightweight readiness check for local verification."""
        return (
            jsonify(
                {
                    "status": "ok",
                    "app": PROJECT_META["name"],
                    "phase": PROJECT_META["phase"],
                }
            ),
            200,
        )

    # -----------------------------------------------------------------------
    # Protected Dashboards
    # -----------------------------------------------------------------------
    @app.route("/dashboard")
    @login_required
    def dashboard() -> str:
        """Protected dashboard for authenticated users."""
        user = load_current_user()
        return render_template("dashboard.html", user=user)

    @app.route("/admin")
    @admin_required
    def admin_dashboard() -> str:
        """Protected admin dashboard placeholder restricted to Admin role."""
        user = load_current_user()
        accounts = list_users(app.config["DATABASE"])
        stats = {
            "total_users": len(accounts),
            "standard_users": sum(1 for a in accounts if a["role"] == "user"),
            "admins": sum(1 for a in accounts if a["role"] == "admin"),
        }
        return render_template(
            "admin_dashboard.html",
            user=user,
            accounts=accounts,
            stats=stats,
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

        click.echo(f"Created admin account: {created['email']} (id={created['id']})")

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
