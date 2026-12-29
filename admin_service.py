"""Admin Dashboard & Management service for ELVARA (Step 6).

Provides live, server-side Supabase operations strictly for authorized
administrators (routes enforce `@admin_required`). Never uses hardcoded
statistics or dummy data, and never exposes API keys.
"""

from __future__ import annotations

import logging
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any

from returns_service import (
    MEDICINE_CATEGORIES,
    RETURN_STATUSES,
    RETURNS_TABLE,
    compute_return_stats,
    create_signed_image_url,
    extract_rejection_reason,
)
from supabase_config import (
    SupabaseConnectionError,
    SupabaseNotConfiguredError,
    get_supabase_client,
)
from supabase_service import USERS_TABLE

logger = logging.getLogger(__name__)

# Base columns guaranteed on Step 4+ schemas (optional Step 6 audit columns are
# queried gracefully if present after running migration 002).
BASE_RETURNS_COLUMNS = (
    "id, user_id, medicine_name, category, expiry_date, quantity, "
    "image_url, description, status, created_at, updated_at"
)
EXTENDED_RETURNS_COLUMNS = (
    BASE_RETURNS_COLUMNS + ", rejection_reason, reviewed_by, reviewed_at, collected_at"
)
ADMIN_USERS_COLUMNS = "id, full_name, email, phone, role, created_at"

MAX_REJECTION_REASON_LENGTH = 500
MIN_REJECTION_REASON_LENGTH = 3

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "Pending": {"Approved", "Rejected"},
    "Approved": {"Collected", "Rejected"},
    "Rejected": set(),
    "Collected": set(),
}


class AdminServiceError(Exception):
    """Base error for admin management operations."""


class AdminValidationError(AdminServiceError):
    """Raised on invalid admin action input or disallowed status transition."""


class AdminNotFoundError(AdminServiceError):
    """Raised when a target medicine return request does not exist."""


def _empty_return_stats() -> dict[str, int]:
    return {
        "total": 0,
        "pending": 0,
        "approved": 0,
        "rejected": 0,
        "collected": 0,
    }


def _format_timestamp(value: Any) -> str:
    if not value:
        return "—"
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return dt.strftime("%d %b %Y, %H:%M UTC")
        except ValueError:
            return value
    return str(value)


def _format_date(value: Any) -> str:
    if not value:
        return "—"
    if isinstance(value, str):
        try:
            return datetime.strptime(value[:10], "%Y-%m-%d").strftime("%d %b %Y")
        except ValueError:
            return value
    return str(value)


def _validate_uuid(value: str, label: str = "request ID") -> str:
    if not isinstance(value, str) or not value.strip():
        raise AdminValidationError(f"A valid {label} is required.")
    try:
        return str(uuid.UUID(value.strip()))
    except (ValueError, AttributeError) as exc:
        raise AdminValidationError(f"Invalid {label} format.") from exc


def _is_missing_column_error(exc: Exception) -> bool:
    code = str(getattr(exc, "code", "") or "")
    msg = (str(getattr(exc, "message", "") or exc)).lower()
    return (
        code in ("42703", "PGRST204")
        or ("column" in msg and "does not exist" in msg)
        or ("schema cache" in msg and "column" in msg)
    )


def _select_returns(sb: Any, *, return_id: str | None = None) -> tuple[list[dict[str, Any]], bool]:
    """Query medicine_returns using extended audit columns when available."""
    for cols, has_audit in ((EXTENDED_RETURNS_COLUMNS, True), (BASE_RETURNS_COLUMNS, False)):
        try:
            query = sb.table(RETURNS_TABLE).select(cols)
            if return_id is not None:
                query = query.eq("id", return_id).limit(1)
            else:
                query = query.order("created_at", desc=True)
            resp = query.execute()
            return (resp.data or []), has_audit
        except Exception as exc:
            if has_audit and _is_missing_column_error(exc):
                logger.info("Step 6 audit columns not present yet; using base medicine_returns columns.")
                continue
            raise
    return [], False


def _select_users(sb: Any) -> list[dict[str, Any]]:
    resp = sb.table(USERS_TABLE).select(ADMIN_USERS_COLUMNS).order("created_at", desc=True).execute()
    return resp.data or []


