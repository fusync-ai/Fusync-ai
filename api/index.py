"""Fusync AI - Unified Vercel Serverless Entrypoint.

Serves the full Fusync AI web interface at `/` and the versioned cloud API at
`/api/v1/*`, plus proxies legacy `/api/*` routes used by the desktop UI.

Serverless-safe:
  * SQLite DBs and JWT secret live in /tmp/fusync_data (or FUSYNC_DATA_DIR).
  * Optional Turso (libSQL) via TURSO_DATABASE_URL / TURSO_AUTH_TOKEN when installed.
  * No Windows GUI, pywebview, system tray, or global hotkeys are imported.
"""

from __future__ import annotations

import base64
import io
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if os.environ.get("VERCEL"):
    os.environ.setdefault("FUSYNC_DATA_DIR", "/tmp/fusync_data")
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from flask import Flask, Response, jsonify, redirect, request, send_from_directory  # noqa: E402

from backend import db as local_db  # noqa: E402
from backend.models_catalog import MODELS, list_models, resolve_model  # noqa: E402
from backend.passkeys import validate_key, read_keys_from_file  # noqa: E402
from backend.providers import (  # noqa: E402
    stream_with_fallback, provider_configured, merge_env_keys,
    configured_provider_names, redact_secrets, ENV_KEY_MAP,
)
from backend.actions import parse_local_intent  # noqa: E402
from gateway_server import db as gw_db, auth as gw_auth  # noqa: E402
from desktop_app.seasonal import resolve_season  # noqa: E402

local_db.init_db()
gw_db.init_db()

REPO = "fusync-ai/Fusync-ai"
SETUP_ASSET = "Fusync-AI-Setup.exe"
GUEST_MESSAGE_LIMIT = 15
AUTH_FREE_MESSAGE_LIMIT = 25
AUTH_FREE_UPLOAD_LIMIT = 5
PRO_MESSAGE_LIMIT = 500
PRO_UPLOAD_LIMIT = 50


def _body():
    return request.get_json(silent=True) or {}


def _config():
    return merge_env_keys(local_db.get_all_settings())


def _guest_token(guid: str):
    """Short-lived signed guest identity token (not a Fusync ID JWT)."""
    import jwt
    payload = {
        "sub": f"guest:{guid}",
        "machine_guid": guid,
        "role": "guest",
        "iat": gw_db.utc_now(),
        "exp": gw_db.utc_now() + __import__("datetime").timedelta(days=7),
        "iss": "fusync-guest",
    }
    return jwt.encode(payload, gw_db.get_jwt_secret(), algorithm="HS256")


def _user_from_request():
    header = request.headers.get("Authorization", "")
    if header.lower().startswith("bearer "):
        payload = gw_auth.decode_token(header[7:].strip())
        if payload:
            try:
                u = gw_db.get_user_by_id(int(payload.get("sub")))
                if u:
                    return u
            except Exception:
                pass
    # Desktop sessions also persist their JWT in local settings
    cached = local_db.get_authenticated_user()
    if cached:
        try:
            return gw_db.get_user_by_email(cached.get("email", ""))
        except Exception:
            return None
    return None


def _tier_info(user=None, guid=""):
    user = user if user is not None else _user_from_request()
    pro_key = None
    if user:
        pub = gw_auth.user_public(user)
        is_pro = pub["pass_active"]
        pro_key = pub.get("pass_key")
    else:
        state = local_db.get_pass_state()
        is_pro = state.get("tier") == "pro"
        pro_key = state.get("pass_key")
    if is_pro:
        tier, limits = "pro", {
            "messages_24h": PRO_MESSAGE_LIMIT,
            "uploads_per_day": PRO_UPLOAD_LIMIT,
            "screen_per_day": 50,
            "vision": True,
            "files": True,
            "advanced_tools": True,
            "sync_enabled": True,
            "label": "Fusync AI Pro Pass",
        }
    elif user:
        tier, limits = "free", {
            "messages_24h": AUTH_FREE_MESSAGE_LIMIT,
            "uploads_per_day": AUTH_FREE_UPLOAD_LIMIT,
            "screen_per_day": 0,
            "vision": True,
            "files": True,
            "advanced_tools": True,
            "sync_enabled": True,
            "label": "Fusync ID Free",
        }
    else:
        tier, limits = "guest", {
            "messages_24h": GUEST_MESSAGE_LIMIT,
            "uploads_per_day": 3,
            "screen_per_day": 0,
            "vision": False,
            "files": False,
            "advanced_tools": False,
            "sync_enabled": False,
            "label": "Guest",
        }
    return tier, limits, user, pro_key


