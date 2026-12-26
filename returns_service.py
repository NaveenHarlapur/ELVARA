"""Supabase service layer for ELVARA medicine return requests & image storage.

Provides validated, user-scoped CRUD helpers for `public.medicine_returns` and
secure private-bucket uploads / signed URLs for `medicine-images`.

Security guarantees:
  - Every read is scoped to the authenticated user's UUID (`user_id`).
  - Users can never supply or alter `status` (always initialized to 'Pending').
  - Image uploads validate extension, MIME type, size (<= 5 MB), and file
    magic bytes, rejecting executables, SVG, HTML, and spoofed files.
  - Stored object paths use random UUID filenames under `<user_id>/`.
  - Private bucket images are served exclusively via short-lived signed URLs.
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any

from supabase_config import (
    SupabaseConnectionError,
    SupabaseNotConfiguredError,
    detect_key_type,
    get_supabase_client,
    get_supabase_config,
)

logger = logging.getLogger(__name__)

RETURNS_TABLE = "medicine_returns"
RETURNS_COLUMNS = (
    "id, user_id, medicine_name, category, expiry_date, quantity, "
    "image_url, description, status, created_at, updated_at"
)

STORAGE_BUCKET = "medicine-images"
SIGNED_URL_EXPIRY_SECONDS = 3600  # 1 hour

MEDICINE_CATEGORIES: tuple[str, ...] = ("Tablet", "Capsule", "Syrup", "Injection", "Other")
RETURN_STATUSES: tuple[str, ...] = ("Pending", "Approved", "Rejected", "Collected")
DEFAULT_STATUS = "Pending"

MAX_NAME_LENGTH = 150
MAX_DESCRIPTION_LENGTH = 1000
MAX_QUANTITY = 10000
MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB

ALLOWED_IMAGE_EXTENSIONS: dict[str, str] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}

ALLOWED_MIME_TYPES: set[str] = {"image/jpeg", "image/png", "image/webp"}

FORBIDDEN_EXTENSIONS: set[str] = {
    ".exe", ".msi", ".bat", ".cmd", ".sh", ".ps1", ".py", ".js", ".php",
    ".jsp", ".asp", ".aspx", ".dll", ".so", ".bin", ".scr", ".com", ".vbs",
    ".jar", ".svg", ".html", ".htm", ".xml", ".zip", ".rar", ".7z", ".pdf",
}

_DATE_REGEX = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class ReturnServiceError(Exception):
    """Base exception for medicine return request operations."""


class ReturnValidationError(ReturnServiceError):
    """Raised when a return request form or image fails backend validation."""

    def __init__(self, message: str, *, field: str | None = None):
        super().__init__(message)
        self.field = field


class ReturnNotFoundError(ReturnServiceError):
    """Raised when a return request does not exist or is not owned by the user."""


class ImageUploadError(ReturnServiceError):
    """Raised when uploading or removing a packaging image fails."""


# ---------------------------------------------------------------------------
# Internal Helpers
# ---------------------------------------------------------------------------
def _validate_uuid(value: str, label: str = "ID") -> str:
    if not isinstance(value, str) or not value.strip():
        raise ReturnValidationError(f"A valid {label} is required.")
    try:
        return str(uuid.UUID(value.strip()))
    except (ValueError, AttributeError) as exc:
        raise ReturnValidationError(f"Invalid {label} format.") from exc


def _resolve_client(client: Any | None) -> Any:
    return client if client is not None else get_supabase_client()


def _extract_error_meta(exc: Exception) -> tuple[str | None, str]:
    code = getattr(exc, "code", None)
    message = getattr(exc, "message", None) or str(exc)
    return (str(code) if code is not None else None, str(message))


def _raise_for_supabase_error(exc: Exception, operation: str) -> None:
    if isinstance(exc, (ReturnServiceError, SupabaseNotConfiguredError, SupabaseConnectionError)):
        raise exc

    code, message = _extract_error_meta(exc)
    lowered = message.lower()

    if code == "42501" or "row-level security" in lowered or "permission denied" in lowered:
        _, key = get_supabase_config()
        key_type = detect_key_type(key)
        hint = (
            "RLS blocked this unauthenticated publishable-key request. "
            "Configure a backend-only secret key in .env during this hybrid auth phase."
            if key_type == "publishable"
            else "Check table/storage grants and RLS policies in sql/migrations/001_step4_medicine_returns.sql."
        )
        logger.warning("Supabase permission denied during %s (code=%s, key_type=%s)", operation, code, key_type)
        raise SupabaseConnectionError(f"Supabase access denied during {operation}. {hint}") from exc

    logger.warning(
        "Supabase error during %s (%s, code=%s): %s",
        operation,
        type(exc).__name__,
        code,
        message[:240],
    )
    if code == "23503":
        raise SupabaseConnectionError(
            "Your account profile could not be matched in Supabase (foreign key mismatch). Please try submitting again."
        ) from exc
    if code == "23514":
        raise ReturnValidationError(
            "One or more fields did not satisfy Supabase database constraints. Please check medicine name, category, quantity, and expiry date."
        ) from exc
    detail = f" (code {code})" if code else ""
    raise SupabaseConnectionError(
        f"Unable to complete {operation} in Supabase{detail}. Please check your .env credentials and try again."
    ) from exc


def _matches_image_signature(data: bytes, ext: str) -> bool:
    """Verify file magic bytes match the claimed image format (blocks spoofed files)."""
    if ext in (".jpg", ".jpeg"):
        return len(data) >= 3 and data[:3] == b"\xff\xd8\xff"
    if ext == ".png":
        return len(data) >= 8 and data[:8] == b"\x89PNG\r\n\x1a\n"
    if ext == ".webp":
        return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    return False


_REJECTION_MARKER_RE = re.compile(r"\n*\[Rejection Reason\]:\s*(.+?)\s*$", re.DOTALL)


def extract_rejection_reason(row: dict[str, Any]) -> tuple[str | None, str | None]:
    """Return (rejection_reason, clean_description) across pre- and post-migration schemas."""
    dedicated = (row.get("rejection_reason") or "").strip() if isinstance(row.get("rejection_reason"), str) else ""
    raw_desc = row.get("description") if isinstance(row.get("description"), str) else None
    if dedicated:
        return dedicated, raw_desc
    if raw_desc:
        match = _REJECTION_MARKER_RE.search(raw_desc)
        if match:
            reason = match.group(1).strip()
            cleaned_desc = raw_desc[: match.start()].strip() or None
            return reason, cleaned_desc
    return None, raw_desc


def _sanitize_return_row(row: dict[str, Any]) -> dict[str, Any]:
    """Return only approved columns and compute display-friendly formatted dates."""
    allowed = (
        "id",
        "user_id",
        "medicine_name",
        "category",
        "expiry_date",
        "quantity",
        "image_url",
        "description",
        "status",
        "rejection_reason",
        "reviewed_by",
        "reviewed_at",
        "collected_at",
        "created_at",
        "updated_at",
    )
    clean = {field: row.get(field) for field in allowed if field in row or field in (
        "id", "user_id", "medicine_name", "category", "expiry_date", "quantity",
        "image_url", "description", "status", "created_at", "updated_at",
    )}
    reason, clean_desc = extract_rejection_reason(row)
    clean["rejection_reason"] = reason
    clean["description"] = clean_desc
    clean["created_at_display"] = _format_timestamp(clean.get("created_at"))
    clean["updated_at_display"] = _format_timestamp(clean.get("updated_at"))
    clean["expiry_date_display"] = _format_date(clean.get("expiry_date"))
    clean["signed_image_url"] = None
    return clean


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
            d = date.fromisoformat(value[:10])
            return d.strftime("%d %b %Y")
        except ValueError:
            return value
    return str(value)


# ---------------------------------------------------------------------------
# Form & File Validation
# ---------------------------------------------------------------------------
def validate_return_form(form: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Validate medicine return request fields on the server side.

    Returns (cleaned_data, errors). Never accepts `user_id` or `status`.
    """
    errors: list[str] = []

    medicine_name = str(form.get("medicine_name", "")).strip()
    category = str(form.get("category", "")).strip()
    raw_quantity = str(form.get("quantity", "")).strip()
    raw_expiry = str(form.get("expiry_date", "")).strip()
    description = str(form.get("description", "")).strip()

    if not medicine_name:
        errors.append("Medicine name is required.")
    elif len(medicine_name) < 2:
        errors.append("Medicine name must be at least 2 characters long.")
    elif len(medicine_name) > MAX_NAME_LENGTH:
        errors.append(f"Medicine name must be {MAX_NAME_LENGTH} characters or fewer.")

    if not category:
        errors.append("Please select a medicine category.")
    elif category not in MEDICINE_CATEGORIES:
        errors.append("Please select a valid medicine category (Tablet, Capsule, Syrup, Injection, or Other).")

    quantity: int | None = None
    if not raw_quantity:
        errors.append("Quantity is required.")
    else:
        try:
            if "." in raw_quantity:
                raise ValueError("Quantity must be a whole number.")
            parsed_qty = int(raw_quantity)
            if parsed_qty <= 0:
                errors.append("Quantity must be a positive whole number greater than 0.")
            elif parsed_qty > MAX_QUANTITY:
                errors.append(f"Quantity must be {MAX_QUANTITY} or fewer per request.")
            else:
                quantity = parsed_qty
        except ValueError:
            errors.append("Quantity must be a positive whole number.")

    expiry_iso = ""
    if not raw_expiry:
        errors.append("Expiry date is required.")
    elif not _DATE_REGEX.match(raw_expiry):
        errors.append("Please enter a valid expiry date (YYYY-MM-DD).")
    else:
        try:
            parsed_date = date.fromisoformat(raw_expiry)
            expiry_iso = parsed_date.isoformat()
        except ValueError:
            errors.append("Please enter a valid calendar date for expiry.")

    if len(description) > MAX_DESCRIPTION_LENGTH:
        errors.append(f"Additional description must be {MAX_DESCRIPTION_LENGTH} characters or fewer.")

    cleaned = {
        "medicine_name": medicine_name,
        "category": category,
        "quantity": quantity,
        "expiry_date": expiry_iso,
        "description": description or None,
    }
    return cleaned, errors


