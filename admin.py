"""Dedicated Admin Blueprint for ELVARA (Step 6).

Every route in this blueprint is strictly protected on the backend via
`@admin_required` (plus CSRF validation on all state-changing POST routes).
Administrators never rely on student-side routes or forms.
"""

from __future__ import annotations

import logging
from typing import Any

from flask import (
    Blueprint,
    flash,
    jsonify,
    redirect,
    render_template,
    render_template_string,
    request,
    url_for,
)

from admin_service import (
    AdminNotFoundError,
    AdminValidationError,
    approve_medicine_return,
    collect_medicine_return,
    get_admin_analytics,
    get_admin_dashboard_overview,
    get_medicine_return_for_admin,
    list_all_medicine_returns,
    reject_medicine_return,
)
from auth import admin_required, load_current_user, validate_csrf
from returns_service import MEDICINE_CATEGORIES, RETURN_STATUSES
from supabase_config import SupabaseConnectionError, SupabaseNotConfiguredError

logger = logging.getLogger(__name__)
admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


def _render_admin_not_found() -> tuple[str, int]:
    template = """
    {% extends "admin/base_admin.html" %}
    {% block title %}Request Not Found — ELVARA Admin{% endblock %}
    {% block admin_topbar_title %}Request Not Found{% endblock %}
    {% block admin_content %}
    <section class="dash-panel" style="max-width: 640px;">
      <p class="eyebrow"><span class="eyebrow__rule" aria-hidden="true"></span>Error 404</p>
      <h1 class="dash-panel__title" style="font-size: 1.9rem; margin-bottom: 0.65rem;">Return request not found.</h1>
      <p class="cell-muted" style="font-size: 0.95rem; margin-bottom: 1.25rem;">
        The requested medicine return record does not exist in Supabase.
      </p>
      <a href="{{ url_for('admin.requests_list') }}" class="btn btn--primary">Back to Medicine Requests</a>
    </section>
    {% endblock %}
    """
    return render_template_string(template), 404


@admin_bp.route("", methods=["GET"])
@admin_bp.route("/", methods=["GET"])
@admin_required
def overview() -> str:
    """Admin Dashboard Overview page."""
    user = load_current_user()
    data = get_admin_dashboard_overview()
    return render_template(
        "admin/overview.html",
        user=user,
        overview=data,
        return_stats=data["return_stats"],
        recent_returns=data["recent_returns"],
        user_stats=data["user_stats"],
        active_nav="overview",
    )


@admin_bp.route("/api/overview", methods=["GET"])
def overview_api() -> tuple[Any, int]:
    """Protected JSON endpoint for live Admin Dashboard overview refresh."""
    user = load_current_user()
    if user is None:
        return jsonify({"ok": False, "error": "Authentication required."}), 401
    if user.get("role") != "admin":
        return jsonify({"ok": False, "error": "Administrator access is required."}), 403

    data = get_admin_dashboard_overview()
    if not data["configured"]:
        return jsonify({"ok": False, **data}), 503
    if data["error"]:
        return jsonify({"ok": False, **data}), 502
    return jsonify({"ok": True, **data}), 200


@admin_bp.route("/requests", methods=["GET"])
@admin_required
def requests_list() -> str:
    """View, search, and filter ALL students' medicine return requests."""
    user = load_current_user()
    selected_status = request.args.get("status", "").strip()
    if selected_status not in RETURN_STATUSES:
        selected_status = ""
    selected_category = request.args.get("category", "").strip()
    if selected_category not in MEDICINE_CATEGORIES:
        selected_category = ""
    search_query = request.args.get("q", "").strip()

    error: str | None = None
    items: list[dict[str, Any]] = []
    stats = {"total": 0, "pending": 0, "approved": 0, "rejected": 0, "collected": 0}
    has_audit_columns = True

    try:
        listing = list_all_medicine_returns(
            status=selected_status or None,
            category=selected_category or None,
            search=search_query or None,
        )
        items = listing["requests"]
        stats = listing["stats"]
        has_audit_columns = listing["has_audit_columns"]
    except (SupabaseNotConfiguredError, SupabaseConnectionError) as exc:
        logger.warning("Admin requests list failed: %s", exc)
        error = str(exc)

    active_nav = "requests"
    if selected_status == "Approved":
        active_nav = "approved"
    elif selected_status == "Rejected":
        active_nav = "rejected"

    return render_template(
        "admin/requests.html",
        user=user,
        items=items,
        stats=stats,
        statuses=RETURN_STATUSES,
        categories=MEDICINE_CATEGORIES,
        selected_status=selected_status,
        selected_category=selected_category,
        search_query=search_query,
        has_audit_columns=has_audit_columns,
        error=error,
        active_nav=active_nav,
    )


