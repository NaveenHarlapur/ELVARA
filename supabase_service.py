"""Supabase database service layer for ELVARA user profiles.

Provides validated, reusable CRUD helpers backed by Supabase PostgreSQL.
During Phase 3, SQLite continues to handle password authentication and Flask
sessions while user profiles (never passwords or password hashes) are synced
to and retrieved from Supabase.

This module is structured so routes and auth flows stay decoupled from the
underlying PostgREST client, making a future migration to Supabase Auth easy.
"""

from __future__ import annotations

import logging
import re
import uuid
from typing import Any

from supabase_config import (
    SupabaseConnectionError,
    SupabaseNotConfiguredError,
    detect_key_type,
    get_supabase_client,
    get_supabase_config,
)

logger = logging.getLogger(__name__)

USERS_TABLE = "users"
USER_PROFILE_COLUMNS = "id, full_name, email, phone, role, created_at, updated_at"
VALID_ROLES = ("user", "admin")

_EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_ALLOWED_REGEX = re.compile(r"^[0-9+\-\s()]+$")
_MAX_NAME_LENGTH = 120


class SupabaseServiceError(Exception):
    """Base error for Supabase database service operations."""


class SupabaseValidationError(SupabaseServiceError):
    """Raised when profile input fails server-side validation."""


class DuplicateProfileError(SupabaseServiceError):
    """Raised when inserting a profile whose ID or email already exists."""


class ProfileNotFoundError(SupabaseServiceError):
    """Raised when an expected user profile does not exist in Supabase."""


# ---------------------------------------------------------------------------
# Input Validation Helpers
# ---------------------------------------------------------------------------
def _validate_uuid(user_id: str) -> str:
    """Validate and return a canonical UUID string."""
    if not isinstance(user_id, str) or not user_id.strip():
        raise SupabaseValidationError("A valid UUID user ID is required.")
    try:
        return str(uuid.UUID(user_id.strip()))
    except (ValueError, AttributeError) as exc:
        raise SupabaseValidationError(f"Invalid UUID format: {user_id!r}") from exc


def _validate_full_name(full_name: str) -> str:
    """Validate and normalize full_name."""
    if not isinstance(full_name, str):
        raise SupabaseValidationError("Full name must be text.")
    cleaned = full_name.strip()
    if len(cleaned) < 2:
        raise SupabaseValidationError("Full name must be at least 2 characters long.")
    if len(cleaned) > _MAX_NAME_LENGTH:
        raise SupabaseValidationError(f"Full name must be at most {_MAX_NAME_LENGTH} characters long.")
    return cleaned


def _validate_email(email: str) -> str:
    """Validate and lowercase email address."""
    if not isinstance(email, str):
        raise SupabaseValidationError("Email address must be text.")
    cleaned = email.strip().lower()
    if not _EMAIL_REGEX.match(cleaned):
        raise SupabaseValidationError("Please provide a valid email address.")
    return cleaned


def _validate_phone(phone: str) -> str:
    """Validate phone number characters and digit count (10–15 digits)."""
    if not isinstance(phone, str):
        raise SupabaseValidationError("Phone number must be text.")
    cleaned = phone.strip()
    digits = re.sub(r"\D", "", cleaned)
    if not _PHONE_ALLOWED_REGEX.match(cleaned) or not (10 <= len(digits) <= 15):
        raise SupabaseValidationError("Please provide a valid phone number (10 to 15 digits).")
    return cleaned


def _validate_role(role: str) -> str:
    """Validate allowed ELVARA roles."""
    if role not in VALID_ROLES:
        raise SupabaseValidationError(f"Unsupported role: {role!r}")
    return role


# ---------------------------------------------------------------------------
# Error Translation
# ---------------------------------------------------------------------------
def _extract_error_meta(exc: Exception) -> tuple[str | None, str]:
    """Safely extract PostgREST/Postgres error code and message if available."""
    code = getattr(exc, "code", None)
    message = getattr(exc, "message", None) or str(exc)
    return (str(code) if code is not None else None, str(message))