def validate_image_file(file_storage: Any) -> dict[str, Any] | None:
    """Validate an optional uploaded Werkzeug FileStorage packaging image.

    Returns dict `{bytes, ext, content_type}` if a valid file was provided,
    or `None` if no file was selected. Raises ReturnValidationError otherwise.
    """
    if file_storage is None:
        return None

    filename = getattr(file_storage, "filename", "") or ""
    if not filename.strip():
        return None

    ext = Path(filename).suffix.lower()
    # Reject dangerous double-extensions such as photo.php.jpg or shell.exe.png
    suffixes = {s.lower() for s in Path(filename).suffixes}
    if ext in FORBIDDEN_EXTENSIONS or (suffixes & FORBIDDEN_EXTENSIONS):
        raise ReturnValidationError(
            "Executable, script, SVG, or archive files are not allowed. Upload a JPG, PNG, or WebP image.",
            field="packaging_image",
        )
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        raise ReturnValidationError(
            "Invalid image type. Please upload a JPG, JPEG, PNG, or WebP image.",
            field="packaging_image",
        )

    claimed_mime = (getattr(file_storage, "mimetype", "") or "").lower().strip()
    accepted_mimes = ALLOWED_MIME_TYPES | {"image/pjpeg", "image/x-png", "application/octet-stream"}
    if claimed_mime and claimed_mime not in accepted_mimes:
        raise ReturnValidationError(
            "Invalid image MIME type. Only JPG, PNG, and WebP images are accepted.",
            field="packaging_image",
        )

    # Read up to limit + 1 to detect oversized uploads safely without buffering huge payloads.
    file_storage.stream.seek(0)
    data = file_storage.stream.read(MAX_IMAGE_BYTES + 1)
    if not data:
        raise ReturnValidationError("The selected image file is empty.", field="packaging_image")
    if len(data) > MAX_IMAGE_BYTES:
        raise ReturnValidationError("Packaging image must be 5 MB or smaller.", field="packaging_image")

    if not _matches_image_signature(data, ext):
        raise ReturnValidationError(
            "The uploaded file does not appear to be a valid JPG, PNG, or WebP image.",
            field="packaging_image",
        )

    return {
        "bytes": data,
        "ext": ".jpg" if ext == ".jpeg" else ext,
        "content_type": ALLOWED_IMAGE_EXTENSIONS[ext],
    }


