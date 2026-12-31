import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

APP_NAME = "Fusync AI"
import sys as _sys
if getattr(_sys, "frozen", False):
    # Packaged EXE: keep data next to the EXE so OEM deployments persist chats/keys
    BASE_DIR = Path(_sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent.parent
_env_data_dir = os.getenv("FUSYNC_DATA_DIR", "").strip()
DATA_DIR = Path(_env_data_dir) if (_env_data_dir and os.getenv("VERCEL")) else (BASE_DIR / "data")
DB_PATH = DATA_DIR / "fusync_ai.db"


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


def init_db():
    conn = get_conn()
    cur = conn.cursor()
    cur.executescript(
        """
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        );
        CREATE TABLE IF NOT EXISTS conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            pinned INTEGER DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id INTEGER NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            meta TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY(conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS usage_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL, -- message | upload | screen
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS pass_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            tier TEXT NOT NULL DEFAULT 'free', -- free | pro
            pass_key TEXT,
            activated_at TEXT,
            expires_at TEXT
        );
        CREATE TABLE IF NOT EXISTS pass_keys (
            key TEXT PRIMARY KEY,
            tier TEXT NOT NULL DEFAULT 'pro',
            duration_days INTEGER NOT NULL DEFAULT 365,
            redeemed_at TEXT,
            redeemed INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            gateway_user_id INTEGER UNIQUE,
            email TEXT UNIQUE,
            display_name TEXT NOT NULL,
            auth_provider TEXT NOT NULL DEFAULT 'password',
            role TEXT NOT NULL DEFAULT 'free', -- free | pro
            machine_guid TEXT,
            pass_key TEXT,
            pass_expires_at TEXT,
            created_at TEXT NOT NULL,
            last_login_at TEXT
        );
        CREATE TABLE IF NOT EXISTS guest_sessions (
            machine_guid TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            migrated_to_user_id INTEGER
        );
        """
    )
    # --- Migrations for existing databases ---
    existing_cols = {r["name"] for r in cur.execute("PRAGMA table_info(conversations)").fetchall()}
    for col, decl in [("owner_type", "TEXT NOT NULL DEFAULT 'guest'"), ("owner_id", "TEXT"), ("synced", "INTEGER NOT NULL DEFAULT 0")]:
        if col not in existing_cols:
            cur.execute(f"ALTER TABLE conversations ADD COLUMN {col} {decl}")
    # tag legacy conversations with this device's MachineGuid
    if "owner_id" not in existing_cols:
        cur.execute("UPDATE conversations SET owner_type='guest', owner_id=? WHERE owner_id IS NULL OR owner_id=''", (get_machine_guid(),))
    # defaults
    cur.execute("INSERT OR IGNORE INTO pass_state (id, tier) VALUES (1, 'free')")
    defaults = {
        "primary_provider": os.getenv("PRIMARY_PROVIDER", "openai"),
        "openai_api_key": os.getenv("OPENAI_API_KEY", ""),
        "openai_model": os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
        "gemini_api_key": os.getenv("GEMINI_API_KEY", ""),
        "gemini_model": os.getenv("GEMINI_MODEL", "gemini-1.5-flash"),
        "openrouter_api_key": os.getenv("OPENROUTER_API_KEY", ""),
        "openrouter_model": os.getenv("OPENROUTER_MODEL", "openai/gpt-4o-mini"),
        "groq_api_key": os.getenv("GROQ_API_KEY", ""),
        "groq_model": os.getenv("GROQ_MODEL", "llama-3.1-8b-instant"),
        "launch_on_startup": "false",
        "onboarding_done": "false",
        "theme_accent": "#E5C158",
        "season_override": "auto",
        "auth_token": "",
        "auth_user_json": "",
        "active_model": "chatgpt",
        "machine_guid": "",
    }
    for k, v in defaults.items():
        cur.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v))
    conn.commit()
    conn.close()


def get_setting(key, default=None):
    conn = get_conn()
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    conn.close()
    return row["value"] if row else default


def set_setting(key, value):
    conn = get_conn()
    conn.execute(
        "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)),
    )
    conn.commit()
    conn.close()


def get_all_settings():
    conn = get_conn()
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    conn.close()
    return {r["key"]: r["value"] for r in rows}


def get_pass_state():
    conn = get_conn()
    row = conn.execute("SELECT * FROM pass_state WHERE id=1").fetchone()
    conn.close()
    state = dict(row) if row else {"tier": "free", "pass_key": None, "activated_at": None, "expires_at": None}
    # expire if needed
    if state.get("tier") == "pro" and state.get("expires_at"):
        try:
            exp = datetime.fromisoformat(state["expires_at"])
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            if utc_now() > exp:
                state["tier"] = "free"
                state["pass_key"] = None
                conn = get_conn()
                conn.execute("UPDATE pass_state SET tier='free', pass_key=NULL WHERE id=1")
                conn.commit()
                conn.close()
        except Exception:
            pass
    return state


