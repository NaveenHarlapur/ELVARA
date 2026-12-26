"""OCR scanning blueprint for ELVARA (Step 5).

Routes (all require an authenticated Flask session):
  - GET  /ocr        : Upload & scan medicine packaging image (JPG, JPEG, PNG)
  - POST /ocr/scan   : Run OpenCV preprocessing + Tesseract OCR in temp storage
                       Returns structured JSON for AJAX/fetch requests, or
                       renders scan.html for standard form POST fallback.
  - POST /ocr/verify : Validate user-edited fields and hand off to /returns/new
  - POST /ocr/clear  : Clear any pending OCR draft from the session

Security rules:
  - OCR output is NEVER submitted automatically as a medicine return request.
  - Temporary files are automatically cleaned up by ocr_service.
  - Server filesystem paths are never exposed in responses or flash messages.
  - Users must explicitly review and verify all extracted details.
"""

from __future__ import annotations

import logging
import re
from datetime import date
from typing import Any

from flask import (
    Blueprint,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from auth import load_current_user, student_required, validate_csrf
from ocr_service import (
    OCRServiceError,
    OCRValidationError,
    TesseractUnavailableError,
    is_tesseract_available,
    scan_medicine_image,
    validate_ocr_image,
)

logger = logging.getLogger(__name__)
ocr_bp = Blueprint("ocr", __name__, url_prefix="/ocr")

VERIFY_NOTICE_TEXT = (
    "Please verify all extracted details against the original medicine packaging before continuing."
)

_DATE_REGEX = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _wants_json() -> bool:
    """Return True when the caller prefers a JSON response (fetch / AJAX)."""
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return True
    accept = request.headers.get("Accept", "")
    return "application/json" in accept and "text/html" not in accept


def _empty_result() -> dict[str, Any]:
    return {
        "medicine_name": "",
        "expiry_date": "",
        "expiry_date_display": "",
        "expiry_month_only": False,
        "mfg_date": "",
        "mfg_date_display": "",
        "batch_number": "",
        "raw_text": "",
        "confidence": None,
        "quality_label": "",
        "warnings": [],
    }


def _scan_error_response(
    user: Any,
    message: str,
    status_code: int,
    *,
    tesseract_ready: bool,
    include_empty_result: bool = False,
) -> Any:
    """Return a clean JSON error for AJAX callers or HTML template fallback."""
    if _wants_json():
        return (
            jsonify(
                {
                    "ok": False,
                    "error": message,
                    "tesseract_ready": tesseract_ready,
                }
            ),
            status_code,
        )
    return (
        render_template(
            "ocr/scan.html",
            user=user,
            tesseract_ready=tesseract_ready,
            result=_empty_result() if include_empty_result else None,
            errors=[message],
            verify_notice=VERIFY_NOTICE_TEXT,
        ),
        status_code,
    )


@ocr_bp.route("", methods=["GET"])
@ocr_bp.route("/", methods=["GET"])
@student_required
def scan_page() -> Any:
    """Render the OCR packaging scanner page."""
    user = load_current_user()
    return render_template(
        "ocr/scan.html",
        user=user,
        tesseract_ready=is_tesseract_available(),
        result=None,
        errors=[],
        verify_notice=VERIFY_NOTICE_TEXT,
    )


@ocr_bp.route("/scan", methods=["POST"])
def scan_image() -> Any:
    """Validate an uploaded JPG/JPEG/PNG image and run local Tesseract OCR."""
    wants_json = _wants_json()
    logger.info(
        "OCR request [start]: method=%s wants_json=%s files=%s content_type=%s",
        request.method,
        wants_json,
        list(request.files.keys()),
        request.content_type,
    )

    user = load_current_user()
    if user is None:
        logger.warning("OCR request [auth]: unauthenticated request rejected.")
        if wants_json:
            return jsonify({"ok": False, "error": "Please log in to scan medicine packaging."}), 401
        flash("Please log in to access that page.", "warning")
        return redirect(url_for("auth.login", next=url_for("ocr.scan_page")))
    if user.get("role") == "admin":
        if wants_json:
            return jsonify({"ok": False, "error": "OCR scanning is restricted to student accounts."}), 403
        return redirect(url_for("admin_dashboard"))

    if not validate_csrf():
        logger.warning("OCR request [csrf]: invalid or missing CSRF token.")
        return _scan_error_response(
            user,
            "Your session expired. Please refresh the page and try scanning again.",
            400,
            tesseract_ready=is_tesseract_available(),
        )

    file_storage = request.files.get("ocr_image")
    if file_storage is not None:
        logger.info(
            "OCR request [file]: name=%r mimetype=%r",
            file_storage.filename,
            file_storage.mimetype,
        )
    else:
        logger.warning("OCR request [file]: 'ocr_image' field missing from request.files.")

    try:
        validated = validate_ocr_image(file_storage)
        logger.info(
            "OCR request [validated]: ext=%s content_type=%s bytes=%d",
            validated["ext"],
            validated["content_type"],
            len(validated["bytes"]),
        )
    except OCRValidationError as exc:
        logger.warning("OCR request [validation_error]: %s", exc)
        return _scan_error_response(
            user,
            str(exc),
            400,
            tesseract_ready=is_tesseract_available(),
        )

    try:
        result = scan_medicine_image(validated["bytes"], validated["ext"])
    except TesseractUnavailableError as exc:
        logger.error("OCR request [tesseract_unavailable]: %s", exc)
        return _scan_error_response(
            user,
            str(exc),
            503,
            tesseract_ready=False,
            include_empty_result=True,
        )
    except OCRServiceError as exc:
        logger.error("OCR request [service_error]: %s", exc)
        return _scan_error_response(
            user,
            str(exc),
            422,
            tesseract_ready=is_tesseract_available(),
            include_empty_result=True,
        )
    except Exception:
        logger.exception("OCR request [unexpected_error]: unhandled exception during scan.")
        return _scan_error_response(
            user,
            "An unexpected error occurred while scanning this image. Please check the server logs and try again.",
            500,
            tesseract_ready=is_tesseract_available(),
            include_empty_result=True,
        )

    summary_message = (
        "No readable text was detected in this photo. Please try a clearer image or fill in the fields manually below."
        if not result.get("raw_text")
        else "Scan complete. Please verify all extracted details against the original medicine packaging before continuing."
    )
    summary_level = "warning" if not result.get("raw_text") else "info"

    if wants_json:
        return (
            jsonify(
                {
                    "ok": True,
                    "message": summary_message,
                    "level": summary_level,
                    "tesseract_ready": True,
                    "result": result,
                    "verify_notice": VERIFY_NOTICE_TEXT,
                }
            ),
            200,
        )

    flash(summary_message, summary_level)
    return render_template(
        "ocr/scan.html",
        user=user,
        tesseract_ready=True,
        result=result,
        errors=[],
        verify_notice=VERIFY_NOTICE_TEXT,
    )


@ocr_bp.route("/verify", methods=["POST"])
@student_required
def verify_and_continue() -> Any:
    """Save user-verified OCR fields in session and redirect to the existing return form."""
    user = load_current_user()
    errors: list[str] = []

    if not validate_csrf():
        errors.append("Your session expired. Please verify and continue again.")
        return (
            render_template(
                "ocr/scan.html",
                user=user,
                tesseract_ready=is_tesseract_available(),
                result=_empty_result(),
                errors=errors,
                verify_notice=VERIFY_NOTICE_TEXT,
            ),
            400,
        )

    medicine_name = request.form.get("medicine_name", "").strip()
    expiry_date = request.form.get("expiry_date", "").strip()
    mfg_date = request.form.get("mfg_date", "").strip()
    batch_number = request.form.get("batch_number", "").strip().upper()[:40]

    if medicine_name and len(medicine_name) > 150:
        errors.append("Medicine name must be 150 characters or fewer.")

    if expiry_date:
        if not _DATE_REGEX.match(expiry_date):
            errors.append("Expiry date must use a valid date (YYYY-MM-DD).")
        else:
            try:
                date.fromisoformat(expiry_date)
            except ValueError:
                errors.append("Expiry date is not a valid calendar date.")

    if mfg_date:
        if not _DATE_REGEX.match(mfg_date):
            errors.append("Manufacturing date must use a valid date (YYYY-MM-DD).")
        else:
            try:
                date.fromisoformat(mfg_date)
            except ValueError:
                errors.append("Manufacturing date is not a valid calendar date.")

    if mfg_date and expiry_date and not errors and expiry_date < mfg_date:
        errors.append("Expiry date cannot be earlier than the manufacturing date. Please check the packaging.")

    if errors:
        result = _empty_result()
        result.update(
            {
                "medicine_name": medicine_name,
                "expiry_date": expiry_date,
                "mfg_date": mfg_date,
                "batch_number": batch_number,
                "quality_label": "Manual Review",
            }
        )
        return (
            render_template(
                "ocr/scan.html",
                user=user,
                tesseract_ready=is_tesseract_available(),
                result=result,
                errors=errors,
                verify_notice=VERIFY_NOTICE_TEXT,
            ),
            400,
        )

    session["ocr_prefill"] = {
        "medicine_name": medicine_name,
        "expiry_date": expiry_date,
        "mfg_date": mfg_date,
        "batch_number": batch_number,
    }
    flash(
        "Verified scan details transferred to the medicine return form. "
        "Please complete category, quantity, and any remaining fields.",
        "success",
    )
    return redirect(url_for("returns.new_request"))


@ocr_bp.route("/clear", methods=["POST"])
@student_required
def clear_prefill() -> Any:
    """Clear any saved OCR prefill draft."""
    if validate_csrf():
        session.pop("ocr_prefill", None)
    return redirect(url_for("ocr.scan_page"))
