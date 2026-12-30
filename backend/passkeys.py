import hashlib
import hmac
import os
import secrets
from pathlib import Path

# Simple, offline-verifiable pass system for OEM/demo use.
# Format: FUSYNC-PRO-<8char>-<8char>-<4charSIG>
# SIG is derived from a secret salt so keys are not trivially guessable.
# For production, swap validation to a server-side check while keeping this as offline fallback.

SECRET_SALT = os.getenv("FUSYNC_PASS_SALT", "FUSYNC-AIOPC-2026-OEM-SALT-v1")
import sys as _sys
if getattr(_sys, "frozen", False):
    BASE_DIR = Path(_sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent.parent
PASS_FILE = BASE_DIR / "PASS_KEYS.md"


def _sig(body: str) -> str:
    digest = hmac.new(SECRET_SALT.encode("utf-8"), body.encode("utf-8"), hashlib.sha256).hexdigest().upper()
    return digest[:4]


def normalize_key(key: str) -> str:
    return "".join(ch for ch in key.upper().strip() if ch.isalnum() or ch == "-").strip()


def make_key(prefix="FUSYNC-PRO"):
    a = secrets.token_hex(4).upper()
    b = secrets.token_hex(4).upper()
    body = f"{prefix}-{a}-{b}"
    return f"{body}-{_sig(body)}"


def is_key_format_valid(key: str) -> bool:
    key = normalize_key(key)
    parts = key.split("-")
    if len(parts) != 5:
        return False
    if parts[0] != "FUSYNC" or parts[1] != "PRO":
        return False
    if len(parts[2]) != 8 or len(parts[3]) != 8 or len(parts[4]) != 4:
        return False
    body = "-".join(parts[:4])
    return hmac.compare_digest(_sig(body), parts[4])


def generate_demo_keys(n=5):
    keys = []
    seen = set()
    while len(keys) < n:
        k = make_key()
        if k not in seen:
            seen.add(k)
            keys.append(k)
    return keys


def ensure_pass_file():
    """Create PASS_KEYS.md with demo keys if missing; return list of keys in file."""
    if PASS_FILE.exists():
        return read_keys_from_file()
    if os.getenv("VERCEL"):
        # Serverless filesystem is read-only outside /tmp; keep bundled keys or disable writes.
        return []
    keys = generate_demo_keys(5)
    content = """# Fusync AI Pro Pass - Demo Keys

These are demo/test Pass keys for the Fusync AI tier system.
They are validated offline by the built-in key validator (HMAC signature).

## How to use
1. Open **Fusync AI**.
2. Click the **My Pass** (crown) button in the top bar.
3. Paste one of the keys below and click **Activate Pass**.
4. The app upgrades to **Fusync AI Pro Pass** (higher limits + Screen Vision).

## Demo Test Keys (valid)
"""
    for i, k in enumerate(keys, 1):
        content += f"{i}. `{k}`\n"
    content += """
## Notes
- Keys are single-use in this local demo (once redeemed they are marked as used in the local DB).
- For production/OEM deployment, replace offline validation with your license server while keeping the same UI flow.
- You can generate more keys by running: `python backend/passkeys.py`
"""
    PASS_FILE.write_text(content, encoding="utf-8")
    return keys


def read_keys_from_file():
    if not PASS_FILE.exists():
        return []
    keys = []
    for line in PASS_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if line.startswith(tuple("123456789")) and "`FUSYNC-PRO-" in line:
            start = line.find("`") + 1
            end = line.find("`", start)
            if start > 0 and end > start:
                keys.append(line[start:end].strip())
    return keys


def validate_key(key: str):
    """Return (ok, normalized_key, reason)."""
    k = normalize_key(key)
    if not k:
        return False, k, "Please enter a pass key."
    if not is_key_format_valid(k):
        return False, k, "Invalid pass key format or signature."
    return True, k, "ok"


if __name__ == "__main__":
    keys = ensure_pass_file()
    print("Fusync AI demo pass keys:")
    for k in keys:
        print(k)
