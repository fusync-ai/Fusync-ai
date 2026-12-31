"""Fusync ID Gateway Server - real JWT + bcrypt authentication.

Endpoints:
  GET  /api/v1/health
  POST /api/v1/auth/guest          Register/heartbeat hardware-bound guest session
  POST /api/v1/auth/register       Create Fusync Account (bcrypt) + migrate guest session
  POST /api/v1/auth/login          Sign in (bcrypt) + migrate guest session
  GET  /api/v1/auth/me             Verify Bearer JWT, return current user
  GET  /api/v1/auth/google/start   OAuth-ready Google authorization URL hook
  GET  /api/v1/auth/google/callback Google OAuth callback (token exchange when configured)
  POST /api/v1/auth/pass/activate  Link a Fusync AI Pro Pass to the authenticated user
  POST /api/v1/auth/pass/deactivate
"""

from __future__ import annotations

import os
import re
import secrets
import sys
from datetime import timedelta
from pathlib import Path

from flask import Flask, jsonify, request, redirect
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
load_dotenv(BASE_DIR / ".env")

from gateway_server import db, auth  # noqa: E402

try:
    from backend.passkeys import validate_key  # noqa: E402
except Exception:  # pragma: no cover
    validate_key = None

db.init_db()

app = Flask(__name__)

GUEST_MESSAGE_LIMIT = 15
AUTH_FREE_MESSAGE_LIMIT = 25
AUTH_FREE_UPLOAD_LIMIT = 5
PRO_MESSAGE_LIMIT = 500
PRO_UPLOAD_LIMIT = 50

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _cors(resp):
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return resp


@app.after_request
def after_request(resp):
    return _cors(resp)


@app.route("/api/v1/<path:path>", methods=["OPTIONS"])
def options(path):
    return _cors(jsonify({"ok": True}))


def _body():
    return request.get_json(silent=True) or {}


def _machine_guid():
    return str(_body().get("machine_guid") or request.headers.get("X-Fusync-Machine-Guid") or "").strip()[:128]


def _bearer_user():
    header = request.headers.get("Authorization", "")
    if not header.lower().startswith("bearer "):
        return None
    payload = auth.decode_token(header[7:].strip())
    if not payload:
        return None
    try:
        uid = int(payload.get("sub"))
    except Exception:
        return None
    return db.get_user_by_id(uid)


def _require_user():
    user = _bearer_user()
    if not user:
        return None, (jsonify({"ok": False, "error": "Authentication required.", "code": "auth_required"}), 401)
    return user, None


def _entitlements(user):
    is_pro = auth.user_public(user)["pass_active"]
    return {
        "tier": "pro" if is_pro else "free",
        "authenticated": True,
        "messages_24h": PRO_MESSAGE_LIMIT if is_pro else AUTH_FREE_MESSAGE_LIMIT,
        "uploads_per_day": PRO_UPLOAD_LIMIT if is_pro else AUTH_FREE_UPLOAD_LIMIT,
        "screen_vision": is_pro,
        "advanced_tools": True,
        "sync_enabled": True,
    }


@app.get("/api/v1/health")
def health():
    return jsonify({
        "ok": True,
        "service": "Fusync ID Gateway",
        "version": "1.0.0",
        "google_oauth_ready": bool(os.getenv("GOOGLE_CLIENT_ID") and os.getenv("GOOGLE_CLIENT_SECRET")),
    })


@app.post("/api/v1/auth/guest")
def guest_session():
    guid = _machine_guid()
    if not guid:
        return jsonify({"ok": False, "error": "machine_guid is required."}), 400
    db.touch_guest(guid)
    return jsonify({
        "ok": True,
        "authenticated": False,
        "machine_guid": guid,
        "entitlements": {
            "tier": "guest",
            "authenticated": False,
            "messages_24h": GUEST_MESSAGE_LIMIT,
            "uploads_per_day": 3,
            "screen_vision": False,
            "advanced_tools": False,
            "sync_enabled": False,
        },
    })


@app.post("/api/v1/auth/register")
def register():
    data = _body()
    email = str(data.get("email") or "").strip().lower()
    password = str(data.get("password") or "")
    display_name = str(data.get("display_name") or "").strip()
    guid = _machine_guid()

    if not EMAIL_RE.match(email):
        return jsonify({"ok": False, "error": "Enter a valid email address."}), 400
    if len(password) < 8:
        return jsonify({"ok": False, "error": "Password must be at least 8 characters."}), 400
    if db.get_user_by_email(email):
        return jsonify({"ok": False, "error": "An account with this email already exists. Try signing in."}), 409

    user = db.create_user(email, display_name or email.split("@")[0], auth.hash_password(password), machine_guid=guid)
    token = auth.create_token(user)
    return jsonify({
        "ok": True,
        "token": token,
        "user": auth.user_public(user),
        "entitlements": _entitlements(user),
        "guest_session_migrated": bool(guid),
        "message": "Fusync Account created. Your guest chat has been linked to your account.",
    })


@app.post("/api/v1/auth/login")
def login():
    data = _body()
    email = str(data.get("email") or "").strip().lower()
    password = str(data.get("password") or "")
    guid = _machine_guid()
    user = db.get_user_by_email(email)
    if not user or not auth.verify_password(password, user.get("password_hash")):
        return jsonify({"ok": False, "error": "Incorrect email or password."}), 401
    db.update_last_login(user["id"], guid)
    user = db.get_user_by_id(user["id"])
    token = auth.create_token(user)
    return jsonify({
        "ok": True,
        "token": token,
        "user": auth.user_public(user),
        "entitlements": _entitlements(user),
        "guest_session_migrated": bool(guid),
        "message": "Signed in to your Fusync Account.",
    })


