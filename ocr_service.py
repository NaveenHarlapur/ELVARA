"""OCR preprocessing, Tesseract extraction, and packaging text parser for ELVARA.

Extracts candidate medicine details (medicine name, expiry date, manufacturing
date, and batch number) from packaging photos using OpenCV + Pillow +
pytesseract (local Tesseract OCR — no paid external APIs).

Security & accuracy guarantees:
  - Validates JPG, JPEG, and PNG files strictly (extension, MIME, size <= 5 MB,
    magic bytes, and Pillow decode check).
  - Runs OCR inside an auto-cleaned temporary directory with no persistent
    image copies on disk.
  - Never exposes server filesystem paths in error messages or responses.
  - Never confuses MFG/MFD/PKD dates with EXP/Expiry/Use Before dates.
  - Never claims OCR output is guaranteed or medically verified; low-confidence
    or ambiguous fields are left blank for manual entry.
"""

from __future__ import annotations

import calendar
import logging
import os
import re
import shutil
import tempfile
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

logger = logging.getLogger(__name__)

MAX_OCR_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_IMAGE_PIXELS = 25_000_000  # Protect against decompression bombs
MIN_TARGET_DIMENSION = 1000
MAX_TARGET_DIMENSION = 2400

ALLOWED_OCR_EXTENSIONS: dict[str, str] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
}
ALLOWED_OCR_MIME_TYPES: set[str] = {"image/jpeg", "image/png"}
FORBIDDEN_EXTENSIONS: set[str] = {
    ".exe", ".msi", ".bat", ".cmd", ".sh", ".ps1", ".py", ".js", ".php",
    ".jsp", ".asp", ".aspx", ".dll", ".so", ".bin", ".scr", ".com", ".vbs",
    ".jar", ".svg", ".html", ".htm", ".xml", ".zip", ".rar", ".7z", ".pdf",
    ".webp", ".gif", ".bmp", ".tiff",
}

_DEFAULT_WINDOWS_TESSERACT = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
_COMMON_WINDOWS_TESSERACT_PATHS: tuple[str, ...] = (
    _DEFAULT_WINDOWS_TESSERACT,
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
)

Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS


class OCRServiceError(Exception):
    """Base exception for OCR scanning failures."""


class OCRValidationError(OCRServiceError):
    """Raised when an uploaded image fails format, size, or safety checks."""


class TesseractUnavailableError(OCRServiceError):
    """Raised when the local Tesseract OCR executable or library is missing."""


# ---------------------------------------------------------------------------
# Tesseract Discovery & Configuration
# ---------------------------------------------------------------------------
def find_tesseract_executable() -> str | None:
    """Locate the Tesseract executable via env var, verified Windows path, or PATH."""
    env_cmd = os.environ.get("TESSERACT_CMD", "").strip().strip('"')
    if env_cmd and Path(env_cmd).is_file():
        return env_cmd

    if Path(_DEFAULT_WINDOWS_TESSERACT).is_file():
        return _DEFAULT_WINDOWS_TESSERACT

    on_path = shutil.which("tesseract")
    if on_path:
        return on_path

    local_app = os.environ.get("LOCALAPPDATA", "")
    candidates = list(_COMMON_WINDOWS_TESSERACT_PATHS)
    if local_app:
        candidates.append(str(Path(local_app) / "Programs" / "Tesseract-OCR" / "tesseract.exe"))

    for candidate in candidates:
        if Path(candidate).is_file():
            return candidate
    return None


