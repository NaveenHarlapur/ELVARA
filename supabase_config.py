"""Supabase configuration and client factory for ELVARA.

Reads credentials strictly from environment variables (optionally loaded from a
local, gitignored `.env` file via python-dotenv). Never hardcodes API keys and
never exposes keys to frontend templates or JavaScript.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from dotenv import load_dotenv

logger = logging.getLogger(__name__)

# Load `.env` from project root if present without overriding real env vars.
_PROJECT_ROOT = Path(__file__).resolve().parent
_ENV_PATH = _PROJECT_ROOT / ".env"
load_dotenv(dotenv_path=_ENV_PATH, override=False)

_PLACEHOLDER_MARKERS = ("your-project-ref", "your-supabase-key", "replace-me", "changeme")

_cached_client: Any = None
_cached_signature: tuple[str, str] | None = None


class SupabaseNotConfiguredError(RuntimeError):
    """Raised when SUPABASE_URL or SUPABASE_KEY is missing or invalid."""


class SupabaseConnectionError(RuntimeError):
    """Raised when initializing or communicating with Supabase fails."""


def _clean_env(name: str) -> str | None:
    """Return a stripped environment variable value, or None if unset/blank."""
    raw = os.environ.get(name, "").strip().strip('"').strip("'").strip()
    if not raw:
        return None
    if any(marker in raw.lower() for marker in _PLACEHOLDER_MARKERS):
        return None
    return raw


def _is_valid_supabase_url(url: str | None) -> bool:
    """Verify SUPABASE_URL is a valid http(s) URL with a real host."""
    if not url:
        return False
    parsed = urlparse(url)
    return parsed.scheme in ("https", "http") and bool(parsed.netloc) and ":" not in parsed.scheme


def detect_key_type(key: str | None) -> str:
    """Classify the configured key format without logging or exposing its value."""
    if not key:
        return "missing"
    if key.startswith("sb_publishable_"):
        return "publishable"
    if key.startswith("sb_secret_"):
        return "secret"
    # Legacy JWT keys (anon / service_role) are intentionally not decoded here.
    return "legacy_or_custom"


def get_supabase_config() -> tuple[str | None, str | None]:
    """Read (SUPABASE_URL, SUPABASE_KEY) from the environment."""
    # Re-check .env in case it was created after module import (never overrides existing env vars).
    if _ENV_PATH.is_file():
        load_dotenv(dotenv_path=_ENV_PATH, override=False)

    url = _clean_env("SUPABASE_URL")
    key = _clean_env("SUPABASE_KEY")
    if url:
        url = url.rstrip("/")
    return url, key


def is_supabase_configured() -> bool:
    """Return True when both SUPABASE_URL and SUPABASE_KEY look usable."""
    url, key = get_supabase_config()
    return _is_valid_supabase_url(url) and bool(key)


def reset_supabase_client() -> None:
    """Clear the cached Supabase client instance (useful in tests)."""
    global _cached_client, _cached_signature
    _cached_client = None
    _cached_signature = None


def get_supabase_client(*, force_refresh: bool = False) -> Any:
    """Return a cached official Supabase Python client.

    Raises:
        SupabaseNotConfiguredError: If SUPABASE_URL or SUPABASE_KEY is absent
            or SUPABASE_URL does not start with http(s)://.
        SupabaseConnectionError: If the Supabase SDK is missing or client
            initialization fails.
    """
    global _cached_client, _cached_signature

    url, key = get_supabase_config()
    if not url or not key:
        logger.warning(
            "Supabase config incomplete: env_file=%s url_present=%s key_present=%s",
            _ENV_PATH.is_file(),
            bool(url),
            bool(key),
        )
        raise SupabaseNotConfiguredError(
            "Supabase is not configured. Set SUPABASE_URL and SUPABASE_KEY in your .env file."
        )
    if not _is_valid_supabase_url(url):
        logger.warning("Supabase config invalid SUPABASE_URL format (host missing or malformed scheme).")
        raise SupabaseNotConfiguredError(
            "SUPABASE_URL is invalid. It must be a valid https://... URL (for example, https://<project-ref>.supabase.co)."
        )

    signature = (url, key)
    if not force_refresh and _cached_client is not None and _cached_signature == signature:
        return _cached_client

    logger.info("Initializing Supabase client (key_type=%s).", detect_key_type(key))

    try:
        from supabase import create_client
    except ImportError as exc:
        raise SupabaseConnectionError(
            "The official 'supabase' Python package is not installed. Run: pip install -r requirements.txt"
        ) from exc

    try:
        client = create_client(url, key)
    except Exception as exc:
        logger.error("Failed to initialize Supabase client: %s", type(exc).__name__)
        raise SupabaseConnectionError(
            "Could not initialize the Supabase client. Verify SUPABASE_URL and SUPABASE_KEY."
        ) from exc

    _cached_client = client
    _cached_signature = signature
    return client
