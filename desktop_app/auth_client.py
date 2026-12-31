"""Desktop-side client for the Fusync ID Gateway.

Handles guest machine registration, registration/login, JWT verification via
/api/v1/auth/me, Google OAuth hook, and local session persistence.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

import requests  # noqa: E402
from backend import db  # noqa: E402

CLOUD_PRODUCTION_URL = os.getenv("FUSYNC_CLOUD_URL", "").strip().rstrip("/")
GATEWAY_URL = (CLOUD_PRODUCTION_URL or os.getenv("FUSYNC_GATEWAY_URL", "http://127.0.0.1:5138")).rstrip("/")
TIMEOUT = 8
SERVERLESS = bool(os.getenv("VERCEL"))


class _GatewayResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    @property
    def ok(self):
        return 200 <= self.status_code < 300

    def json(self):
        return self._payload


def _request(method, path, payload=None, token=None):
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if SERVERLESS:
        # On Vercel there is no separate gateway process: dispatch directly in-process.
        from gateway_server.app import app as gateway_flask
        client = gateway_flask.test_client()
        fn = getattr(client, method.lower())
        kwargs = {"headers": headers}
        if method.upper() == "POST":
            kwargs["json"] = payload or {}
        resp = fn(path, **kwargs)
        try:
            data = resp.get_json()
        except Exception:
            data = {}
        return _GatewayResponse(resp.status_code, data or {})
    if method.upper() == "POST":
        return requests.post(GATEWAY_URL + path, json=payload or {}, headers={"Content-Type": "application/json", **headers}, timeout=TIMEOUT)
    return requests.get(GATEWAY_URL + path, headers=headers, timeout=TIMEOUT)


def _post(path, payload=None, token=None):
    return _request("POST", path, payload, token)


def _get(path, token=None):
    return _request("GET", path, None, token)


def gateway_available():
    try:
        r = _get("/api/v1/health")
        return r.ok
    except Exception:
        return False


def register_guest():
    try:
        r = _post("/api/v1/auth/guest", {"machine_guid": db.get_machine_guid()})
        if r.ok:
            return r.json()
    except Exception:
        pass
    return None


def register(email, password, display_name=""):
    r = _post("/api/v1/auth/register", {
        "email": email,
        "password": password,
        "display_name": display_name,
        "machine_guid": db.get_machine_guid(),
    })
    data = r.json()
    if r.ok and data.get("token"):
        _apply_login(data)
    return r.status_code, data


def login(email, password):
    r = _post("/api/v1/auth/login", {
        "email": email,
        "password": password,
        "machine_guid": db.get_machine_guid(),
    })
    data = r.json()
    if r.ok and data.get("token"):
        _apply_login(data)
    return r.status_code, data


def _apply_login(data):
    user = data.get("user") or {}
    if user.get("pass_active") and user.get("pass_key"):
        db.set_pass_state("pro", user.get("pass_key"), duration_days=365)
    db.save_auth_user(user, data.get("token", ""))
    db.migrate_guest_to_user()


def verify_stored_session():
    """Re-verify persisted JWT with gateway on startup; clear if invalid."""
    token = db.get_setting("auth_token", "")
    if not token:
        return None
    try:
        r = _get("/api/v1/auth/me", token=token)
        if r.ok:
            data = r.json()
            _apply_login({"token": token, "user": data.get("user", {})})
            return data.get("user")
    except Exception:
        pass
    # offline fallback: keep cached user if gateway is temporarily down
    return db.get_authenticated_user()


def logout():
    try:
        _post("/api/v1/auth/logout", token=db.get_setting("auth_token", ""))
    except Exception:
        pass
    db.clear_auth_user()
    if db.get_pass_state().get("tier") == "pro":
        db.reset_to_free()


def google_oauth_start():
    try:
        r = _get(f"/api/v1/auth/google/start?machine_guid={db.get_machine_guid()}")
        return r.status_code, r.json()
    except Exception as e:
        return 503, {"ok": False, "error": f"Gateway unavailable: {e}"}


def google_oauth_complete(token):
    """Verify the JWT from the Google OAuth redirect and persist the local session."""
    token = (token or "").strip()
    if not token:
        return 401, {"ok": False, "error": "Missing Google sign-in token."}
    try:
        r = _get("/api/v1/auth/me", token=token)
        data = r.json()
        if not r.ok or not data.get("user"):
            return 401, {"ok": False, "error": "Invalid Google sign-in session."}
        _apply_login({"token": token, "user": data["user"]})
        return 200, {"ok": True, "token": token, "user": data["user"]}
    except Exception as e:
        return 503, {"ok": False, "error": f"Gateway unavailable: {e}"}


def activate_pass(key):
    token = db.get_setting("auth_token", "")
    if not token:
        return 401, {"ok": False, "error": "Sign in required.", "code": "auth_required"}
    try:
        r = _post("/api/v1/auth/pass/activate", {"key": key}, token=token)
        data = r.json()
        if r.ok and data.get("user"):
            _apply_login(data)
        return r.status_code, data
    except Exception as e:
        return 503, {"ok": False, "error": str(e)}


def deactivate_pass():
    token = db.get_setting("auth_token", "")
    if not token:
        return 401, {"ok": False, "error": "Sign in required.", "code": "auth_required"}
    try:
        r = _post("/api/v1/auth/pass/deactivate", {}, token=token)
        data = r.json()
        if r.ok and data.get("user"):
            db.save_auth_user(data["user"], token)
        db.reset_to_free()
        return r.status_code, data
    except Exception as e:
        db.reset_to_free()
        return 503, {"ok": False, "error": str(e)}