def configure_pytesseract(pytesseract_mod: Any) -> str:
    """Explicitly configure pytesseract.tesseract_cmd and verify English data."""
    tesseract_exe = find_tesseract_executable()
    if not tesseract_exe:
        logger.error("OCR config failed: Tesseract executable not found.")
        raise TesseractUnavailableError(
            "Tesseract OCR is not installed or not configured on this computer. "
            "Install Tesseract OCR and set TESSERACT_CMD in your .env file."
        )

    pytesseract_mod.pytesseract.tesseract_cmd = tesseract_exe
    logger.info("OCR config: using Tesseract executable at configured path.")

    try:
        langs = pytesseract_mod.get_languages(config="")
    except pytesseract_mod.TesseractNotFoundError as exc:
        logger.error("OCR config failed: TesseractNotFoundError during language check.")
        raise TesseractUnavailableError(
            "Tesseract OCR executable could not be launched by pytesseract."
        ) from exc
    except pytesseract_mod.TesseractError as exc:
        logger.error("OCR config failed: TesseractError checking languages: %s", exc)
        raise OCRServiceError(
            "Tesseract OCR failed while checking installed language data."
        ) from exc

    if langs and "eng" not in langs:
        logger.error("OCR config failed: English ('eng') traineddata missing. Found: %s", langs)
        raise TesseractUnavailableError(
            "Tesseract OCR English language data ('eng') is missing. "
            "Reinstall Tesseract OCR with English language support enabled."
        )

    logger.info("OCR config: verified languages=%s", langs)
    return tesseract_exe


def is_tesseract_available() -> bool:
    """Return True when pytesseract, OpenCV, Tesseract binary, and 'eng' data work."""
    try:
        import cv2  # noqa: F401
        import pytesseract
    except ImportError:
        return False
    exe = find_tesseract_executable()
    if not exe:
        return False
    try:
        pytesseract.pytesseract.tesseract_cmd = exe
        langs = pytesseract.get_languages(config="")
        return (not langs) or ("eng" in langs)
    except Exception as exc:
        logger.warning("Tesseract availability check failed: %s", type(exc).__name__)
        return False


# ---------------------------------------------------------------------------
# File Validation (JPG, JPEG, PNG only)
# ---------------------------------------------------------------------------
def _matches_jpg_or_png_signature(data: bytes, ext: str) -> bool:
    if ext in (".jpg", ".jpeg"):
        return len(data) >= 3 and data[:3] == b"\xff\xd8\xff"
    if ext == ".png":
        return len(data) >= 8 and data[:8] == b"\x89PNG\r\n\x1a\n"
    return False


def validate_ocr_image(file_storage: Any) -> dict[str, Any]:
    """Validate an uploaded image strictly for OCR (JPG, JPEG, PNG only, <= 5 MB)."""
    if file_storage is None:
        raise OCRValidationError("Please choose a medicine packaging image to scan.")

    filename = (getattr(file_storage, "filename", "") or "").strip()
    if not filename:
        raise OCRValidationError("Please choose a medicine packaging image to scan.")

    suffixes = {s.lower() for s in Path(filename).suffixes}
    ext = Path(filename).suffix.lower()
    if ext in FORBIDDEN_EXTENSIONS or (suffixes & FORBIDDEN_EXTENSIONS):
        raise OCRValidationError(
            "Unsupported file type. Upload a JPG, JPEG, or PNG packaging image only."
        )
    if ext not in ALLOWED_OCR_EXTENSIONS:
        raise OCRValidationError(
            "Only JPG, JPEG, and PNG images are accepted for OCR scanning."
        )

    claimed_mime = (getattr(file_storage, "mimetype", "") or "").lower().strip()
    accepted_mimes = ALLOWED_OCR_MIME_TYPES | {
        "image/pjpeg",
        "image/x-png",
        "application/octet-stream",
    }
    if claimed_mime and claimed_mime not in accepted_mimes:
        raise OCRValidationError(
            "Invalid image MIME type. Only JPG, JPEG, and PNG images are accepted."
        )

    file_storage.stream.seek(0)
    data = file_storage.stream.read(MAX_OCR_IMAGE_BYTES + 1)
    if not data:
        raise OCRValidationError("The uploaded image file is empty.")
    if len(data) > MAX_OCR_IMAGE_BYTES:
        raise OCRValidationError("Image size must be 5 MB or smaller.")

    if not _matches_jpg_or_png_signature(data, ext):
        raise OCRValidationError(
            "The uploaded file does not appear to be a valid JPG or PNG image."
        )

    # Confirm image can be safely decoded by Pillow.
    from io import BytesIO

    try:
        with Image.open(BytesIO(data)) as img:
            img.verify()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise OCRValidationError(
            "The uploaded image could not be decoded. Please upload a clear JPG or PNG photo."
        ) from exc

    return {
        "bytes": data,
        "ext": ".jpg" if ext == ".jpeg" else ext,
        "content_type": ALLOWED_OCR_EXTENSIONS[ext],
    }


