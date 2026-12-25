"""Database layer for ELVARA local authentication storage (SQLite).

During Phase 3, SQLite temporarily stores credentials for Flask-session
authentication (`password_hash`) while user profiles (without passwords) are
synced to and fetched from Supabase PostgreSQL via `supabase_service.py`.
Keeping this layer isolated allows future migration to Supabase Auth without
rewriting templates or role guards.
"""

from __future__ import annotations

import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from werkzeug.security import generate_password_hash

VALID_ROLES = ("user", "admin")


class DuplicateEmailError(Exception):
    """Raised when attempting to register an email address that already exists."""


@contextmanager
def _connect(db_path: str | Path) -> Iterator[sqlite3.Connection]:
    """Open a SQLite connection and always close it cleanly on exit."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _row_to_dict(row: sqlite3.Row | None, *, include_password: bool = False) -> dict[str, Any] | None:
    """Convert a database row to a plain dict, stripping secrets by default."""
    if row is None:
        return None
    data = dict(row)
    if not include_password:
        data.pop("password_hash", None)
    return data


def init_db(db_path: str | Path) -> None:
    """Create or migrate the local SQLite users table."""
    with _connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                supabase_id TEXT,
                full_name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                phone TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'user' CHECK(role IN ('user', 'admin')),
                created_at TEXT NOT NULL
            )
            """
        )
        # Safely migrate existing Phase 2 databases missing `supabase_id`.
        columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(users)").fetchall()
        }
        if "supabase_id" not in columns:
            conn.execute("ALTER TABLE users ADD COLUMN supabase_id TEXT")
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_users_supabase_id
            ON users(supabase_id)
            WHERE supabase_id IS NOT NULL
            """
        )
        conn.commit()


def create_user(
    db_path: str | Path,
    *,
    full_name: str,
    email: str,
    phone: str,
    password_hash: str,
    role: str = "user",
    supabase_id: str | None = None,
) -> dict[str, Any]:
    """Insert a new user record and return the sanitized user dictionary.

    Raises:
        ValueError: If role or supabase_id is invalid.
        DuplicateEmailError: If email already exists in the users table.
    """
    if role not in VALID_ROLES:
        raise ValueError(f"Unsupported role: {role!r}")

    normalized_email = email.strip().lower()
    normalized_supabase_id = (
        str(uuid.UUID(supabase_id.strip())) if supabase_id else str(uuid.uuid4())
    )
    created_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    try:
        with _connect(db_path) as conn:
            cursor = conn.execute(
                """
                INSERT INTO users (supabase_id, full_name, email, phone, password_hash, role, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    normalized_supabase_id,
                    full_name.strip(),
                    normalized_email,
                    phone.strip(),
                    password_hash,
                    role,
                    created_at,
                ),
            )
            conn.commit()
            user_id = cursor.lastrowid
            row = conn.execute(
                """
                SELECT id, supabase_id, full_name, email, phone, role, created_at
                FROM users
                WHERE id = ?
                """,
                (user_id,),
            ).fetchone()
    except sqlite3.IntegrityError as exc:
        raise DuplicateEmailError("An account with this email address already exists.") from exc

    result = _row_to_dict(row)
    assert result is not None
    return result


def set_user_supabase_id(
    db_path: str | Path,
    user_id: int | str,
    supabase_id: str,
) -> None:
    """Associate an existing local SQLite user with a Supabase profile UUID."""
    normalized_supabase_id = str(uuid.UUID(supabase_id.strip()))
    with _connect(db_path) as conn:
        conn.execute(
            "UPDATE users SET supabase_id = ? WHERE id = ?",
            (normalized_supabase_id, user_id),
        )
        conn.commit()


def get_user_by_email(
    db_path: str | Path,
    email: str,
    *,
    include_password: bool = False,
) -> dict[str, Any] | None:
    """Fetch a single user record by email address (case-insensitive)."""
    normalized_email = email.strip().lower()
    with _connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT id, supabase_id, full_name, email, phone, password_hash, role, created_at
            FROM users
            WHERE LOWER(email) = ?
            """,
            (normalized_email,),
        ).fetchone()
    return _row_to_dict(row, include_password=include_password)


def get_user_by_id(
    db_path: str | Path,
    user_id: int | str,
    *,
    include_password: bool = False,
) -> dict[str, Any] | None:
    """Fetch a single user record by primary key."""
    with _connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT id, supabase_id, full_name, email, phone, password_hash, role, created_at
            FROM users
            WHERE id = ?
            """,
            (user_id,),
        ).fetchone()
    return _row_to_dict(row, include_password=include_password)


def list_users(db_path: str | Path) -> list[dict[str, Any]]:
    """Return all registered accounts ordered newest-first without password hashes."""
    with _connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT id, supabase_id, full_name, email, phone, role, created_at
            FROM users
            ORDER BY id DESC
            """
        ).fetchall()
    return [dict(row) for row in rows]


def ensure_admin_from_env(db_path: str | Path) -> bool:
    """Optionally bootstrap an Admin account strictly from environment variables.

    Required environment variables:
      - ELVARA_ADMIN_EMAIL
      - ELVARA_ADMIN_PASSWORD

    Optional environment variables:
      - ELVARA_ADMIN_NAME  (default: "ELVARA Administrator")
      - ELVARA_ADMIN_PHONE (default: "0000000000")

    Never hardcodes credentials and never overwrites an existing account.
    Returns True if a new admin account was created, otherwise False.
    """
    admin_email = os.environ.get("ELVARA_ADMIN_EMAIL", "").strip().lower()
    admin_password = os.environ.get("ELVARA_ADMIN_PASSWORD", "")

    if not admin_email or not admin_password:
        return False

    if len(admin_password) < 8:
        raise ValueError("ELVARA_ADMIN_PASSWORD must be at least 8 characters long.")

    existing = get_user_by_email(db_path, admin_email)
    if existing is not None:
        return False

    admin_name = os.environ.get("ELVARA_ADMIN_NAME", "ELVARA Administrator").strip() or "ELVARA Administrator"
    admin_phone = os.environ.get("ELVARA_ADMIN_PHONE", "0000000000").strip() or "0000000000"

    create_user(
        db_path,
        full_name=admin_name,
        email=admin_email,
        phone=admin_phone,
        password_hash=generate_password_hash(admin_password),
        role="admin",
    )
    return True