def set_pass_state(tier, pass_key=None, duration_days=365):
    now = utc_now()
    expires = now + timedelta(days=duration_days)
    conn = get_conn()
    conn.execute(
        "UPDATE pass_state SET tier=?, pass_key=?, activated_at=?, expires_at=? WHERE id=1",
        (tier, pass_key, utc_iso(now), utc_iso(expires)),
    )
    conn.commit()
    conn.close()


def reset_to_free():
    conn = get_conn()
    conn.execute("UPDATE pass_state SET tier='free', pass_key=NULL, activated_at=NULL, expires_at=NULL WHERE id=1")
    conn.commit()
    conn.close()


def log_usage(kind):
    conn = get_conn()
    conn.execute("INSERT INTO usage_events (kind, created_at) VALUES (?, ?)", (kind, utc_iso()))
    conn.commit()
    conn.close()


def usage_count_since(kind, since_dt):
    conn = get_conn()
    row = conn.execute(
        "SELECT COUNT(*) as c FROM usage_events WHERE kind=? AND created_at >= ?",
        (kind, utc_iso(since_dt)),
    ).fetchone()
    conn.close()
    return int(row["c"]) if row else 0


def rolling_window_start(hours=24):
    return utc_now() - timedelta(hours=hours)


def get_authenticated_user():
    import json
    raw = get_setting("auth_user_json", "")
    if not raw:
        return None
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) and obj.get("id") else None
    except Exception:
        return None


def get_usage_summary():
    # rolling 24h for messages, UTC calendar day for uploads/screen
    state = get_pass_state()
    user = get_authenticated_user()
    is_pro = state.get("tier") == "pro"
    if is_pro:
        tier = "pro"
        limits = dict(PRO_LIMITS)
    elif user:
        tier = "free"
        limits = dict(AUTH_FREE_LIMITS)
    else:
        tier = "guest"
        limits = dict(GUEST_LIMITS)
    msg_used = usage_count_since("message", rolling_window_start(24))
    now = utc_now()
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    upload_used = usage_count_since("upload", day_start)
    screen_used = usage_count_since("screen", day_start)
    return {
        "tier": tier,
        "authenticated": bool(user),
        "user": user,
        "machine_guid": get_machine_guid(),
        "pass": state,
        "limits": limits,
        "used": {
            "messages_24h": msg_used,
            "uploads_today": upload_used,
            "screen_today": screen_used,
        },
        "remaining": {
            "messages_24h": max(0, limits["messages_24h"] - msg_used),
            "uploads_today": max(0, limits["uploads_per_day"] - upload_used),
            "screen_today": max(0, limits["screen_per_day"] - screen_used),
        },
        "window": {
            "messages": "rolling_24h",
            "uploads": "utc_day",
            "screen": "utc_day",
        },
    }


GUEST_LIMITS = {
    "messages_24h": 15,
    "uploads_per_day": 3,
    "screen_per_day": 0,
    "advanced_models": False,
    "vision": False,
    "files": False,
    "advanced_tools": False,
    "sync_enabled": False,
    "label": "Guest",
}

AUTH_FREE_LIMITS = {
    "messages_24h": 25,
    "uploads_per_day": 5,
    "screen_per_day": 0,
    "advanced_models": False,
    "vision": True,
    "files": True,
    "advanced_tools": True,
    "sync_enabled": True,
    "label": "Fusync ID Free",
}

FREE_LIMITS = dict(AUTH_FREE_LIMITS)

PRO_LIMITS = {
    "messages_24h": 500,
    "uploads_per_day": 50,
    "screen_per_day": 50,
    "advanced_models": True,
    "vision": True,
    "files": True,
    "advanced_tools": True,
    "sync_enabled": True,
    "label": "Fusync AI Pro Pass",
}


# --- Hardware identity & user linking ---

def get_machine_guid():
    """Read the Windows MachineGuid; fall back to a stable hashed host/MAC id."""
    import hashlib
    cached = get_setting("machine_guid", "")
    if cached:
        return cached
    guid = ""
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0, winreg.KEY_READ) as key:
                guid = str(winreg.QueryValueEx(key, "MachineGuid")[0]).strip()
        except Exception:
            guid = ""
    if not guid:
        seed = f"{os.environ.get('COMPUTERNAME','')}|{hashlib.md5(str(os.getpid()).encode()).hexdigest()}"
        guid = "FW-" + hashlib.sha256(seed.encode()).hexdigest()[:24].upper()
    set_setting("machine_guid", guid)
    return guid