# ---------------------------------------------------------------------------
# Image Preprocessing (OpenCV + Pillow)
# ---------------------------------------------------------------------------
def preprocess_image_for_ocr(image_bytes: bytes) -> dict[str, Any]:
    """Preprocess packaging image bytes for better OCR accuracy.

    Steps:
      1. Fix EXIF orientation with Pillow.
      2. Resize low-resolution images up (or huge images down) safely.
      3. Detect blur / darkness for user-facing quality tips.
      4. Convert to grayscale.
      5. Enhance contrast via CLAHE.
      6. Reduce noise via bilateral filter (preserves crisp printed edges).
      7. Build adaptive-threshold and Otsu-threshold binary candidates.
    """
    from io import BytesIO
    import cv2

    notes: list[str] = []

    with Image.open(BytesIO(image_bytes)) as pil_img:
        pil_img = ImageOps.exif_transpose(pil_img)
        if pil_img.mode not in ("RGB", "L"):
            pil_img = pil_img.convert("RGB")
        elif pil_img.mode == "L":
            pil_img = pil_img.convert("RGB")
        rgb = np.array(pil_img)

    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    height, width = bgr.shape[:2]

    # Resize low-resolution images up or huge images down.
    longest = max(height, width)
    shortest = min(height, width)
    if longest < MIN_TARGET_DIMENSION or shortest < 600:
        scale = min(MAX_TARGET_DIMENSION / max(longest, 1), 2.5)
        if scale > 1.05:
            bgr = cv2.resize(bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
            notes.append("Image resolution was enhanced before scanning.")
    elif longest > MAX_TARGET_DIMENSION:
        scale = MAX_TARGET_DIMENSION / float(longest)
        bgr = cv2.resize(bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)

    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)

    # Quality heuristics (non-blocking guidance only).
    brightness = float(np.mean(gray))
    blur_score = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    if brightness < 65:
        notes.append("The photo appears dark; try brighter, even lighting if details are missing.")
    elif brightness > 235:
        notes.append("The photo appears overexposed or washed out; reduce glare if details are missing.")
    if blur_score < 60:
        notes.append("The photo may be slightly blurry; hold the camera steady if text looks inaccurate.")

    # Contrast enhancement (CLAHE handles uneven foil reflections well).
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    contrasted = clahe.apply(gray)

    # Edge-preserving noise reduction.
    denoised = cv2.bilateralFilter(contrasted, d=7, sigmaColor=55, sigmaSpace=55)

    # Adaptive Gaussian thresholding handles shadows across curved blister strips.
    adaptive = cv2.adaptiveThreshold(
        denoised,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        blockSize=31,
        C=11,
    )

    # Otsu thresholding fallback works well on clean matte boxes.
    _, otsu = cv2.threshold(denoised, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)

    return {
        "gray": denoised,
        "adaptive": adaptive,
        "otsu": otsu,
        "notes": notes,
        "brightness": round(brightness, 1),
        "blur_score": round(blur_score, 1),
    }


