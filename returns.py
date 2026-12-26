"""Medicine return request blueprint for ELVARA (Step 4).

Routes (all require an authenticated Flask session):
  - GET/POST /returns/new         : Submit a new medicine return request
  - GET      /returns             : My Requests list & status filtering
  - GET      /returns/<return_id> : Request details, status tracker & packaging image

Security rules:
  - User identity is ALWAYS resolved from the authenticated Flask session.
  - Any `user_id` or `status` field tampered into a form POST is ignored.
  - Users can only view their own requests (other users' IDs return 404).
  - Status transitions are reserved for Admin functionality (Step 6).
"""

from __future__ import annotations

import logging
from typing import Any

from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    render_template_string,
    request,
    session,
    url_for,
)

from auth import load_current_user, student_required, validate_csrf
from database import set_user_supabase_id
from returns_service import (
    MEDICINE_CATEGORIES,
    RETURN_STATUSES,
    ImageUploadError,
    ReturnValidationError,
    compute_return_stats,
    create_medicine_return,
    delete_medicine_image,
    get_user_medicine_return,
    list_user_medicine_returns,
    upload_medicine_image,
    validate_image_file,
    validate_return_form,
)
from supabase_config import (
    SupabaseConnectionError,
    SupabaseNotConfiguredError,
    is_supabase_configured,
)
from supabase_service import (
    DuplicateProfileError,
    create_user_profile,
    get_user_profile_by_email,
    user_profile_exists,
)

logger = logging.getLogger(__name__)
returns_bp = Blueprint("returns", __name__, url_prefix="/returns")

SAFETY_NOTICE_TEXT = (
    "ELVARA helps coordinate responsible medicine returns. "
    "Expiry-date and medicine identification information does not "
    "determine whether a medicine is safe to use."
)


def _render_not_found() -> tuple[str, int]:
    """Render a clean 404 response without revealing whether another user's request exists."""
    template = """
    {% extends "base.html" %}
    {% block title %}Request Not Found — ELVARA{% endblock %}
    {% block content %}
    <section class="not-found">
      <div class="container not-found__inner">
        <p class="eyebrow"><span class="eyebrow__rule" aria-hidden="true"></span>Error 404</p>
        <h1 class="not-found__title">Return request not found.</h1>
        <p class="not-found__body">
          This medicine return request does not exist or belongs to another account.
        </p>
        <div class="hero__actions">
          <a href="{{ url_for('returns.my_requests') }}" class="btn btn--primary">Back to My Requests</a>
          <a href="{{ url_for('dashboard') }}" class="btn btn--soft">Go to Dashboard</a>
        </div>
      </div>
    </section>
    {% endblock %}
    """
    return render_template_string(template), 404


def _ensure_profile_synced(local_user: dict[str, Any]) -> str:
    """Ensure the authenticated user's profile row exists in Supabase before FK insert.

    Returns the canonical Supabase user UUID (re-linking SQLite if the email
    already exists in Supabase under a prior UUID).
    """
    supabase_id = local_user.get("supabase_id")
    if not supabase_id:
        raise SupabaseConnectionError("Your account is missing a linked Supabase profile ID.")
    if user_profile_exists(supabase_id):
        return supabase_id
    try:
        created = create_user_profile(
            user_id=supabase_id,
            full_name=local_user["full_name"],
            email=local_user["email"],
            phone=local_user["phone"],
            role=local_user.get("role", "user"),
        )
        return str(created.get("id") or supabase_id)
    except DuplicateProfileError:
        existing = get_user_profile_by_email(local_user["email"])
        if existing and existing.get("id"):
            canonical_id = str(existing["id"])
            set_user_supabase_id(current_app.config["DATABASE"], local_user["id"], canonical_id)
            local_user["supabase_id"] = canonical_id
            logger.info("Re-linked local user_id=%s to existing Supabase profile=%s", local_user["id"], canonical_id)
            return canonical_id
        raise