def _usage(tier, limits, user=None):
    now = local_db.utc_now()
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    msg_used = local_db.usage_count_since("message", local_db.rolling_window_start(24))
    up_used = local_db.usage_count_since("upload", day_start)
    scr_used = local_db.usage_count_since("screen", day_start)
    return {
        "tier": tier,
        "authenticated": bool(user),
        "user": gw_auth.user_public(user) if user else None,
        "limits": limits,
        "used": {"messages_24h": msg_used, "uploads_today": up_used, "screen_today": scr_used},
        "remaining": {
            "messages_24h": max(0, limits["messages_24h"] - msg_used),
            "uploads_today": max(0, limits["uploads_per_day"] - up_used),
            "screen_today": max(0, limits["screen_per_day"] - scr_used),
        },
        "window": {"messages": "rolling_24h", "uploads": "utc_day", "screen": "utc_day"},
    }


def _auth_wall(feature):
    reasons = {
        "vision": "Sign in with your Fusync Account to analyze images, upload files, and unlock higher daily limits.",
        "files": "Sign in with your Fusync Account to upload and summarize PDF, DOCX, TXT, and CSV documents.",
        "screen": "Sign in with your Fusync Account to use Screen Vision and analyze what is on your display.",
        "advanced_tools": "Sign in with your Fusync Account to use advanced PC automation tools.",
        "pass": "Sign in with your Fusync Account to activate and link a Fusync AI Pro Pass.",
        "sync": "Sign in with your Fusync Account to sync chat history across sessions.",
    }
    return jsonify({
        "ok": False,
        "auth_required": True,
        "feature": feature,
        "reason": reasons.get(feature, "Sign in with your Fusync Account to unlock this feature."),
    }), 401


def _require_auth(feature):
    _, _, user, _ = _tier_info()
    if not user:
        return None, _auth_wall(feature)
    return user, None


def _identity_payload(guid=""):
    tier, limits, user, _ = _tier_info()
    season = resolve_season(local_db.get_setting("season_override", "auto"))
    return {
        "ok": True,
        "authenticated": bool(user),
        "role": "pro" if tier == "pro" else ("user" if user else "guest"),
        "badge": "Pro Pass" if tier == "pro" else ("Verified Fusync User" if user else "Guest"),
        "user": gw_auth.user_public(user) if user else None,
        "machine_guid": guid or local_db.get_machine_guid(),
        "usage": _usage(tier, limits, user),
        "models": list_models(_config(), is_pro=(tier == "pro")),
        "active_model": local_db.get_setting("active_model", "chatgpt"),
        "season": season,
    }


def _apply_login(data):
    user = data.get("user") or {}
    if user.get("pass_active") and user.get("pass_key"):
        local_db.set_pass_state("pro", user["pass_key"], duration_days=365)
    local_db.save_auth_user(user, data.get("token", ""))
    local_db.migrate_guest_to_user()


v1 = Flask("fusync_v1")