def _maybe_correct_orientation(gray_img: np.ndarray, pytesseract_mod: Any) -> tuple[np.ndarray, bool]:
    """Rotate image if Tesseract OSD detects a clear 90/180/270 degree tilt."""
    import cv2

    try:
        osd = pytesseract_mod.image_to_osd(gray_img, output_type=pytesseract_mod.Output.DICT)
        rotate = int(osd.get("rotate", 0))
        confidence = float(osd.get("orientation_conf", 0.0))
    except Exception:
        return gray_img, False

    if confidence < 2.0 or rotate not in (90, 180, 270):
        return gray_img, False

    if rotate == 90:
        return cv2.rotate(gray_img, cv2.ROTATE_90_CLOCKWISE), True
    if rotate == 180:
        return cv2.rotate(gray_img, cv2.ROTATE_180), True
    return cv2.rotate(gray_img, cv2.ROTATE_90_COUNTERCLOCKWISE), True


def _run_tesseract_with_confidence(img: np.ndarray, pytesseract_mod: Any) -> tuple[str, float]:
    """Extract text and mean word confidence (0..100) using Tesseract."""
    if img is None or img.size == 0:
        raise OCRServiceError("Image preprocessing produced an empty image.")

    config = "--oem 3 --psm 6"
    data = pytesseract_mod.image_to_data(
        img,
        lang="eng",
        output_type=pytesseract_mod.Output.DICT,
        config=config,
    )
    texts = data.get("text", [])
    confs = data.get("conf", [])
    lines_idx = (data.get("block_num", []), data.get("par_num", []), data.get("line_num", []))

    line_map: dict[tuple[int, int, int], list[str]] = {}
    valid_confs: list[float] = []

    for i, word in enumerate(texts):
        cleaned = (word or "").strip()
        if not cleaned:
            continue
        try:
            conf_val = float(confs[i])
        except (ValueError, TypeError, IndexError):
            conf_val = -1.0
        if conf_val >= 0:
            valid_confs.append(conf_val)
        key = (
            int(lines_idx[0][i]) if i < len(lines_idx[0]) else 0,
            int(lines_idx[1][i]) if i < len(lines_idx[1]) else 0,
            int(lines_idx[2][i]) if i < len(lines_idx[2]) else 0,
        )
        line_map.setdefault(key, []).append(cleaned)

    reconstructed_lines = [" ".join(words) for words in line_map.values()]
    raw_text = "\n".join(reconstructed_lines).strip()
    avg_conf = round(sum(valid_confs) / len(valid_confs), 1) if valid_confs else 0.0
    return raw_text, avg_conf


def confidence_label(score: float) -> str:
    """Convert numeric confidence (0..100) into a plain-language quality label."""
    if score >= 75:
        return "High"
    if score >= 45:
        return "Moderate"
    if score > 0:
        return "Low"
    return "Unreadable"


# ---------------------------------------------------------------------------
# Medicine Packaging Text Parser (pure Python, unit-testable)
# ---------------------------------------------------------------------------
_MONTH_MAP: dict[str, int] = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

_MONTH_NAMES_RE = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)

_EXP_LABEL_RE = re.compile(
    r"\b(?:exp(?:iry)?\.?\s*(?:date|dt\.?)?|use\s+before|use\s+by|best\s+before|e\.?\s*d\.?)\b",
    re.IGNORECASE,
)
_MFG_LABEL_RE = re.compile(
    r"\b(?:mfg\.?\s*(?:date|dt\.?)?|mfd\.?\s*(?:date|dt\.?)?|manf\.?\s*(?:date|dt\.?)?|manufactured|pkd\.?\s*(?:date|dt\.?)?|m\.?\s*d\.?|date\s+of\s+mfg)\b",
    re.IGNORECASE,
)
_BATCH_LABEL_RE = re.compile(
    r"\b(?:batch(?:\s*no\.?|\s*#)?|b\.?\s*no\.?|bno\.?|lot(?:\s*no\.?|\s*#)?)\s*[:.\-#]?\s*([A-Z0-9][A-Z0-9\-/]{2,19})",
    re.IGNORECASE,
)