def _enrich_return_row(item: dict[str, Any], user_lookup: dict[str, dict[str, Any]]) -> dict[str, Any]:
    owner = user_lookup.get(str(item.get("user_id")), {})
    reason, clean_desc = extract_rejection_reason(item)
    return {
        "id": item.get("id"),
        "user_id": item.get("user_id"),
        "medicine_name": item.get("medicine_name") or "—",
        "category": item.get("category") or "Other",
        "quantity": item.get("quantity"),
        "expiry_date": item.get("expiry_date"),
        "expiry_date_display": _format_date(item.get("expiry_date")),
        "created_at": item.get("created_at"),
        "created_at_display": _format_timestamp(item.get("created_at")),
        "updated_at_display": _format_timestamp(item.get("updated_at")),
        "reviewed_at_display": _format_timestamp(item.get("reviewed_at")),
        "collected_at_display": _format_timestamp(item.get("collected_at")),
        "status": item.get("status") or "Pending",
        "description": clean_desc,
        "rejection_reason": reason,
        "image_url": item.get("image_url"),
        "signed_image_url": None,
        "submitted_by": owner.get("full_name") or "Registered Student",
        "submitted_email": owner.get("email") or "—",
        "submitted_phone": owner.get("phone") or "—",
    }


def _get_client(client: Any | None) -> Any:
    return client if client is not None else get_supabase_client()


def get_admin_dashboard_overview(*, client: Any | None = None) -> dict[str, Any]:
    """Fetch live medicine return statistics and account summary from Supabase."""
    refreshed_at = datetime.now(timezone.utc).strftime("%d %b %Y, %H:%M:%S UTC")
    result: dict[str, Any] = {
        "configured": True,
        "connected": False,
        "error": None,
        "has_audit_columns": True,
        "return_stats": _empty_return_stats(),
        "collected_units": 0,
        "recent_returns": [],
        "accounts": [],
        "user_stats": {
            "total_users": 0,
            "standard_users": 0,
            "admins": 0,
        },
        "refreshed_at": refreshed_at,
    }

    try:
        sb = _get_client(client)
    except SupabaseNotConfiguredError as exc:
        logger.warning("Admin overview: Supabase not configured: %s", exc)
        result["configured"] = False
        result["error"] = str(exc)
        return result
    except SupabaseConnectionError as exc:
        logger.error("Admin overview: Supabase client init failed: %s", exc)
        result["error"] = str(exc)
        return result

    try:
        return_rows, has_audit = _select_returns(sb)
        user_rows = _select_users(sb)
    except Exception as exc:
        code = getattr(exc, "code", None)
        logger.warning("Admin overview query failed (%s, code=%s): %s", type(exc).__name__, code, str(exc)[:200])
        result["error"] = (
            f"Unable to fetch admin overview from Supabase (code {code})."
            if code
            else "Unable to fetch admin overview from Supabase. Please verify connectivity and .env credentials."
        )
        return result

    user_lookup = {str(u.get("id")): u for u in user_rows if u.get("id")}
    stats = compute_return_stats(return_rows)
    collected_units = sum(
        int(item.get("quantity") or 0)
        for item in return_rows
        if item.get("status") == "Collected"
    )
    enriched = [_enrich_return_row(item, user_lookup) for item in return_rows[:6]]

    formatted_accounts = [
        {
            "id": u.get("id"),
            "full_name": u.get("full_name") or "—",
            "email": u.get("email") or "—",
            "phone": u.get("phone") or "—",
            "role": u.get("role") or "user",
            "created_at": _format_timestamp(u.get("created_at")),
        }
        for u in user_rows
    ]

    result["connected"] = True
    result["has_audit_columns"] = has_audit
    result["return_stats"] = stats
    result["collected_units"] = collected_units
    result["recent_returns"] = enriched
    result["accounts"] = formatted_accounts
    result["user_stats"] = {
        "total_users": len(formatted_accounts),
        "standard_users": sum(1 for a in formatted_accounts if a["role"] == "user"),
        "admins": sum(1 for a in formatted_accounts if a["role"] == "admin"),
    }
    return result