@v1.get("/api/v1/health")
def v1_health():
    season = resolve_season(local_db.get_setting("season_override", "auto"))
    cfg = _config()
    configured = [m["label"] for m in list_models(cfg) if m["configured"]]
    tier, limits, user, _ = _tier_info()
    return jsonify({
        "ok": True,
        "app": "Fusync AI",
        "service": "Fusync AI Cloud Gateway",
        "version": "1.0.0",
        "time": datetime.now(timezone.utc).isoformat(),
        "season": {
            "active": season["active_season"],
            "label": season["label"],
            "icon": season["icon"],
            "mode": season["mode"],
        },
        "models": {
            "available": [m["label"] for m in list_models(cfg)],
            "configured": configured,
            "active": local_db.get_setting("active_model", "chatgpt"),
        },
        "auth": {
            "tier": tier,
            "authenticated": bool(user),
            "google_oauth_ready": bool(os.getenv("GOOGLE_CLIENT_ID", "").strip()),
        },
        "providers": {
            "configured": configured_provider_names(cfg),
            "env_keys": list(ENV_KEY_MAP.values()),
        },
        "limits": limits,
        "download": "/download/windows",
    })


@v1.post("/api/v1/device/handshake")
@v1.post("/api/v1/auth/guest")
def v1_handshake():
    data = _body()
    guid = str(data.get("machine_guid") or data.get("device_id") or local_db.get_machine_guid()).strip()[:128]
    local_db.set_setting("machine_guid", guid)
    gw_db.touch_guest(guid)
    ident = _identity_payload(guid)
    ident.update({
        "device_id": guid,
        "guest_token": _guest_token(guid),
        "guest_session": True,
    })
    return jsonify(ident)


@v1.post("/api/v1/auth/register")
def v1_register():
    data = _body()
    email = str(data.get("email") or "").strip().lower()
    password = str(data.get("password") or "")
    name = str(data.get("display_name") or "").strip()
    guid = str(data.get("machine_guid") or data.get("device_id") or local_db.get_machine_guid()).strip()[:128]
    import re
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
        return jsonify({"ok": False, "error": "Enter a valid email address."}), 400
    if len(password) < 8:
        return jsonify({"ok": False, "error": "Password must be at least 8 characters."}), 400
    if gw_db.get_user_by_email(email):
        return jsonify({"ok": False, "error": "An account with this email already exists. Try signing in."}), 409
    user = gw_db.create_user(email, name or email.split("@")[0], gw_auth.hash_password(password), machine_guid=guid)
    token = gw_auth.create_token(user)
    _apply_login({"token": token, "user": gw_auth.user_public(user)})
    return jsonify({
        "ok": True,
        "token": token,
        "user": gw_auth.user_public(user),
        "identity": _identity_payload(guid),
        "guest_session_migrated": True,
        "message": "Fusync Account created. Your guest chat has been linked to your account.",
    })


@v1.post("/api/v1/auth/login")
def v1_login():
    data = _body()
    email = str(data.get("email") or "").strip().lower()
    password = str(data.get("password") or "")
    guid = str(data.get("machine_guid") or data.get("device_id") or local_db.get_machine_guid()).strip()[:128]
    user = gw_db.get_user_by_email(email)
    if not user or not gw_auth.verify_password(password, user.get("password_hash")):
        return jsonify({"ok": False, "error": "Incorrect email or password."}), 401
    gw_db.update_last_login(user["id"], guid)
    user = gw_db.get_user_by_id(user["id"])
    token = gw_auth.create_token(user)
    _apply_login({"token": token, "user": gw_auth.user_public(user)})
    return jsonify({
        "ok": True,
        "token": token,
        "user": gw_auth.user_public(user),
        "identity": _identity_payload(guid),
        "guest_session_migrated": True,
        "message": "Signed in to your Fusync Account.",
    })


@v1.get("/api/v1/auth/me")
def v1_me():
    _, _, user, _ = _tier_info()
    if not user:
        return jsonify({"ok": False, "error": "Authentication required.", "code": "auth_required"}), 401
    return jsonify({"ok": True, "user": gw_auth.user_public(user), "identity": _identity_payload()})