def _raise_for_supabase_error(exc: Exception, operation: str) -> None:
    """Convert SDK, PostgREST, and network errors into clean domain exceptions."""
    if isinstance(exc, (SupabaseServiceError, SupabaseNotConfiguredError, SupabaseConnectionError)):
        raise exc

    code, message = _extract_error_meta(exc)

    # Unique constraint violation (email or primary key)
    if code == "23505" or "duplicate key value" in message.lower():
        raise DuplicateProfileError("A user profile with this email or ID already exists.") from exc

    # Permission denied / RLS rejection
    if code == "42501" or "row-level security" in message.lower() or "permission denied" in message.lower():
        _, key = get_supabase_config()
        key_type = detect_key_type(key)
        if key_type == "publishable":
            hint = (
                "RLS blocked this unauthenticated publishable-key request. "
                "For this hybrid SQLite-auth phase, configure a backend-only secret key "
                "in .env (never in frontend code), or migrate login to Supabase Auth."
            )
        else:
            hint = "Check table grants and Row Level Security policies in sql/schema.sql."
        logger.warning("Supabase permission denied during %s (code=%s, key_type=%s)", operation, code, key_type)
        raise SupabaseConnectionError(f"Supabase access denied during {operation}. {hint}") from exc

    # Network / transport / API errors
    logger.warning(
        "Supabase error during %s (%s, code=%s): %s",
        operation,
        type(exc).__name__,
        code,
        message[:240],
    )
    detail = f" (code {code})" if code else ""
    raise SupabaseConnectionError(
        f"Unable to reach Supabase during {operation}{detail}. Please check connectivity and .env credentials."
    ) from exc


def _resolve_client(client: Any | None) -> Any:
    """Return an explicitly passed client or the configured singleton client."""
    return client if client is not None else get_supabase_client()


def _sanitize_profile(row: dict[str, Any]) -> dict[str, Any]:
    """Return only approved non-sensitive profile columns."""
    allowed = ("id", "full_name", "email", "phone", "role", "created_at", "updated_at")
    return {field: row.get(field) for field in allowed if field in row}


# ---------------------------------------------------------------------------
# Reusable User Profile Operations
# ---------------------------------------------------------------------------
def create_user_profile(
    *,
    full_name: str,
    email: str,
    phone: str,
    user_id: str | None = None,
    role: str = "user",
    client: Any | None = None,
) -> dict[str, Any]:
    """Create a user profile record in Supabase `public.users`.

    Passwords and password hashes are intentionally NOT accepted by this function.

    Raises:
        SupabaseValidationError: On invalid input fields.
        DuplicateProfileError: If a profile with the same ID or email exists.
        SupabaseNotConfiguredError: If SUPABASE_URL/SUPABASE_KEY are unset.
        SupabaseConnectionError: On network, permission/RLS, or API errors.
    """
    normalized_id = _validate_uuid(user_id) if user_id is not None else str(uuid.uuid4())
    payload = {
        "id": normalized_id,
        "full_name": _validate_full_name(full_name),
        "email": _validate_email(email),
        "phone": _validate_phone(phone),
        "role": _validate_role(role),
    }

    try:
        sb = _resolve_client(client)
        response = sb.table(USERS_TABLE).insert(payload).execute()
    except Exception as exc:
        _raise_for_supabase_error(exc, "create_user_profile")

    rows = response.data or []
    if not rows:
        # Some PostgREST configurations omit returning rows on minimal preference.
        fetched = get_user_profile_by_id(normalized_id, client=client)
        if fetched is not None:
            return fetched
        raise SupabaseConnectionError("Profile creation succeeded but returned no record.")

    return _sanitize_profile(rows[0])


def get_user_profile_by_id(
    user_id: str,
    *,
    client: Any | None = None,
) -> dict[str, Any] | None:
    """Fetch a single user profile from Supabase by UUID, or None if missing.

    Raises:
        SupabaseValidationError: If user_id is not a valid UUID.
        SupabaseNotConfiguredError: If SUPABASE_URL/SUPABASE_KEY are unset.
        SupabaseConnectionError: On network, permission/RLS, or API errors.
    """
    normalized_id = _validate_uuid(user_id)

    try:
        sb = _resolve_client(client)
        response = (
            sb.table(USERS_TABLE)
            .select(USER_PROFILE_COLUMNS)
            .eq("id", normalized_id)
            .limit(1)
            .execute()
        )
    except Exception as exc:
        _raise_for_supabase_error(exc, "get_user_profile_by_id")

    rows = response.data or []
    if not rows:
        return None
    return _sanitize_profile(rows[0])