def list_all_medicine_returns(
    *,
    status: str | None = None,
    category: str | None = None,
    search: str | None = None,
    client: Any | None = None,
) -> dict[str, Any]:
    """List all students' medicine return requests with optional search and filters."""
    sb = _get_client(client)
    return_rows, has_audit = _select_returns(sb)
    user_rows = _select_users(sb)
    user_lookup = {str(u.get("id")): u for u in user_rows if u.get("id")}

    all_enriched = [_enrich_return_row(row, user_lookup) for row in return_rows]
    stats = compute_return_stats(all_enriched)

    filtered = all_enriched
    if status and status in RETURN_STATUSES:
        filtered = [r for r in filtered if r["status"] == status]
    if category and category in MEDICINE_CATEGORIES:
        filtered = [r for r in filtered if r["category"] == category]
    if search and search.strip():
        needle = search.strip().lower()
        filtered = [
            r
            for r in filtered
            if needle in (r["medicine_name"] or "").lower()
            or needle in (r["submitted_by"] or "").lower()
            or needle in (r["submitted_email"] or "").lower()
            or needle in (r["description"] or "").lower()
            or needle in str(r["id"] or "").lower()
        ]

    return {
        "requests": filtered,
        "stats": stats,
        "has_audit_columns": has_audit,
        "total_unfiltered": len(all_enriched),
    }


def get_medicine_return_for_admin(
    return_id: str,
    *,
    include_signed_url: bool = True,
    client: Any | None = None,
) -> dict[str, Any] | None:
    """Fetch a single medicine return request with student info and packaging image URL."""
    req_id = _validate_uuid(return_id, "request ID")
    sb = _get_client(client)
    rows, has_audit = _select_returns(sb, return_id=req_id)
    if not rows:
        return None

    user_rows = _select_users(sb)
    user_lookup = {str(u.get("id")): u for u in user_rows if u.get("id")}
    record = _enrich_return_row(rows[0], user_lookup)
    record["has_audit_columns"] = has_audit
    record["allowed_actions"] = sorted(ALLOWED_TRANSITIONS.get(record["status"], set()))

    if include_signed_url and record.get("image_url"):
        record["signed_image_url"] = create_signed_image_url(record["image_url"], client=client)

    return record


def _update_return_status(
    return_id: str,
    *,
    target_status: str,
    admin_user_id: str | None = None,
    rejection_reason: str | None = None,
    client: Any | None = None,
) -> dict[str, Any]:
    """Validate and apply an admin status transition in Supabase."""
    req_id = _validate_uuid(return_id, "request ID")
    if target_status not in RETURN_STATUSES:
        raise AdminValidationError(f"Unsupported status: {target_status!r}")

    sb = _get_client(client)
    rows, has_audit = _select_returns(sb, return_id=req_id)
    if not rows:
        raise AdminNotFoundError("Medicine return request not found.")

    current = rows[0]
    current_status = current.get("status") or "Pending"
    allowed = ALLOWED_TRANSITIONS.get(current_status, set())
    if target_status not in allowed:
        raise AdminValidationError(
            f"Cannot change status from '{current_status}' to '{target_status}'."
        )

    now_iso = datetime.now(timezone.utc).isoformat()
    payload: dict[str, Any] = {"status": target_status}

    if has_audit:
        payload["reviewed_at"] = now_iso
        if admin_user_id:
            try:
                payload["reviewed_by"] = _validate_uuid(admin_user_id, "admin user ID")
            except AdminValidationError:
                pass
        if target_status == "Approved":
            payload["rejection_reason"] = None
        if target_status == "Rejected" and rejection_reason:
            payload["rejection_reason"] = rejection_reason
        if target_status == "Collected":
            payload["collected_at"] = now_iso
    elif target_status == "Rejected" and rejection_reason:
        # Seamless fallback before Migration 002 is executed: preserve reason cleanly.
        _, clean_desc = extract_rejection_reason(current)
        base = (clean_desc or "").strip()
        marker = f"[Rejection Reason]: {rejection_reason}"
        payload["description"] = f"{base}\n\n{marker}" if base else marker

    try:
        resp = sb.table(RETURNS_TABLE).update(payload).eq("id", req_id).execute()
    except Exception as exc:
        if has_audit and _is_missing_column_error(exc):
            fallback_payload: dict[str, Any] = {"status": target_status}
            if target_status == "Rejected" and rejection_reason:
                _, clean_desc = extract_rejection_reason(current)
                base = (clean_desc or "").strip()
                marker = f"[Rejection Reason]: {rejection_reason}"
                fallback_payload["description"] = f"{base}\n\n{marker}" if base else marker
            resp = sb.table(RETURNS_TABLE).update(fallback_payload).eq("id", req_id).execute()
        else:
            code = getattr(exc, "code", None)
            message = getattr(exc, "message", None)
            details = getattr(exc, "details", None)
            hint = getattr(exc, "hint", None)
            logger.error(
                "Admin status update failed (%s, code=%s, message=%r, details=%r, hint=%r)",
                type(exc).__name__,
                code,
                str(message)[:240] if message is not None else str(exc)[:240],
                str(details)[:240] if details is not None else None,
                str(hint)[:240] if hint is not None else None,
            )
            raise SupabaseConnectionError(
                f"Failed to update request status in Supabase (code {code})." if code else "Failed to update request status in Supabase."
            ) from exc

    updated_rows = resp.data or []
    if not updated_rows:
        raise SupabaseConnectionError("Status update succeeded but Supabase returned no updated record.")

    logger.info(
        "Admin action [status_update]: request_id=%s %s -> %s by admin=%s",
        req_id,
        current_status,
        target_status,
        admin_user_id,
    )
    user_rows = _select_users(sb)
    user_lookup = {str(u.get("id")): u for u in user_rows if u.get("id")}
    return _enrich_return_row(updated_rows[0], user_lookup)