@v1.post("/api/v1/auth/logout")
def v1_logout():
    local_db.clear_auth_user()
    return jsonify({"ok": True, "message": "Signed out.", "identity": _identity_payload()})


@v1.get("/api/v1/auth/google/start")
@v1.get("/api/auth/google/start")
def v1_google_start():
    """Start real Google OAuth2 with prompt=select_account so Gmail accounts appear."""
    cid = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    if not cid:
        return jsonify({
            "ok": False,
            "oauth_ready": False,
            "code": "oauth_not_configured",
            "error": "Continue with Google needs GOOGLE_CLIENT_ID in Vercel environment variables (or .env).",
        }), 501
    import secrets
    from urllib.parse import urlencode
    state = secrets.token_urlsafe(24)
    gw_db.save_oauth_state(state, local_db.get_machine_guid())
    redirect_uri = os.getenv("GOOGLE_REDIRECT_URI", f"{request.host_url.rstrip('/')}/api/v1/auth/google/callback")
    params = {
        "client_id": cid,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "prompt": "select_account",
    }
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params)
    return jsonify({"ok": True, "oauth_ready": True, "authorization_url": url, "state": state})


def _google_redirect(token=None, error=None):
    from urllib.parse import quote
    if error:
        return redirect(f"/?google_auth=error&reason={quote(error)}", code=302)
    return redirect(f"/?google_auth=success#access_token={quote(token or '')}", code=302)


@v1.get("/api/v1/auth/google/callback")
@v1.get("/api/auth/google/callback")
def v1_google_callback():
    """Exchange the Google authorization code, create/link the Fusync Account, return to UI."""
    code = request.args.get("code", "")
    state = request.args.get("state", "")
    saved = gw_db.pop_oauth_state(state) if state else None
    if not saved:
        return _google_redirect(error="Invalid or expired Google OAuth state.")
    cid = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    secret = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
    redirect_uri = os.getenv("GOOGLE_REDIRECT_URI", f"{request.host_url.rstrip('/')}/api/v1/auth/google/callback")
    if not (cid and secret and code):
        return _google_redirect(error="Google OAuth credentials are not fully configured.")
    import requests as _req
    try:
        tok = _req.post(
            "https://oauth2.googleapis.com/token",
            data={"code": code, "client_id": cid, "client_secret": secret,
                  "redirect_uri": redirect_uri, "grant_type": "authorization_code"},
            timeout=15,
        ).json()
        access = tok.get("access_token")
        if not access:
            return _google_redirect(error=tok.get("error_description", "Google token exchange failed."))
        info = _req.get("https://www.googleapis.com/oauth2/v3/userinfo",
                        headers={"Authorization": f"Bearer {access}"}, timeout=15).json()
    except Exception as e:
        return _google_redirect(error=f"Google OAuth error: {e}")
    email = str(info.get("email") or "").strip().lower()
    if not email:
        return _google_redirect(error="Google account did not return an email.")
    sub = str(info.get("sub") or "")
    user = gw_db.get_user_by_email(email)
    if not user:
        user = gw_db.create_user(email, info.get("name") or email.split("@")[0], None,
                                 auth_provider="google", provider_sub=sub,
                                 machine_guid=saved.get("machine_guid"))
    else:
        gw_db.update_last_login(user["id"], saved.get("machine_guid"))
        user = gw_db.get_user_by_id(user["id"])
    token = gw_auth.create_token(user)
    _apply_login({"token": token, "user": gw_auth.user_public(user)})
    return _google_redirect(token=token)