@returns_bp.route("", methods=["GET"])
@returns_bp.route("/", methods=["GET"])
@student_required
def my_requests() -> Any:
    """Display all medicine return requests owned by the current user."""
    local_user = load_current_user()
    assert local_user is not None

    selected_status = request.args.get("status", "").strip()
    if selected_status not in RETURN_STATUSES:
        selected_status = ""

    all_requests: list[dict[str, Any]] = []
    filtered_requests: list[dict[str, Any]] = []
    notice: str | None = None

    supabase_id = local_user.get("supabase_id")
    if not supabase_id:
        notice = "Your local account is not yet linked to a Supabase profile."
    else:
        try:
            all_requests = list_user_medicine_returns(supabase_id)
            filtered_requests = (
                [r for r in all_requests if r.get("status") == selected_status]
                if selected_status
                else all_requests
            )
        except SupabaseNotConfiguredError:
            notice = "Supabase credentials are not configured yet. Set SUPABASE_URL and SUPABASE_KEY in .env to view your cloud return requests."
        except SupabaseConnectionError as exc:
            logger.warning("Failed to list returns for id=%s: %s", supabase_id, exc)
            notice = "Unable to load your return requests from Supabase right now. Please try again shortly."

    stats = compute_return_stats(all_requests)
    return render_template(
        "returns/list.html",
        user=local_user,
        requests=filtered_requests,
        stats=stats,
        statuses=RETURN_STATUSES,
        selected_status=selected_status,
        notice=notice,
        safety_notice=SAFETY_NOTICE_TEXT,
    )