def approve_medicine_return(return_id: str, admin_user_id: str | None = None, *, client: Any | None = None) -> dict[str, Any]:
    """Approve a Pending medicine return request."""
    return _update_return_status(return_id, target_status="Approved", admin_user_id=admin_user_id, client=client)


def reject_medicine_return(
    return_id: str,
    reason: str,
    admin_user_id: str | None = None,
    *,
    client: Any | None = None,
) -> dict[str, Any]:
    """Reject a Pending or Approved medicine return request with a mandatory reason."""
    cleaned_reason = (reason or "").strip()
    if len(cleaned_reason) < MIN_REJECTION_REASON_LENGTH:
        raise AdminValidationError("Please provide a rejection reason (at least 3 characters).")
    if len(cleaned_reason) > MAX_REJECTION_REASON_LENGTH:
        raise AdminValidationError(f"Rejection reason must be {MAX_REJECTION_REASON_LENGTH} characters or fewer.")
    return _update_return_status(
        return_id,
        target_status="Rejected",
        admin_user_id=admin_user_id,
        rejection_reason=cleaned_reason,
        client=client,
    )


def collect_medicine_return(return_id: str, admin_user_id: str | None = None, *, client: Any | None = None) -> dict[str, Any]:
    """Mark an Approved medicine return request as Collected."""
    return _update_return_status(return_id, target_status="Collected", admin_user_id=admin_user_id, client=client)


def get_admin_analytics(*, client: Any | None = None) -> dict[str, Any]:
    """Compute live analytics from Supabase medicine_returns and users."""
    sb = _get_client(client)
    return_rows, _ = _select_returns(sb)
    user_rows = _select_users(sb)

    stats = compute_return_stats(return_rows)
    total = stats["total"]

    category_counts = Counter((r.get("category") or "Other") for r in return_rows)
    category_units: dict[str, int] = defaultdict(int)
    monthly_counts: dict[str, int] = defaultdict(int)
    total_units = 0
    collected_units = 0

    for row in return_rows:
        qty = int(row.get("quantity") or 0)
        cat = row.get("category") or "Other"
        total_units += qty
        category_units[cat] += qty
        if row.get("status") == "Collected":
            collected_units += qty
        created = row.get("created_at")
        if isinstance(created, str) and len(created) >= 7:
            monthly_counts[created[:7]] += 1

    categories = [
        {
            "name": cat,
            "count": category_counts.get(cat, 0),
            "units": category_units.get(cat, 0),
            "pct": round((category_counts.get(cat, 0) / total) * 100, 1) if total else 0.0,
        }
        for cat in MEDICINE_CATEGORIES
    ]

    status_breakdown = [
        {
            "name": st,
            "count": stats[st.lower()],
            "pct": round((stats[st.lower()] / total) * 100, 1) if total else 0.0,
        }
        for st in RETURN_STATUSES
    ]

    monthly = [
        {"month": m, "count": monthly_counts[m]}
        for m in sorted(monthly_counts.keys())[-6:]
    ]

    reviewed_total = stats["approved"] + stats["rejected"] + stats["collected"]
    approval_rate = round(((stats["approved"] + stats["collected"]) / reviewed_total) * 100, 1) if reviewed_total else 0.0
    collection_rate = round((stats["collected"] / (stats["approved"] + stats["collected"])) * 100, 1) if (stats["approved"] + stats["collected"]) else 0.0

    return {
        "stats": stats,
        "total_units": total_units,
        "collected_units": collected_units,
        "approval_rate": approval_rate,
        "collection_rate": collection_rate,
        "status_breakdown": status_breakdown,
        "categories": categories,
        "monthly": monthly,
        "total_students": sum(1 for u in user_rows if u.get("role") == "user"),
    }