# ---------------------------------------------------------------------------
# Supabase Storage Helpers (`medicine-images` private bucket)
# ---------------------------------------------------------------------------
def upload_medicine_image(
    user_id: str,
    image_bytes: bytes,
    ext: str,
    content_type: str,
    *,
    client: Any | None = None,
) -> str:
    """Upload a validated packaging image under `<user_id>/<uuid><ext>`.

    Returns the relative storage object path (stored in `medicine_returns.image_url`).
    """
    owner_id = _validate_uuid(user_id, "user ID")
    normalized_ext = ext.lower()
    if normalized_ext not in ALLOWED_IMAGE_EXTENSIONS:
        raise ReturnValidationError("Unsupported image extension.", field="packaging_image")
    if content_type not in ALLOWED_MIME_TYPES:
        raise ReturnValidationError("Unsupported image content type.", field="packaging_image")
    if len(image_bytes) > MAX_IMAGE_BYTES:
        raise ReturnValidationError("Packaging image must be 5 MB or smaller.", field="packaging_image")

    object_path = f"{owner_id}/{uuid.uuid4().hex}{normalized_ext}"

    try:
        sb = _resolve_client(client)
        sb.storage.from_(STORAGE_BUCKET).upload(
            path=object_path,
            file=image_bytes,
            file_options={"content-type": content_type, "upsert": "false"},
        )
    except Exception as exc:
        if isinstance(exc, (SupabaseNotConfiguredError, SupabaseConnectionError, ReturnValidationError)):
            raise exc
        code, message = _extract_error_meta(exc)
        logger.warning("Storage upload failed (%s, code=%s): %s", type(exc).__name__, code, message[:160])
        if code == "42501" or "row-level security" in message.lower() or "unauthorized" in message.lower():
            raise ImageUploadError(
                "Supabase Storage denied image upload. Verify the 'medicine-images' bucket policies "
                "and backend SUPABASE_KEY configuration."
            ) from exc
        if "not found" in message.lower() and "bucket" in message.lower():
            raise ImageUploadError(
                "Storage bucket 'medicine-images' does not exist yet. Run sql/migrations/001_step4_medicine_returns.sql."
            ) from exc
        raise ImageUploadError("Could not upload the packaging image to Supabase Storage.") from exc

    return object_path