@admin_bp.route("/requests/<return_id>", methods=["GET"])
@admin_required
def request_detail(return_id: str) -> Any:
    """Inspect a student's medicine return request with image & management controls."""
    user = load_current_user()
    try:
        item = get_medicine_return_for_admin(return_id, include_signed_url=True)
    except AdminValidationError:
        return _render_admin_not_found()
    except (SupabaseNotConfiguredError, SupabaseConnectionError) as exc:
        flash(str(exc), "error")
        return redirect(url_for("admin.requests_list"))

    if item is None:
        return _render_admin_not_found()

    return render_template(
        "admin/request_detail.html",
        user=user,
        item=item,
        active_nav="requests",
    )


@admin_bp.route("/requests/<return_id>/approve", methods=["POST"])
@admin_required
def approve_request(return_id: str) -> Any:
    """Approve a Pending medicine return request."""
    user = load_current_user()
    assert user is not None
    if not validate_csrf():
        flash("Your session expired. Please try again.", "error")
        return redirect(url_for("admin.request_detail", return_id=return_id))

    try:
        updated = approve_medicine_return(return_id, admin_user_id=user.get("supabase_id"))
    except AdminNotFoundError:
        return _render_admin_not_found()
    except (AdminValidationError, SupabaseNotConfiguredError, SupabaseConnectionError) as exc:
        flash(str(exc), "error")
        return redirect(url_for("admin.request_detail", return_id=return_id))

    flash(f"Request for '{updated['medicine_name']}' has been Approved.", "success")
    return redirect(url_for("admin.request_detail", return_id=return_id))


@admin_bp.route("/requests/<return_id>/reject", methods=["POST"])
@admin_required
def reject_request(return_id: str) -> Any:
    """Reject a Pending or Approved medicine return request with a mandatory reason."""
    user = load_current_user()
    assert user is not None
    if not validate_csrf():
        flash("Your session expired. Please try again.", "error")
        return redirect(url_for("admin.request_detail", return_id=return_id))

    reason = request.form.get("rejection_reason", "").strip()
    try:
        updated = reject_medicine_return(return_id, reason=reason, admin_user_id=user.get("supabase_id"))
    except AdminNotFoundError:
        return _render_admin_not_found()
    except (AdminValidationError, SupabaseNotConfiguredError, SupabaseConnectionError) as exc:
        flash(str(exc), "error")
        return redirect(url_for("admin.request_detail", return_id=return_id))

    flash(f"Request for '{updated['medicine_name']}' has been Rejected.", "warning")
    return redirect(url_for("admin.request_detail", return_id=return_id))


@admin_bp.route("/requests/<return_id>/collect", methods=["POST"])
@admin_required
def collect_request(return_id: str) -> Any:
    """Mark an Approved medicine return request as Collected."""
    user = load_current_user()
    assert user is not None
    if not validate_csrf():
        flash("Your session expired. Please try again.", "error")
        return redirect(request.referrer or url_for("admin.collections"))

    try:
        updated = collect_medicine_return(return_id, admin_user_id=user.get("supabase_id"))
    except AdminNotFoundError:
        return _render_admin_not_found()
    except (AdminValidationError, SupabaseNotConfiguredError, SupabaseConnectionError) as exc:
        flash(str(exc), "error")
        return redirect(url_for("admin.request_detail", return_id=return_id))

    flash(f"'{updated['medicine_name']}' marked as Collected for safe disposal.", "success")
    next_target = request.form.get("next", "")
    if next_target == "collections":
        return redirect(url_for("admin.collections"))
    return redirect(url_for("admin.request_detail", return_id=return_id))


@admin_bp.route("/collections", methods=["GET"])
@admin_required
def collections() -> str:
    """Collection Management queue: Approved requests awaiting handoff & Collected log."""
    user = load_current_user()
    error: str | None = None
    ready_items: list[dict[str, Any]] = []
    collected_items: list[dict[str, Any]] = []

    try:
        listing = list_all_medicine_returns()
        ready_items = [r for r in listing["requests"] if r["status"] == "Approved"]
        collected_items = [r for r in listing["requests"] if r["status"] == "Collected"]
    except (SupabaseNotConfiguredError, SupabaseConnectionError) as exc:
        error = str(exc)

    collected_units = sum(int(r.get("quantity") or 0) for r in collected_items)
    ready_units = sum(int(r.get("quantity") or 0) for r in ready_items)

    return render_template(
        "admin/collections.html",
        user=user,
        ready_items=ready_items,
        collected_items=collected_items,
        ready_units=ready_units,
        collected_units=collected_units,
        error=error,
        active_nav="collections",
    )


@admin_bp.route("/analytics", methods=["GET"])
@admin_required
def analytics() -> str:
    """Live platform analytics computed strictly from Supabase data."""
    user = load_current_user()
    error: str | None = None
    data: dict[str, Any] | None = None

    try:
        data = get_admin_analytics()
    except (SupabaseNotConfiguredError, SupabaseConnectionError) as exc:
        error = str(exc)

    return render_template(
        "admin/analytics.html",
        user=user,
        analytics=data,
        error=error,
        active_nav="analytics",
    )
