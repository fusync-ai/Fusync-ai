"""Gateway SQLite storage: users, guest sessions, JWT secret, OAuth states."""

from __future__ import annotations

import os
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
_env_data_dir = os.getenv("FUSYNC_DATA_DIR", "").strip()
DATA_DIR = Path(_env_data_dir) if (_env_data_dir and os.getenv("VERCEL")) else (BASE_DIR / "data")
DB_PATH = DATA_DIR / "gateway.db"
SECRET_PATH = DATA_DIR / "jwt_secret.key"


def utc_now():
    return datetime.now(timezone.utc)


def utc_iso(dt=None):
    return (dt or utc_now()).isoformat()


def get_conn():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=15)
    conn.execute("PRAGMA busy_timeout=15000")
    conn.row_factory = sqlite3.Row
    return conn


def get_jwt_secret():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    env = os.getenv("FUSYNC_JWT_SECRET", "").strip()
    if env:
        return env
    if SECRET_PATH.exists():
        return SECRET_PATH.read_text(encoding="utf-8").strip()
    secret = secrets.token_hex(48)
    SECRET_PATH.write_text(secret, encoding="utf-8")
    try:
        os.chmod(SECRET_PATH, 0o600)
    except Exception:
        pass
    return secret


def init_db():
    conn = get_conn()
    conn.executescript(
        """
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL UNIQUE,
            display_name TEXT NOT NULL,
            password_hash TEXT,
            auth_provider TEXT NOT NULL DEFAULT 'password', -- password | google
            provider_sub TEXT,
            machine_guid TEXT,
            pass_key TEXT,
            pass_expires_at TEXT,
            created_at TEXT NOT NULL,
            last_login_at TEXT
        );
        CREATE TABLE IF NOT EXISTS guest_sessions (
            machine_guid TEXT PRIMARY KEY,
            display_name TEXT NOT NULL DEFAULT 'Guest',
            created_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            migrated_to_user_id INTEGER
        );
        CREATE TABLE IF NOT EXISTS oauth_states (
            state TEXT PRIMARY KEY,
            machine_guid TEXT,
            created_at TEXT NOT NULL
        );
        """
    )
    conn.commit()
    conn.close()


def touch_guest(machine_guid: str):
    now = utc_iso()
    conn = get_conn()
    conn.execute(
        """INSERT INTO guest_sessions (machine_guid, created_at, last_seen_at)
           VALUES (?, ?, ?)
           ON CONFLICT(machine_guid) DO UPDATE SET last_seen_at=excluded.last_seen_at""",
        (machine_guid, now, now),
    )
    conn.commit()
    conn.close()


def get_user_by_email(email: str):
    conn = get_conn()
    row = conn.execute("SELECT * FROM users WHERE lower(email)=lower(?)", (email,)).fetchone()
    conn.close()
    return dict(row) if row else None


def get_user_by_id(uid: int):
    conn = get_conn()
    row = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    conn.close()
    return dict(row) if row else None


def create_user(email, display_name, password_hash, auth_provider="password", provider_sub=None, machine_guid=None, pass_key=None, pass_expires_at=None):
    conn = get_conn()
    cur = conn.execute(
        """INSERT INTO users (email, display_name, password_hash, auth_provider, provider_sub,
                              machine_guid, pass_key, pass_expires_at, created_at, last_login_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (email.strip().lower(), display_name.strip() or email.split("@")[0], password_hash,
         auth_provider, provider_sub, machine_guid, pass_key, pass_expires_at, utc_iso(), utc_iso()),
    )
    conn.commit()
    uid = cur.lastrowid
    conn.close()
    # link guest session
    if machine_guid:
        link_guest_to_user(machine_guid, uid)
    return get_user_by_id(uid)


def link_guest_to_user(machine_guid: str, user_id: int):
    if not machine_guid:
        return
    conn = get_conn()
    conn.execute("UPDATE users SET machine_guid=? WHERE id=?", (machine_guid, user_id))
    conn.execute(
        "UPDATE guest_sessions SET migrated_to_user_id=? WHERE machine_guid=?",
        (user_id, machine_guid),
    )
    conn.commit()
    conn.close()


def update_last_login(uid: int, machine_guid: str = None):
    conn = get_conn()
    if machine_guid:
        conn.execute("UPDATE users SET last_login_at=?, machine_guid=? WHERE id=?", (utc_iso(), machine_guid, uid))
        conn.execute(
            "UPDATE guest_sessions SET migrated_to_user_id=? WHERE machine_guid=?",
            (uid, machine_guid),
        )
    else:
        conn.execute("UPDATE users SET last_login_at=? WHERE id=?", (utc_iso(), uid))
    conn.commit()
    conn.close()


def set_user_pass(uid: int, pass_key: str, expires_at: str):
    conn = get_conn()
    conn.execute("UPDATE users SET pass_key=?, pass_expires_at=? WHERE id=?", (pass_key, expires_at, uid))
    conn.commit()
    conn.close()


def save_oauth_state(state: str, machine_guid: str = None):
    conn = get_conn()
    conn.execute(
        "INSERT INTO oauth_states (state, machine_guid, created_at) VALUES (?, ?, ?)",
        (state, machine_guid, utc_iso()),
    )
    conn.commit()
    conn.close()


def pop_oauth_state(state: str):
    conn = get_conn()
    row = conn.execute("SELECT * FROM oauth_states WHERE state=?", (state,)).fetchone()
    conn.execute("DELETE FROM oauth_states WHERE state=?", (state,))
    conn.commit()
    conn.close()
    return dict(row) if row else None