# Date pattern candidates (ordered from most specific to least specific).
_DATE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("dmy", re.compile(r"\b(\d{1,2})[/.\-\s](\d{1,2})[/.\-\s](\d{4})\b")),
    ("ymd", re.compile(r"\b(\d{4})[/.\-](\d{1,2})[/.\-](\d{1,2})\b")),
    ("dmy2", re.compile(r"\b(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2})\b")),
    ("dmony", re.compile(rf"\b(\d{{1,2}})[\s/.\-]*({_MONTH_NAMES_RE})[\s/.\-,]*(\d{{2,4}})\b", re.IGNORECASE)),
    ("mony", re.compile(rf"\b({_MONTH_NAMES_RE})[\s/.\-,]*(\d{{4}}|\d{{2}})\b", re.IGNORECASE)),
    ("my", re.compile(r"\b(\d{1,2})[/.\-\s](\d{4}|\d{2})\b")),
)

_BOILERPLATE_RE = re.compile(
    r"\b(?:mrp|rs\.?|inr|batch|lot|b\.?\s*no|mfg|mfd|exp|expiry|use\s+before|best\s+before|"
    r"pkd|store\s+(?:in|below|at)|keep\s+out\s+of|schedule\s+[a-z0-9]|caution|warning|"
    r"prescription|not\s+to\s+be\s+sold|retail\s+price|inclusive\s+of|all\s+taxes|"
    r"manufactured\s+by|marketed\s+by|registered\s+trademark|dosage|directions|composition|"
    r"each\s+(?:film|tablet|capsule|5\s*ml)|contains|excipients|colours?|for\s+external|"
    r"protect\s+from|moisture|light|www\.|http|@\w|lic\.?\s*no)\b",
    re.IGNORECASE,
)

_MED_HINT_RE = re.compile(
    r"\b(?:\d+(?:\.\d+)?\s*(?:mg|mcg|g|ml|iu|%)|tablets?|capsules?|syrup|injection|suspension|"
    r"drops?|ointment|cream|gel|ip|bp|usp|sr|xr|er|dt)\b",
    re.IGNORECASE,
)

_BATCH_FALSE_POSITIVES = {"DATE", "EXP", "MFG", "MFD", "MRP", "USE", "BEFORE", "ONLY", "PACK", "SEE"}


def _expand_year(raw_year: int) -> int | None:
    if 1990 <= raw_year <= 2099:
        return raw_year
    if 0 <= raw_year <= 99:
        return 2000 + raw_year
    return None


def _normalize_date_match(kind: str, groups: tuple[str, ...]) -> tuple[str, str, bool] | None:
    """Return (iso_yyyy_mm_dd, display_str, is_month_only) or None if invalid."""
    try:
        if kind == "dmy":
            day, month, year = int(groups[0]), int(groups[1]), _expand_year(int(groups[2]))
            if year is None or not (1 <= month <= 12):
                return None
            parsed = date(year, month, day)
            return parsed.isoformat(), parsed.strftime("%d/%m/%Y"), False

        if kind == "ymd":
            year, month, day = _expand_year(int(groups[0])), int(groups[1]), int(groups[2])
            if year is None or not (1 <= month <= 12):
                return None
            parsed = date(year, month, day)
            return parsed.isoformat(), parsed.strftime("%d/%m/%Y"), False

        if kind == "dmy2":
            day, month, year = int(groups[0]), int(groups[1]), _expand_year(int(groups[2]))
            if year is None or not (1 <= month <= 12):
                return None
            parsed = date(year, month, day)
            return parsed.isoformat(), parsed.strftime("%d/%m/%Y"), False

        if kind == "dmony":
            day = int(groups[0])
            month = _MONTH_MAP.get(groups[1].lower())
            year = _expand_year(int(groups[2]))
            if month is None or year is None:
                return None
            parsed = date(year, month, day)
            return parsed.isoformat(), parsed.strftime("%d %b %Y"), False

        if kind == "mony":
            month = _MONTH_MAP.get(groups[0].lower())
            year = _expand_year(int(groups[1]))
            if month is None or year is None:
                return None
            last_day = calendar.monthrange(year, month)[1]
            parsed = date(year, month, last_day)
            return parsed.isoformat(), parsed.strftime("%b %Y"), True

        if kind == "my":
            month = int(groups[0])
            year = _expand_year(int(groups[1]))
            if year is None or not (1 <= month <= 12):
                return None
            last_day = calendar.monthrange(year, month)[1]
            parsed = date(year, month, last_day)
            return parsed.isoformat(), f"{month:02d}/{year}", True
    except ValueError:
        return None
    return None