@v1.post("/api/v1/auth/google/complete")
def v1_google_complete():
    """Verify the JWT returned in the OAuth fragment and persist the session."""
    token = str(_body().get("token") or "").strip()
    payload = gw_auth.decode_token(token)
    if not payload:
        return jsonify({"ok": False, "error": "Invalid Google sign-in session."}), 401
    try:
        user = gw_db.get_user_by_id(int(payload.get("sub")))
    except Exception:
        user = None
    if not user:
        return jsonify({"ok": False, "error": "Google account not found."}), 401
    _apply_login({"token": token, "user": gw_auth.user_public(user)})
    return jsonify({
        "ok": True,
        "token": token,
        "user": gw_auth.user_public(user),
        "identity": _identity_payload(),
        "message": "Signed in with Google.",
    })


@v1.get("/api/v1/season")
@v1.post("/api/v1/season")
def v1_season():
    if request.method == "POST":
        override = str(_body().get("override") or "auto").strip().lower()
        if override not in {"auto", "winter", "spring", "summer", "monsoon", "autumn"}:
            return jsonify({"ok": False, "error": "Unknown season."}), 400
        local_db.set_setting("season_override", override)
    return jsonify({"ok": True, "season": resolve_season(local_db.get_setting("season_override", "auto"))})


@v1.get("/api/v1/models")
@v1.post("/api/v1/models")
def v1_models():
    if request.method == "POST":
        model = str(_body().get("model") or "").strip().lower()
        if model not in MODELS:
            return jsonify({"ok": False, "error": "Unknown model."}), 400
        local_db.set_setting("active_model", model)
    tier, _, _, _ = _tier_info()
    return jsonify({
        "ok": True,
        "models": list_models(_config(), is_pro=(tier == "pro")),
        "active_model": local_db.get_setting("active_model", "chatgpt"),
    })


@v1.post("/api/v1/pass/activate")
@v1.post("/api/v1/auth/pass/activate")
def v1_pass_activate():
    _, err = _require_auth("pass")
    if err:
        return err
    key = str(_body().get("key") or "").strip()
    ok, norm, reason = validate_key(key)
    if not ok:
        return jsonify({"ok": False, "error": reason}), 400
    user = _user_from_request()
    if user:
        from datetime import timedelta
        gw_db.set_user_pass(user["id"], norm, (gw_db.utc_now() + timedelta(days=365)).isoformat())
        _apply_login({"token": local_db.get_setting("auth_token", ""), "user": gw_auth.user_public(gw_db.get_user_by_id(user["id"]))})
    else:
        local_db.set_pass_state("pro", norm, duration_days=365)
    return jsonify({"ok": True, "message": "Fusync AI Pro Pass activated.", "identity": _identity_payload()})


@v1.post("/api/v1/pass/deactivate")
@v1.post("/api/v1/auth/pass/deactivate")
def v1_pass_deactivate():
    _, err = _require_auth("pass")
    if err:
        return err
    user = _user_from_request()
    if user:
        gw_db.set_user_pass(user["id"], None, None)
        _apply_login({"token": local_db.get_setting("auth_token", ""), "user": gw_auth.user_public(gw_db.get_user_by_id(user["id"]))})
    local_db.reset_to_free()
    return jsonify({"ok": True, "message": "Returned to Free tier.", "identity": _identity_payload()})