@returns_bp.route("/new", methods=["GET", "POST"])
@student_required
def new_request() -> Any:
    """Display and process the Medicine Return Request submission form."""
    local_user = load_current_user()
    assert local_user is not None

    form_data: dict[str, str] = {
        "medicine_name": "",
        "category": "",
        "quantity": "",
        "expiry_date": "",
        "description": "",
    }
    errors: list[str] = []
    ocr_meta: dict[str, str] | None = None

    if request.method == "GET":
        prefill = session.pop("ocr_prefill", None)
        if isinstance(prefill, dict):
            form_data["medicine_name"] = str(prefill.get("medicine_name", "")).strip()
            form_data["expiry_date"] = str(prefill.get("expiry_date", "")).strip()
            mfg = str(prefill.get("mfg_date", "")).strip()
            batch = str(prefill.get("batch_number", "")).strip()
            ocr_meta = {
                "mfg_date": mfg,
                "batch_number": batch,
            }
            # Offer helpful optional reference note only when extra fields were verified
            extra_notes = []
            if mfg:
                extra_notes.append(f"MFG: {mfg}")
            if batch:
                extra_notes.append(f"Batch: {batch}")
            if extra_notes:
                form_data["description"] = " | ".join(extra_notes)

    if request.method == "POST":
        logger.info(
            "Return submit [start]: user_id=%s supabase_id=%s form_keys=%s file_keys=%s",
            local_user.get("id"),
            local_user.get("supabase_id"),
            [k for k in request.form.keys() if k != "csrf_token"],
            list(request.files.keys()),
        )

        if not validate_csrf():
            logger.warning("Return submit [csrf]: invalid CSRF token.")
            errors.append("Your session expired. Please submit the form again.")
            flash(errors[0], "error")
            return (
                render_template(
                    "returns/new.html",
                    user=local_user,
                    categories=MEDICINE_CATEGORIES,
                    form_data=form_data,
                    errors=errors,
                    supabase_configured=is_supabase_configured(),
                    safety_notice=SAFETY_NOTICE_TEXT,
                ),
                400,
            )

        # Explicitly extract only allowed fields (ignore any tampered user_id / status!)
        form_data = {
            "medicine_name": request.form.get("medicine_name", "").strip(),
            "category": request.form.get("category", "").strip(),
            "quantity": request.form.get("quantity", "").strip(),
            "expiry_date": request.form.get("expiry_date", "").strip(),
            "description": request.form.get("description", "").strip(),
        }

        cleaned, errors = validate_return_form(form_data)

        validated_image: dict[str, Any] | None = None
        if "packaging_image" in request.files:
            try:
                validated_image = validate_image_file(request.files["packaging_image"])
            except ReturnValidationError as exc:
                errors.append(str(exc))

        if errors:
            logger.warning("Return submit [validation_error]: %s", errors)
            flash(errors[0], "error")
            return (
                render_template(
                    "returns/new.html",
                    user=local_user,
                    categories=MEDICINE_CATEGORIES,
                    form_data=form_data,
                    errors=errors,
                    supabase_configured=is_supabase_configured(),
                    safety_notice=SAFETY_NOTICE_TEXT,
                ),
                400,
            )

        supabase_id = local_user.get("supabase_id")
        if not supabase_id:
            errors.append("Your account is not linked to Supabase yet. Please register a new account or contact an administrator.")
            logger.error("Return submit [no_supabase_id]: user_id=%s", local_user.get("id"))
            flash(errors[0], "error")
            return (
                render_template(
                    "returns/new.html",
                    user=local_user,
                    categories=MEDICINE_CATEGORIES,
                    form_data=form_data,
                    errors=errors,
                    supabase_configured=is_supabase_configured(),
                    safety_notice=SAFETY_NOTICE_TEXT,
                ),
                503,
            )

        uploaded_path: str | None = None
        try:
            canonical_user_id = _ensure_profile_synced(local_user)
            logger.info("Return submit [profile_ok]: supabase_id=%s", canonical_user_id)

            if validated_image is not None:
                uploaded_path = upload_medicine_image(
                    canonical_user_id,
                    validated_image["bytes"],
                    validated_image["ext"],
                    validated_image["content_type"],
                )
                logger.info("Return submit [image_uploaded]: path=%s", uploaded_path)

            created = create_medicine_return(
                user_id=canonical_user_id,
                medicine_name=cleaned["medicine_name"],
                category=cleaned["category"],
                expiry_date=cleaned["expiry_date"],
                quantity=cleaned["quantity"],
                description=cleaned["description"],
                image_url=uploaded_path,
            )
            logger.info(
                "Return submit [saved]: id=%s user_id=%s status=%s",
                created.get("id"),
                canonical_user_id,
                created.get("status"),
            )
        except SupabaseNotConfiguredError as exc:
            if uploaded_path:
                delete_medicine_image(uploaded_path)
            logger.error("Return submit [not_configured]: %s", exc)
            errors.append(str(exc))
            flash(errors[0], "error")
            return (
                render_template(
                    "returns/new.html",
                    user=local_user,
                    categories=MEDICINE_CATEGORIES,
                    form_data=form_data,
                    errors=errors,
                    supabase_configured=False,
                    safety_notice=SAFETY_NOTICE_TEXT,
                ),
                503,
            )
        except (ImageUploadError, ReturnValidationError, SupabaseConnectionError) as exc:
            if uploaded_path:
                delete_medicine_image(uploaded_path)
            logger.warning("Return submit [failed]: id=%s error=%s", supabase_id, exc)
            errors.append(str(exc))
            flash(errors[0], "error")
            return (
                render_template(
                    "returns/new.html",
                    user=local_user,
                    categories=MEDICINE_CATEGORIES,
                    form_data=form_data,
                    errors=errors,
                    supabase_configured=is_supabase_configured(),
                    safety_notice=SAFETY_NOTICE_TEXT,
                ),
                502,
            )
        except Exception:
            if uploaded_path:
                delete_medicine_image(uploaded_path)
            logger.exception("Return submit [unexpected_error]: id=%s", supabase_id)
            errors.append("An unexpected error occurred while saving your return request. Please check the Flask terminal logs.")
            flash(errors[0], "error")
            return (
                render_template(
                    "returns/new.html",
                    user=local_user,
                    categories=MEDICINE_CATEGORIES,
                    form_data=form_data,
                    errors=errors,
                    supabase_configured=is_supabase_configured(),
                    safety_notice=SAFETY_NOTICE_TEXT,
                ),
                500,
            )

        flash(f"Return request for '{created['medicine_name']}' submitted with status Pending.", "success")
        return redirect(url_for("returns.request_detail", return_id=created["id"]))

    return render_template(
        "returns/new.html",
        user=local_user,
        categories=MEDICINE_CATEGORIES,
        form_data=form_data,
        errors=errors,
        ocr_meta=ocr_meta,
        supabase_configured=is_supabase_configured(),
        safety_notice=SAFETY_NOTICE_TEXT,
    )


@returns_bp.route("/<return_id>", methods=["GET"])
@student_required
def request_detail(return_id: str) -> Any:
    """View full details, status timeline, and packaging image for an owned request."""
    local_user = load_current_user()
    assert local_user is not None

    supabase_id = local_user.get("supabase_id")
    if not supabase_id:
        return _render_not_found()

    try:
        record = get_user_medicine_return(supabase_id, return_id, include_signed_url=True)
    except ReturnValidationError:
        return _render_not_found()
    except SupabaseNotConfiguredError:
        flash("Supabase credentials are not configured; unable to retrieve this request.", "warning")
        return redirect(url_for("returns.my_requests"))
    except SupabaseConnectionError as exc:
        logger.warning("Could not load return %s for id=%s: %s", return_id, supabase_id, exc)
        flash("Unable to reach Supabase right now. Please try again shortly.", "warning")
        return redirect(url_for("returns.my_requests"))

    if record is None:
        return _render_not_found()

    return render_template(
        "returns/detail.html",
        user=local_user,
        item=record,
        safety_notice=SAFETY_NOTICE_TEXT,
    )