def delete_medicine_image(object_path: str, *, client: Any | None = None) -> None:
    """Best-effort cleanup of an uploaded image (e.g., if DB insert fails)."""
    if not object_path:
        return
    try:
        sb = _resolve_client(client)
        sb.storage.from_(STORAGE_BUCKET).remove([object_path])
    except Exception as exc:
        logger.warning("Could not remove orphaned image '%s': %s", object_path, type(exc).__name__)


def create_signed_image_url(
    object_path: str | None,
    *,
    expires_in: int = SIGNED_URL_EXPIRY_SECONDS,
    client: Any | None = None,
) -> str | None:
    """Generate a short-lived signed URL for a private packaging image."""
    if not object_path:
        return None
    # Pass through if an external HTTPS URL was stored manually.
    if object_path.startswith("https://") or object_path.startswith("http://"):
        return object_path

    try:
        sb = _resolve_client(client)
        res = sb.storage.from_(STORAGE_BUCKET).create_signed_url(object_path, expires_in)
    except Exception as exc:
        logger.warning("Failed to generate signed URL for '%s': %s", object_path, type(exc).__name__)
        return None

    if isinstance(res, dict):
        return res.get("signedURL") or res.get("signedUrl") or res.get("signed_url")
    return None


# ---------------------------------------------------------------------------
# Database Operations (User-Scoped)
# ---------------------------------------------------------------------------
def create_medicine_return(
    *,
    user_id: str,
    medicine_name: str,
    category: str,
    expiry_date: str,
    quantity: int,
    description: str | None = None,
    image_url: str | None = None,
    client: Any | None = None,
) -> dict[str, Any]:
    """Create a new medicine return request with initial status strictly set to 'Pending'."""
    owner_id = _validate_uuid(user_id, "user ID")
    cleaned, errors = validate_return_form(
        {
            "medicine_name": medicine_name,
            "category": category,
            "expiry_date": expiry_date,
            "quantity": quantity,
            "description": description or "",
        }
    )
    if errors:
        raise ReturnValidationError(errors[0])

    payload = {
        "user_id": owner_id,
        "medicine_name": cleaned["medicine_name"],
        "category": cleaned["category"],
        "expiry_date": cleaned["expiry_date"],
        "quantity": cleaned["quantity"],
        "description": cleaned["description"],
        "image_url": image_url,
        "status": DEFAULT_STATUS,
    }

    try:
        sb = _resolve_client(client)
        response = sb.table(RETURNS_TABLE).insert(payload).execute()
    except Exception as exc:
        _raise_for_supabase_error(exc, "create_medicine_return")

    rows = response.data or []
    if not rows:
        raise SupabaseConnectionError("Medicine return was submitted but no record was returned.")
    return _sanitize_return_row(rows[0])