@v1.post("/api/v1/chat/stream")
@v1.post("/api/v1/chat")
def v1_chat():
    data = _body()
    text = str(data.get("message") or data.get("text") or "").strip()
    attachments = data.get("attachments") or []
    tier, limits, user, _ = _tier_info()

    # Guests get 3 uploads/day; signed-in Free 5/day; Pro 50/day.
    usage = _usage(tier, limits, user)
    if attachments and usage["remaining"]["uploads_today"] <= 0:
        if not user:
            return _auth_wall("vision")
        return jsonify({"ok": False, "error": "Upload limit reached for your current tier.", "usage": usage}), 429
    intent = parse_local_intent(text) if text else None
    if intent and not user and intent.get("action") in {"open_app", "open_setting", "search_files", "open_path"}:
        return _auth_wall("advanced_tools")
    if not text and not attachments:
        return jsonify({"ok": False, "error": "Message is empty."}), 400

    if usage["remaining"]["messages_24h"] <= 0:
        return jsonify({"ok": False, "error": "Message limit reached for your current tier.", "usage": usage}), 429

    cid = data.get("conversation_id")
    if cid:
        convs = [c for c in local_db.list_conversations() if c["id"] == int(cid)]
        if not convs:
            cid = local_db.create_conversation("New chat")
    else:
        cid = local_db.create_conversation(text[:48] or "New chat")

    display_text = (text + ("\n\n" if text else "") + "[Attachments: " + ", ".join(a.get("name", "attachment") for a in attachments) + "]").strip() if attachments else text
    local_db.add_message(cid, "user", display_text)
    local_db.log_usage("message")
    history = local_db.get_messages(cid)[:-1]

    cfg = _config()
    model_id = str(data.get("model") or local_db.get_setting("active_model", "chatgpt")).strip().lower()
    cat_provider, cat_model = resolve_model(model_id, cfg, is_pro=(tier == "pro"))
    provider = cat_provider or cfg.get("primary_provider") or "openai"
    if cat_provider and cat_model:
        cfg[f"{cat_provider}_model"] = cat_model
        if provider_configured(cat_provider, cfg):
            cfg["primary_provider"] = cat_provider
        else:
            configured = configured_provider_names(cfg)
            if configured:
                provider = configured[0]
                cfg["primary_provider"] = provider

    def sse(obj):
        return "data: " + json.dumps(obj, ensure_ascii=False) + "\n\n"

    def generate():
        yield sse({"type": "start", "conversation_id": cid})
        full = []
        used = None
        errored = None
        try:
            from backend.app import build_messages_for_provider
            messages = build_messages_for_provider(history, text, attachments)
            for event in stream_with_fallback(messages, cfg, preferred=provider):
                if event.get("type") == "delta":
                    full.append(event.get("content", ""))
                elif event.get("type") == "meta":
                    used = event.get("provider")
                elif event.get("type") == "error":
                    errored = event.get("error")
                yield sse(event)
        except Exception as e:
            errored = redact_secrets(str(e), cfg)
            yield sse({"type": "error", "error": errored})

        final_text = "".join(full).strip()
        if not final_text and errored and "No AI provider API key" in errored:
            env_list = ", ".join(f"`{k}`" for k in ENV_KEY_MAP.values())
            final_text = (
                "**Fusync AI is live.** Your guest session is active (15 messages/day, 3 uploads/day) "
                f"with the **{resolve_season(local_db.get_setting('season_override', 'auto'))['label']}** theme applied. "
                f"To enable live model answers, add one of {env_list} "
                "to the Vercel project environment variables and redeploy. "
                "Sign in with Fusync ID for 5 uploads/day and higher limits."
            )
            yield sse({"type": "delta", "content": final_text})
        if final_text:
            local_db.add_message(cid, "assistant", final_text)
        elif errored:
            local_db.add_message(cid, "assistant", f"\u26a0\ufe0f {errored}")
        yield sse({
            "type": "final",
            "conversation_id": cid,
            "provider": used,
            "usage": _usage(tier, limits, user),
            "season": resolve_season(local_db.get_setting("season_override", "auto")),
        })

    return Response(generate(), mimetype="text/event-stream", headers={
        "Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"
    })


@v1.get("/api/v1/conversations")
def v1_conversations():
    return jsonify({"ok": True, "conversations": local_db.list_conversations(request.args.get("q"))})


@v1.delete("/api/v1/conversations")
@v1.post("/api/v1/conversations/clear")
def v1_clear_conversations():
    local_db.clear_all_conversations()
    return jsonify({"ok": True, "message": "Chat history cleared."})


@v1.get("/api/v1/usage")
def v1_usage():
    tier, limits, user, _ = _tier_info()
    return jsonify({"ok": True, "usage": _usage(tier, limits, user)})