def get_user_profile_by_email(
    email: str,
    *,
    client: Any | None = None,
) -> dict[str, Any] | None:
    """Fetch a single user profile from Supabase by email, or None if missing."""
    normalized_email = _validate_email(email)

    try:
        sb = _resolve_client(client)
        response = (
            sb.table(USERS_TABLE)
            .select(USER_PROFILE_COLUMNS)
            .eq("email", normalized_email)
            .limit(1)
            .execute()
        )
    except Exception as exc:
        _raise_for_supabase_error(exc, "get_user_profile_by_email")

    rows = response.data or []
    if not rows:
        return None
    return _sanitize_profile(rows[0])


def update_user_profile(
    user_id: str,
    *,
    full_name: str | None = None,
    phone: str | None = None,
    client: Any | None = None,
) -> dict[str, Any]:
    """Update editable profile details (`full_name`, `phone`) for a user.

    Intentionally excludes `id`, `email`, and `role` so callers cannot modify
    another account's identity or escalate privileges through profile updates.

    Raises:
        SupabaseValidationError: If UUID is invalid, no fields provided, or
            field values fail validation.
        ProfileNotFoundError: If no profile matches `user_id`.
        SupabaseNotConfiguredError: If SUPABASE_URL/SUPABASE_KEY are unset.
        SupabaseConnectionError: On network, permission/RLS, or API errors.
    """
    normalized_id = _validate_uuid(user_id)
    updates: dict[str, Any] = {}

    if full_name is not None:
        updates["full_name"] = _validate_full_name(full_name)
    if phone is not None:
        updates["phone"] = _validate_phone(phone)

    if not updates:
        raise SupabaseValidationError("Provide at least one field to update (full_name or phone).")

    try:
        sb = _resolve_client(client)
        response = (
            sb.table(USERS_TABLE)
            .update(updates)
            .eq("id", normalized_id)
            .execute()
        )
    except Exception as exc:
        _raise_for_supabase_error(exc, "update_user_profile")

    rows = response.data or []
    if not rows:
        raise ProfileNotFoundError(f"No user profile found for id={normalized_id}.")
    return _sanitize_profile(rows[0])


def user_profile_exists(
    user_id: str,
    *,
    client: Any | None = None,
) -> bool:
    """Return True if a user profile with the given UUID exists in Supabase.

    Raises:
        SupabaseValidationError: If user_id is not a valid UUID.
        SupabaseNotConfiguredError: If SUPABASE_URL/SUPABASE_KEY are unset.
        SupabaseConnectionError: On network, permission/RLS, or API errors.
    """
    normalized_id = _validate_uuid(user_id)

    try:
        sb = _resolve_client(client)
        response = (
            sb.table(USERS_TABLE)
            .select("id")
            .eq("id", normalized_id)
            .limit(1)
            .execute()
        )
    except Exception as exc:
        _raise_for_supabase_error(exc, "user_profile_exists")

    return bool(response.data)


def check_supabase_connection(*, client: Any | None = None) -> dict[str, Any]:
    """Perform a lightweight connectivity probe without leaking credentials."""
    url, key = get_supabase_config()
    result: dict[str, Any] = {
        "configured": bool(url and key),
        "connected": False,
        "key_type": detect_key_type(key),
        "rls_blocked": False,
        "error": None,
    }

    if not result["configured"]:
        result["error"] = "SUPABASE_URL or SUPABASE_KEY is not configured."
        return result

    try:
        sb = _resolve_client(client)
        sb.table(USERS_TABLE).select("id").limit(1).execute()
        result["connected"] = True
    except SupabaseNotConfiguredError as exc:
        result["error"] = str(exc)
    except Exception as exc:
        code, message = _extract_error_meta(exc)
        if code == "42501" or "row-level security" in message.lower() or "permission denied" in message.lower():
            result["rls_blocked"] = True
            result["error"] = "Reached Supabase, but RLS denied unauthenticated access to public.users."
        else:
            result["error"] = f"Connection check failed ({type(exc).__name__})."

    return result