def list_user_medicine_returns(
    user_id: str,
    *,
    status: str | None = None,
    limit: int | None = None,
    client: Any | None = None,
) -> list[dict[str, Any]]:
    """Return medicine return requests strictly owned by `user_id`, newest first."""
    owner_id = _validate_uuid(user_id, "user ID")
    if status is not None and status not in RETURN_STATUSES:
        raise ReturnValidationError(f"Unsupported status filter: {status!r}")

    try:
        sb = _resolve_client(client)
        query = (
            sb.table(RETURNS_TABLE)
            .select(RETURNS_COLUMNS)
            .eq("user_id", owner_id)
        )
        if status is not None:
            query = query.eq("status", status)
        query = query.order("created_at", desc=True)
        if limit is not None:
            query = query.limit(limit)
        response = query.execute()
    except Exception as exc:
        _raise_for_supabase_error(exc, "list_user_medicine_returns")

    return [_sanitize_return_row(row) for row in (response.data or [])]


def get_user_medicine_return(
    user_id: str,
    return_id: str,
    *,
    include_signed_url: bool = True,
    client: Any | None = None,
) -> dict[str, Any] | None:
    """Fetch a single medicine return ONLY if owned by `user_id`, else None."""
    owner_id = _validate_uuid(user_id, "user ID")
    req_id = _validate_uuid(return_id, "request ID")

    try:
        sb = _resolve_client(client)
        response = (
            sb.table(RETURNS_TABLE)
            .select(RETURNS_COLUMNS)
            .eq("id", req_id)
            .eq("user_id", owner_id)
            .limit(1)
            .execute()
        )
    except Exception as exc:
        _raise_for_supabase_error(exc, "get_user_medicine_return")

    rows = response.data or []
    if not rows:
        return None

    record = _sanitize_return_row(rows[0])
    if include_signed_url and record.get("image_url"):
        record["signed_image_url"] = create_signed_image_url(
            record["image_url"],
            client=client,
        )
    return record


def compute_return_stats(records: list[dict[str, Any]]) -> dict[str, int]:
    """Compute dashboard summary counts from a user's return records."""
    stats = {
        "total": len(records),
        "pending": 0,
        "approved": 0,
        "rejected": 0,
        "collected": 0,
    }
    for item in records:
        status = item.get("status")
        if status == "Pending":
            stats["pending"] += 1
        elif status == "Approved":
            stats["approved"] += 1
        elif status == "Rejected":
            stats["rejected"] += 1
        elif status == "Collected":
            stats["collected"] += 1
    return stats