FALLBACK_DOWNLOAD_HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Download Desktop | Fusync AI</title>
<style>body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;font-family:'Segoe UI',system-ui,sans-serif;background:#f6f7fb;color:#151923}
.card{max-width:460px;background:#fff;border:1px solid #e2e6f0;border-radius:20px;padding:36px;box-shadow:0 18px 50px rgba(15,23,42,.08);text-align:center}
h1{margin:0 0 10px;font-size:24px}p{color:#5b6478;line-height:1.6;margin:0 0 20px}
a{display:inline-block;padding:11px 20px;border-radius:11px;background:#1d4ed8;color:#fff;text-decoration:none;font-weight:600}
small{display:block;margin-top:16px;color:#7b8496}</style></head>
<body><div class="card"><h1>Fusync AI Desktop</h1>
<p>The Windows 11 installer is being prepared for release. Check the GitHub Releases page for the latest <strong>Fusync-AI-Setup.exe</strong> build.</p>
<a href="https://github.com/fusync-ai/Fusync-ai/releases" rel="noopener">View GitHub Releases</a>
<small>Pre-installed on Fusync All-in-One PCs • fusync-ai/Fusync-ai</small></div></body></html>"""


@v1.get("/api/v1/download/windows")
@v1.get("/download/windows")
def v1_download_windows():
    import requests
    try:
        r = requests.get(f"https://api.github.com/repos/{REPO}/releases/latest", timeout=6,
                         headers={"Accept": "application/vnd.github+json", "User-Agent": "FusyncAI"})
        if r.ok:
            for a in (r.json().get("assets") or []):
                if str(a.get("name", "")).lower() == SETUP_ASSET.lower():
                    return redirect(a["browser_download_url"], code=302)
    except Exception:
        pass
    return Response(FALLBACK_DOWNLOAD_HTML, mimetype="text/html", status=200)


# ---- Flask app composition ----
web = Flask("fusync_web", static_folder=None)
_original_wsgi = web.wsgi_app


GOOGLE_CLOUD_ROUTES = {"/api/auth/google/start", "/api/auth/google/callback"}


def _router(environ, start_response):
    path = environ.get("PATH_INFO", "")
    if path.startswith("/api/v1/") or path in GOOGLE_CLOUD_ROUTES:
        return v1.wsgi_app(environ, start_response)
    if path.startswith("/api/"):
        from backend.app import app as desktop_api
        return desktop_api.wsgi_app(environ, start_response)
    return _original_wsgi(environ, start_response)


web.wsgi_app = _router


@web.get("/")
def index():
    return send_from_directory(ROOT / "frontend", "index.html")


@web.get("/download/windows")
def download_windows_web():
    return v1_download_windows()


@web.get("/favicon.ico")
def favicon():
    ico = ROOT / "assets" / "fusync-ai.ico"
    if ico.exists():
        return send_from_directory(ROOT / "assets", "fusync-ai.ico")
    return ("", 204)


@web.get("/<path:filename>")
def serve_static(filename):
    safe = Path(filename)
    if ".." in safe.parts or safe.is_absolute():
        return jsonify({"ok": False, "error": "Not found"}), 404
    if filename.startswith("assets/"):
        candidates = [(ROOT / "assets", filename[len("assets/"):])]
    elif filename.startswith("vendor/"):
        candidates = [(ROOT / "frontend" / "vendor", filename[len("vendor/"):])]
    else:
        candidates = [
            (ROOT / "frontend", filename),
            (ROOT / "assets", filename),
            (ROOT / "frontend" / "vendor", filename),
        ]
    for base, rel in candidates:
        target = (base / rel).resolve()
        try:
            target.relative_to(base.resolve())
        except Exception:
            continue
        if target.is_file():
            return send_from_directory(base, rel)
    return jsonify({"ok": False, "error": "Not found"}), 404


# Vercel @vercel/python auto-detects the module-level Flask `app`.
app = web