@app.get("/api/v1/auth/me")
def me():
    user, err = _require_user()
    if err:
        return err
    return jsonify({
        "ok": True,
        "user": auth.user_public(user),
        "entitlements": _entitlements(user),
    })


@app.post("/api/v1/auth/google/complete")
def google_complete():
    payload = auth.decode_token(str((request.get_json(force=True) or {}).get("token") or ""))
    if not payload:
        return jsonify({"ok": False, "error": "Invalid Google sign-in session."}), 401
    try:
        user = db.get_user_by_id(int(payload.get("sub")))
    except Exception:
        user = None
    if not user:
        return jsonify({"ok": False, "error": "Google account not found."}), 401
    return jsonify({"ok": True, "user": auth.user_public(user)})


@app.post("/api/v1/auth/logout")
def logout():
    # JWT is stateless; client discards token. Return ok so UI can reset cleanly.
    return jsonify({"ok": True, "message": "Signed out."})


@app.post("/api/v1/auth/pass/activate")
def activate_pass():
    user, err = _require_user()
    if err:
        return err
    key = str(_body().get("key") or "").strip()
    if validate_key is None:
        return jsonify({"ok": False, "error": "Pass validator unavailable."}), 500
    ok, norm, reason = validate_key(key)
    if not ok:
        return jsonify({"ok": False, "error": reason}), 400
    from datetime import datetime, timezone
    expires = (db.utc_now() + timedelta(days=365)).isoformat()
    db.set_user_pass(user["id"], norm, expires)
    updated = db.get_user_by_id(user["id"])
    return jsonify({
        "ok": True,
        "user": auth.user_public(updated),
        "entitlements": _entitlements(updated),
        "message": "Fusync AI Pro Pass linked to your Fusync Account.",
    })


@app.post("/api/v1/auth/pass/deactivate")
def deactivate_pass():
    user, err = _require_user()
    if err:
        return err
    db.set_user_pass(user["id"], None, None)
    updated = db.get_user_by_id(user["id"])
    return jsonify({"ok": True, "user": auth.user_public(updated), "entitlements": _entitlements(updated)})


# --- Google OAuth-ready hook ---
@app.get("/api/v1/auth/google/start")
def google_start():
    """Return a real Google OAuth2 authorization URL when credentials are configured.

    Configure GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in .env, and set
    GOOGLE_REDIRECT_URI (default http://127.0.0.1:5138/api/v1/auth/google/callback).
    """
    client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    if not client_id:
        return jsonify({
            "ok": False,
            "oauth_ready": False,
            "code": "oauth_not_configured",
            "error": "Continue with Google needs GOOGLE_CLIENT_ID in .env (or Vercel environment variables).",
        }), 501
    redirect_uri = os.getenv("GOOGLE_REDIRECT_URI", "http://127.0.0.1:5138/api/v1/auth/google/callback")
    from urllib.parse import urlencode
    state = secrets.token_urlsafe(24)
    db.save_oauth_state(state, request.args.get("machine_guid"))
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "prompt": "select_account",
    }
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params)
    return jsonify({"ok": True, "oauth_ready": True, "authorization_url": url, "state": state})


def _oauth_redirect(token=None, error=None):
    """Bring the browser back to the Fusync AI UI with the session token in the URL fragment."""
    from urllib.parse import quote
    custom = os.getenv("GOOGLE_SUCCESS_REDIRECT", "").strip()
    if custom:
        base = custom
    elif os.getenv("VERCEL"):
        base = "/"
    else:
        base = "http://127.0.0.1:5137/"
    if error:
        return redirect(f"{base}?google_auth=error&reason={quote(error)}", code=302)
    return redirect(f"{base}?google_auth=success#access_token={quote(token or '')}", code=302)


@app.get("/api/v1/auth/google/callback")
def google_callback():
    code = request.args.get("code", "")
    state = request.args.get("state", "")
    saved = db.pop_oauth_state(state) if state else None
    if not saved:
        return _oauth_redirect(error="Invalid or expired Google OAuth state.")
    client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
    redirect_uri = os.getenv("GOOGLE_REDIRECT_URI", "http://127.0.0.1:5138/api/v1/auth/google/callback")
    if not (client_id and client_secret and code):
        return _oauth_redirect(error="Google OAuth credentials not configured.")
    import requests
    try:
        tok = requests.post(
            "https://oauth2.googleapis.com/token",
            data={"code": code, "client_id": client_id, "client_secret": client_secret,
                  "redirect_uri": redirect_uri, "grant_type": "authorization_code"},
            timeout=15,
        ).json()
        access = tok.get("access_token")
        if not access:
            return _oauth_redirect(error=tok.get("error_description", "Google token exchange failed."))
        info = requests.get("https://www.googleapis.com/oauth2/v3/userinfo",
                            headers={"Authorization": f"Bearer {access}"}, timeout=15).json()
    except Exception as e:
        return _oauth_redirect(error=f"Google OAuth error: {e}")
    email = str(info.get("email") or "").strip().lower()
    if not email:
        return _oauth_redirect(error="Google account did not return an email.")
    sub = str(info.get("sub") or "")
    user = db.get_user_by_email(email)
    if not user:
        user = db.create_user(email, info.get("name") or email.split("@")[0], None,
                              auth_provider="google", provider_sub=sub,
                              machine_guid=saved.get("machine_guid"))
    else:
        db.update_last_login(user["id"], saved.get("machine_guid"))
        user = db.get_user_by_id(user["id"])
    token = auth.create_token(user)
    return _oauth_redirect(token=token)


if __name__ == "__main__":
    port = int(os.getenv("FUSYNC_GATEWAY_PORT", "5138"))
    print(f"Fusync ID Gateway running on http://127.0.0.1:{port}")
    app.run(host="127.0.0.1", port=port, debug=False, threaded=True, use_reloader=False)