def _find_dates_with_spans(text: str) -> list[dict[str, Any]]:
    """Find non-overlapping valid dates in a single line with character spans."""
    found: list[dict[str, Any]] = []
    occupied: list[tuple[int, int]] = []

    for kind, pattern in _DATE_PATTERNS:
        for match in pattern.finditer(text):
            start, end = match.span()
            if any(start < o_end and end > o_start for o_start, o_end in occupied):
                continue
            normalized = _normalize_date_match(kind, match.groups())
            if normalized is None:
                continue
            iso_val, display_val, month_only = normalized
            found.append(
                {
                    "start": start,
                    "end": end,
                    "iso": iso_val,
                    "display": display_val,
                    "month_only": month_only,
                }
            )
            occupied.append((start, end))

    found.sort(key=lambda item: item["start"])
    return found


def _extract_dates_by_label(lines: list[str]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Extract EXP and MFG dates carefully without ever confusing the two."""
    exp_date: dict[str, Any] | None = None
    mfg_date: dict[str, Any] | None = None

    for idx, line in enumerate(lines):
        # Collect keyword markers on this line with their start/end positions.
        markers: list[tuple[str, int, int]] = []
        for m in _EXP_LABEL_RE.finditer(line):
            markers.append(("EXP", m.start(), m.end()))
        for m in _MFG_LABEL_RE.finditer(line):
            markers.append(("MFG", m.start(), m.end()))

        if not markers:
            continue

        markers.sort(key=lambda x: x[1])
        line_dates = _find_dates_with_spans(line)

        # Associate each date on the line strictly with its nearest preceding marker.
        for d in line_dates:
            preceding = [mk for mk in markers if mk[2] <= d["start"] + 1]
            if not preceding:
                continue
            kind = preceding[-1][0]
            if kind == "EXP" and exp_date is None:
                exp_date = d
            elif kind == "MFG" and mfg_date is None:
                mfg_date = d

        # Handle two-line labels (e.g., line i = "EXP DATE:", line i+1 = "08/2027").
        if idx + 1 < len(lines):
            next_line = lines[idx + 1]
            next_has_marker = bool(_EXP_LABEL_RE.search(next_line) or _MFG_LABEL_RE.search(next_line))
            if not next_has_marker and len(markers) == 1 and not line_dates:
                next_dates = _find_dates_with_spans(next_line)
                if next_dates:
                    kind = markers[0][0]
                    if kind == "EXP" and exp_date is None:
                        exp_date = next_dates[0]
                    elif kind == "MFG" and mfg_date is None:
                        mfg_date = next_dates[0]

    return exp_date, mfg_date


def _extract_batch_number(lines: list[str]) -> str:
    """Extract batch / lot code from packaging lines."""
    for line in lines:
        match = _BATCH_LABEL_RE.search(line)
        if not match:
            continue
        candidate = match.group(1).strip(" .:-/").upper()
        if candidate in _BATCH_FALSE_POSITIVES:
            continue
        if len(candidate) >= 3 and any(ch.isalnum() for ch in candidate):
            return candidate
    return ""


def _extract_medicine_name(lines: list[str]) -> str:
    """Heuristically choose the most likely medicine name line (conservative)."""
    best_line = ""
    best_score = -1

    for idx, raw_line in enumerate(lines[:10]):
        line = re.sub(r"^[^A-Za-z0-9]+|[^A-Za-z0-9)%]+$", "", raw_line).strip()
        if len(line) < 3 or len(line) > 85:
            continue
        if _BOILERPLATE_RE.search(line):
            continue
        if _EXP_LABEL_RE.search(line) or _MFG_LABEL_RE.search(line) or _BATCH_LABEL_RE.search(line):
            continue

        alpha_count = sum(1 for ch in line if ch.isalpha())
        if alpha_count < 3:
            continue
        # Skip mostly-numeric barcode/date lines.
        if alpha_count / max(len(line), 1) < 0.35:
            continue

        score = 0
        # Prefer lines near the top of packaging.
        score += max(0, 6 - idx)
        # Prefer lines with dosage/form hints (e.g., 500 mg, Tablets IP).
        if _MED_HINT_RE.search(line):
            score += 5
        # Prefer clean letter-heavy product names of realistic length.
        if 4 <= len(line) <= 45:
            score += 3
        # Slight penalty for overly noisy punctuation.
        noise = sum(1 for ch in line if ch in "|~`^_\\{}[]<>")
        score -= noise * 2

        if score > best_score:
            best_score = score
            best_line = re.sub(r"\s{2,}", " ", line)

    return best_line if best_score >= 4 else ""


def parse_medicine_fields(raw_text: str) -> dict[str, Any]:
    """Parse structured fields conservatively from OCR raw text."""
    lines = [ln.strip() for ln in (raw_text or "").splitlines() if ln.strip()]
    exp_info, mfg_info = _extract_dates_by_label(lines)

    warnings: list[str] = []
    if not lines:
        warnings.append("No readable text was detected. Please enter the details manually.")

    medicine_name = _extract_medicine_name(lines)
    if not medicine_name and lines:
        warnings.append("Medicine name could not be identified confidently. Please enter it manually.")

    expiry_iso = exp_info["iso"] if exp_info else ""
    expiry_display = exp_info["display"] if exp_info else ""
    expiry_month_only = bool(exp_info["month_only"]) if exp_info else False
    if not exp_info and lines:
        warnings.append(
            "Expiry date (EXP / Use Before) was not confidently found. Please enter it manually."
        )
    elif expiry_month_only:
        warnings.append(
            f"Label showed month/year ({expiry_display}); date field is set to the end of that month—please double-check against the package."
        )

    mfg_iso = mfg_info["iso"] if mfg_info else ""
    mfg_display = mfg_info["display"] if mfg_info else ""
    batch_number = _extract_batch_number(lines)

    return {
        "medicine_name": medicine_name,
        "expiry_date": expiry_iso,
        "expiry_date_display": expiry_display,
        "expiry_month_only": expiry_month_only,
        "mfg_date": mfg_iso,
        "mfg_date_display": mfg_display,
        "batch_number": batch_number,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# End-to-End Scan Pipeline
# ---------------------------------------------------------------------------
def scan_medicine_image(image_bytes: bytes, ext: str) -> dict[str, Any]:
    """Preprocess an image and extract structured medicine details with Tesseract.

    Processes strictly in memory / auto-deleted temporary directory.
    """
    try:
        import cv2
        import pytesseract
    except ImportError as exc:
        logger.error("OCR Python dependency missing: %s", exc)
        raise TesseractUnavailableError(
            "OCR dependencies (pytesseract / OpenCV) are not installed on the server. "
            "Run: pip install -r requirements.txt"
        ) from exc

    configure_pytesseract(pytesseract)

    # Run inside a temporary directory that is automatically deleted on exit.
    with tempfile.TemporaryDirectory(prefix="elvara_ocr_") as tmp_dir:
        tmp_path = Path(tmp_dir) / f"input{ext}"
        tmp_path.write_bytes(image_bytes)
        logger.info("OCR stage [preprocess]: temp input written (%d bytes, ext=%s)", len(image_bytes), ext)

        # Read back from the secure temporary file for preprocessing.
        safe_bytes = tmp_path.read_bytes()
        prep = preprocess_image_for_ocr(safe_bytes)
        if prep["gray"] is None or prep["gray"].size == 0:
            raise OCRServiceError("OpenCV preprocessing failed to produce a valid image.")
        logger.info(
            "OCR stage [preprocess]: done shape=%s brightness=%s blur=%s notes=%d",
            prep["gray"].shape,
            prep["brightness"],
            prep["blur_score"],
            len(prep["notes"]),
        )

        # Attempt orientation correction when Tesseract OSD is confident.
        gray_img, rotated = _maybe_correct_orientation(prep["gray"], pytesseract)
        if rotated:
            # Re-run thresholding on rotated image.
            adaptive_img = cv2.adaptiveThreshold(
                gray_img, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 11
            )
            _, otsu_img = cv2.threshold(gray_img, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            prep["notes"].append("Image orientation was automatically corrected.")
            logger.info("OCR stage [osd]: orientation corrected.")
        else:
            adaptive_img = prep["adaptive"]
            otsu_img = prep["otsu"]

        # Try adaptive thresholding first, then Otsu, choosing the stronger result.
        try:
            logger.info("OCR stage [tesseract]: running adaptive pass (lang=eng).")
            text_a, conf_a = _run_tesseract_with_confidence(adaptive_img, pytesseract)
            logger.info("OCR stage [tesseract]: adaptive chars=%d conf=%.1f", len(text_a), conf_a)

            logger.info("OCR stage [tesseract]: running otsu pass (lang=eng).")
            text_b, conf_b = _run_tesseract_with_confidence(otsu_img, pytesseract)
            logger.info("OCR stage [tesseract]: otsu chars=%d conf=%.1f", len(text_b), conf_b)
        except pytesseract.TesseractNotFoundError as exc:
            logger.exception("TesseractNotFoundError during OCR scan.")
            raise TesseractUnavailableError(
                "Tesseract OCR executable could not be found or executed."
            ) from exc
        except pytesseract.TesseractError as exc:
            logger.exception("TesseractError during OCR scan.")
            raise OCRServiceError(
                "Tesseract OCR encountered an error while reading this image. "
                "Please ensure English ('eng') language data is installed and try a clearer JPG or PNG."
            ) from exc
        except Exception as exc:
            logger.exception("Unexpected error during Tesseract execution.")
            raise OCRServiceError(
                "Could not process this image with OCR. Please try a clearer JPG or PNG photo."
            ) from exc

    def _quality_score(txt: str, conf: float) -> float:
        alnum = sum(1 for ch in txt if ch.isalnum())
        return alnum * max(conf, 1.0)

    if _quality_score(text_b, conf_b) > _quality_score(text_a, conf_a):
        raw_text, confidence, chosen_pass = text_b, conf_b, "otsu"
    else:
        raw_text, confidence, chosen_pass = text_a, conf_a, "adaptive"

    parsed = parse_medicine_fields(raw_text)
    quality = confidence_label(confidence)
    all_warnings = list(dict.fromkeys([*prep["notes"], *parsed["warnings"]]))
    logger.info(
        "OCR stage [complete]: pass=%s chars=%d conf=%.1f quality=%s name_found=%s exp_found=%s mfg_found=%s batch_found=%s",
        chosen_pass,
        len(raw_text),
        confidence,
        quality,
        bool(parsed["medicine_name"]),
        bool(parsed["expiry_date"]),
        bool(parsed["mfg_date"]),
        bool(parsed["batch_number"]),
    )

    return {
        **parsed,
        "raw_text": raw_text,
        "confidence": confidence,
        "quality_label": quality,
        "warnings": all_warnings,
    }