def save_auth_user(user: dict, token: str):
    import json
    conn = get_conn()
    conn.execute(
        """INSERT INTO users (gateway_user_id, email, display_name, auth_provider, role, machine_guid,
                              pass_key, pass_expires_at, created_at, last_login_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(gateway_user_id) DO UPDATE SET
             email=excluded.email, display_name=excluded.display_name,
             auth_provider=excluded.auth_provider, role=excluded.role,
             pass_key=excluded.pass_key, pass_expires_at=excluded.pass_expires_at,
             last_login_at=excluded.last_login_at""",
        (user.get("id"), user.get("email"), user.get("display_name", "Fusync User"),
         user.get("auth_provider", "password"), "pro" if user.get("pass_active") else "free",
         get_machine_guid(), user.get("pass_key"), user.get("pass_expires_at"), utc_iso(), utc_iso()),
    )
    conn.commit()
    conn.close()
    set_setting("auth_token", token or "")
    set_setting("auth_user_json", json.dumps(user, ensure_ascii=False))


def clear_auth_user():
    set_setting("auth_token", "")
    set_setting("auth_user_json", "")


def migrate_guest_to_user():
    """Link all guest conversations on this device to the signed-in Fusync Account."""
    user = get_authenticated_user()
    if not user:
        return 0
    guid = get_machine_guid()
    owner_id = str(user.get("id") or user.get("email") or guid)
    conn = get_conn()
    cur = conn.execute(
        "UPDATE conversations SET owner_type='user', owner_id=?, synced=1 WHERE owner_type='guest' AND owner_id=?",
        (owner_id, guid),
    )
    migrated = cur.rowcount
    conn.execute(
        "INSERT OR REPLACE INTO guest_sessions (machine_guid, created_at, last_seen_at, migrated_to_user_id) VALUES (?, ?, ?, ?)",
        (guid, utc_iso(), utc_iso(), user.get("id")),
    )
    conn.commit()
    conn.close()
    return migrated


def owner_context():
    user = get_authenticated_user()
    if user:
        return "user", str(user.get("id") or user.get("email") or get_machine_guid())
    return "guest", get_machine_guid()


# --- Conversations / messages ---

def create_conversation(title="New chat"):
    now = utc_iso()
    owner_type, owner_id = owner_context()
    conn = get_conn()
    cur = conn.execute(
        """INSERT INTO conversations (title, pinned, created_at, updated_at, owner_type, owner_id, synced)
           VALUES (?, 0, ?, ?, ?, ?, ?)""",
        (title, now, now, owner_type, owner_id, 1 if owner_type == "user" else 0),
    )
    conn.commit()
    cid = cur.lastrowid
    conn.close()
    return cid


def list_conversations(query=None):
    conn = get_conn()
    if query:
        rows = conn.execute(
            """SELECT c.*, (SELECT content FROM messages m WHERE m.conversation_id=c.id ORDER BY m.id DESC LIMIT 1) as last_message
               FROM conversations c WHERE c.title LIKE ? ORDER BY c.pinned DESC, c.updated_at DESC LIMIT 200""",
            (f"%{query}%",),
        ).fetchall()
    else:
        rows = conn.execute(
            """SELECT c.*, (SELECT content FROM messages m WHERE m.conversation_id=c.id ORDER BY m.id DESC LIMIT 1) as last_message
               FROM conversations c ORDER BY c.pinned DESC, c.updated_at DESC LIMIT 200"""
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_messages(conversation_id):
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM messages WHERE conversation_id=? ORDER BY id ASC", (conversation_id,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def add_message(conversation_id, role, content, meta=None):
    now = utc_iso()
    conn = get_conn()
    conn.execute(
        "INSERT INTO messages (conversation_id, role, content, meta, created_at) VALUES (?, ?, ?, ?, ?)",
        (conversation_id, role, content, meta, now),
    )
    conn.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now, conversation_id))
    # auto-title from first user message
    row = conn.execute("SELECT title FROM conversations WHERE id=?", (conversation_id,)).fetchone()
    if row and row["title"] in ("New chat", "New Chat", "") and role == "user":
        title = content.strip().replace("\n", " ")[:60] or "New chat"
        conn.execute("UPDATE conversations SET title=? WHERE id=?", (title, conversation_id))
    conn.commit()
    conn.close()


def rename_conversation(conversation_id, title):
    conn = get_conn()
    conn.execute("UPDATE conversations SET title=?, updated_at=? WHERE id=?", (title, utc_iso(), conversation_id))
    conn.commit()
    conn.close()


def toggle_pin(conversation_id):
    conn = get_conn()
    row = conn.execute("SELECT pinned FROM conversations WHERE id=?", (conversation_id,)).fetchone()
    if row:
        conn.execute("UPDATE conversations SET pinned=? WHERE id=?", (0 if row["pinned"] else 1, conversation_id))
        conn.commit()
    conn.close()


def delete_conversation(conversation_id):
    conn = get_conn()
    conn.execute("DELETE FROM messages WHERE conversation_id=?", (conversation_id,))
    conn.execute("DELETE FROM conversations WHERE id=?", (conversation_id,))
    conn.commit()
    conn.close()


def clear_all_conversations():
    """Delete every conversation and message on this device (Clear history)."""
    conn = get_conn()
    conn.execute("DELETE FROM messages")
    conn.execute("DELETE FROM conversations")
    conn.commit()
    conn.close()
