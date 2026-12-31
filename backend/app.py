import base64
import io
import json
import os
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, request, jsonify, Response, send_from_directory, redirect
from dotenv import load_dotenv

# local imports
import sys as _sys
if getattr(_sys, "frozen", False):
    # PyInstaller unpacks bundled frontend/assets into _MEIPASS
    RESOURCE_DIR = Path(getattr(_sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    BASE_DIR = Path(_sys.executable).resolve().parent  # writable data/pass folder
else:
    RESOURCE_DIR = Path(__file__).resolve().parent.parent
    BASE_DIR = RESOURCE_DIR
sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    from .db import (
        init_db, get_setting, set_setting, get_all_settings,
        get_pass_state, set_pass_state, reset_to_free,
        log_usage, get_usage_summary, get_authenticated_user,
        create_conversation, list_conversations, get_messages, add_message,
        rename_conversation, toggle_pin, delete_conversation, clear_all_conversations,
        get_machine_guid, save_auth_user, clear_auth_user, migrate_guest_to_user,
        PRO_LIMITS, FREE_LIMITS, GUEST_LIMITS, AUTH_FREE_LIMITS, get_conn, utc_iso
    )
    from .passkeys import ensure_pass_file, validate_key, read_keys_from_file
    from .providers import stream_with_fallback, provider_configured, merge_env_keys, configured_provider_names, provider_availability
    from .actions import parse_local_intent, execute_intent, get_pc_specs
    from .models_catalog import MODELS, list_models, resolve_model
except ImportError:
    from db import (
        init_db, get_setting, set_setting, get_all_settings,
        get_pass_state, set_pass_state, reset_to_free,
        log_usage, get_usage_summary, get_authenticated_user,
        create_conversation, list_conversations, get_messages, add_message,
        rename_conversation, toggle_pin, delete_conversation, clear_all_conversations,
        get_machine_guid, save_auth_user, clear_auth_user, migrate_guest_to_user,
        PRO_LIMITS, FREE_LIMITS, GUEST_LIMITS, AUTH_FREE_LIMITS, get_conn, utc_iso
    )
    from passkeys import ensure_pass_file, validate_key, read_keys_from_file
    from providers import stream_with_fallback, provider_configured, merge_env_keys, configured_provider_names, provider_availability
    from actions import parse_local_intent, execute_intent, get_pc_specs
    from models_catalog import MODELS, list_models, resolve_model

sys.path.insert(0, str(RESOURCE_DIR))
try:
    from desktop_app.seasonal import resolve_season
    from desktop_app import auth_client
except ImportError:
    from seasonal import resolve_season
    auth_client = None

load_dotenv(BASE_DIR / ".env")
load_dotenv(RESOURCE_DIR / ".env.example")  # harmless fallback for defaults

init_db()
ensure_pass_file()

FRONTEND_DIR = RESOURCE_DIR / "frontend"
ASSETS_DIR = RESOURCE_DIR / "assets"
DATA_DIR = BASE_DIR / "data"

app = Flask(__name__, static_folder=str(FRONTEND_DIR), static_url_path='')


def sse(data: dict):
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"


def get_config():
    # merge env + db settings (db overrides for keys the UI sets; env fills blanks)
    cfg = merge_env_keys(get_all_settings())
    if not cfg.get("primary_provider"):
        cfg["primary_provider"] = os.getenv("PRIMARY_PROVIDER", "openai")
    return cfg


def tier_allows_advanced(cfg):
    state = get_pass_state()
    return state.get("tier") == "pro"


SYSTEM_PROMPT = """You are Fusync AI, the official AI assistant pre-installed on Fusync All-in-One PCs.
You are helpful, clear, and practical. You can assist with writing, coding, explanations, summarizing documents, analyzing images, and Windows PC tasks.
When the user asks you to perform a local PC action, be explicit about what will happen. For sensitive actions, ask for confirmation.
Format answers with Markdown when helpful. Keep responses concise but complete."""


@app.get("/")
def index():
    return send_from_directory(str(FRONTEND_DIR), "index.html")


@app.get("/assets/<path:filename>")
def assets(filename):
    return send_from_directory(str(ASSETS_DIR), filename)


@app.get("/api/health")
def health():
    return jsonify({"ok": True, "app": "Fusync AI", "time": datetime.now(timezone.utc).isoformat()})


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


@app.get("/download/windows")
@app.get("/api/download/windows")
def download_windows():
    """Redirect to the latest GitHub Release Windows installer asset, or show a friendly fallback."""
    import requests as _req
    repo = "fusync-ai/Fusync-ai"
    asset = "Fusync-AI-Setup.exe"
    try:
        r = _req.get(f"https://api.github.com/repos/{repo}/releases/latest", timeout=6,
                     headers={"Accept": "application/vnd.github+json", "User-Agent": "FusyncAI"})
        if r.ok:
            for a in (r.json().get("assets") or []):
                if str(a.get("name", "")).lower() == asset.lower():
                    return redirect(a["browser_download_url"], code=302)
    except Exception:
        pass
    return Response(FALLBACK_DOWNLOAD_HTML, mimetype="text/html", status=200)


# --- Settings ---
KEY_SETTING_NAMES = {
    "openai_api_key", "gemini_api_key", "openrouter_api_key", "groq_api_key",
    "anthropic_api_key", "xai_api_key", "freellmapi_key",
}
SAFE_SETTING_KEYS = {
    "primary_provider",
    "openai_api_key", "openai_model",
    "gemini_api_key", "gemini_model",
    "openrouter_api_key", "openrouter_model",
    "groq_api_key", "groq_model",
    "anthropic_api_key", "anthropic_model",
    "xai_api_key", "xai_model",
    "freellmapi_key", "freellm_model",
    "launch_on_startup", "onboarding_done", "theme_accent",
    "season_override", "active_model",
}


def auth_wall(feature, reason=None):
    """Standard 401 response that tells the desktop UI to open the Fusync ID modal."""
    defaults = {
        "vision": "Sign in with your Fusync Account to analyze images, upload files, and unlock higher daily limits.",
        "files": "Sign in with your Fusync Account to upload and summarize PDF, DOCX, TXT, and CSV documents.",
        "screen": "Sign in with your Fusync Account to use Screen Vision and analyze what is on your display.",
        "advanced_tools": "Sign in with your Fusync Account to use advanced PC automation tools.",
        "image_generate": "Sign in with your Fusync Account to generate images with Fusync AI.",
        "pass": "Sign in with your Fusync Account to activate and link a Fusync AI Pro Pass.",
        "sync": "Sign in with your Fusync Account to sync chat history across sessions.",
    }
    return jsonify({
        "ok": False,
        "auth_required": True,
        "feature": feature,
        "reason": reason or defaults.get(feature, "Sign in with your Fusync Account to unlock this feature."),
    }), 401


def require_auth(feature):
    """Return (None, None) if authenticated, else (None, response)."""
    if get_authenticated_user():
        return None, None
    return None, auth_wall(feature)


def _mask_key(v):
    if not v:
        return ""
    if len(v) < 8:
        return "*" * len(v)
    return v[:4] + "*" * (len(v) - 8) + v[-4:]


def safe_settings(cfg):
    """Server-side settings view: key values are never sent to the client."""
    out = {k: v for k, v in cfg.items() if k not in KEY_SETTING_NAMES}
    for k in KEY_SETTING_NAMES:
        out[k + "_masked"] = _mask_key(cfg.get(k, ""))
        out[k + "_set"] = bool((cfg.get(k) or "").strip())
    return out


@app.get("/api/settings")
def api_get_settings():
    return jsonify({"ok": True, "settings": safe_settings(get_config())})


@app.post("/api/settings")
def api_save_settings():
    data = request.get_json(force=True) or {}
    current = get_config()
    for k, v in data.items():
        if k not in SAFE_SETTING_KEYS:
            continue
        value = "" if v is None else str(v).strip()
        if k in KEY_SETTING_NAMES:
            # Blank or masked placeholder means "keep the existing/env key".
            if not value or value == current.get(k + "_masked"):
                continue
        set_setting(k, value)
    # handle startup toggle
    if "launch_on_startup" in data:
        try:
            set_startup_enabled(str(data["launch_on_startup"]).lower() == "true")
        except Exception as e:
            return jsonify({"ok": False, "error": f"Saved settings, but startup toggle failed: {e}"}), 500
    return jsonify({"ok": True, "settings": safe_settings(get_config())})


# --- Auth, Identity, Models, Seasons ---
@app.get("/api/identity")
def api_identity():
    usage = get_usage_summary()
    cfg = get_config()
    user = usage.get("user")
    role = "pro" if usage.get("tier") == "pro" else ("user" if user else "guest")
    return jsonify({
        "ok": True,
        "authenticated": bool(user),
        "role": role,
        "badge": "Pro Pass" if role == "pro" else ("Verified Fusync User" if user else "Guest"),
        "user": user,
        "machine_guid": usage.get("machine_guid"),
        "usage": usage,
        "models": list_models(cfg, is_pro=(usage.get("tier") == "pro")),
        "active_model": get_setting("active_model", "chatgpt"),
        "gateway_available": auth_client.gateway_available() if auth_client else False,
    })


@app.post("/api/auth/guest")
def api_auth_guest():
    if auth_client:
        res = auth_client.register_guest()
        if res:
            return jsonify(res)
    return jsonify({"ok": True, "machine_guid": get_machine_guid(), "authenticated": False})


@app.post("/api/auth/register")
def api_auth_register():
    if not auth_client:
        return jsonify({"ok": False, "error": "Gateway client unavailable."}), 503
    data = request.get_json(force=True) or {}
    status, result = auth_client.register(data.get("email", ""), data.get("password", ""), data.get("display_name", ""))
    if status >= 400:
        return jsonify(result), status
    return jsonify({
        "ok": True,
        "token": result.get("token"),
        "user": db_get_safe_user(),
        "migrated_conversations": result.get("guest_session_migrated"),
        "usage": get_usage_summary(),
    })


@app.post("/api/auth/login")
def api_auth_login():
    if not auth_client:
        return jsonify({"ok": False, "error": "Gateway client unavailable."}), 503
    data = request.get_json(force=True) or {}
    status, result = auth_client.login(data.get("email", ""), data.get("password", ""))
    if status >= 400:
        return jsonify(result), status
    return jsonify({
        "ok": True,
        "token": result.get("token"),
        "user": db_get_safe_user(),
        "migrated_conversations": result.get("guest_session_migrated"),
        "usage": get_usage_summary(),
    })


@app.post("/api/auth/logout")
def api_auth_logout():
    if auth_client:
        auth_client.logout()
    else:
        clear_auth_user()
    return jsonify({"ok": True, "usage": get_usage_summary()})


@app.get("/api/auth/google/start")
def api_auth_google_start():
    if not auth_client:
        return jsonify({"ok": False, "oauth_ready": False, "error": "Gateway unavailable."}), 503
    status, result = auth_client.google_oauth_start()
    return jsonify(result), status


@app.post("/api/auth/google/complete")
def api_auth_google_complete():
    if not auth_client:
        return jsonify({"ok": False, "error": "Gateway unavailable."}), 503
    data = request.get_json(force=True) or {}
    status, result = auth_client.google_oauth_complete(data.get("token", ""))
    if status >= 400:
        return jsonify(result), status
    return jsonify({**result, "usage": get_usage_summary()})


@app.get("/api/season")
def api_season():
    return jsonify({"ok": True, "season": resolve_season(get_setting("season_override", "auto"))})


@app.post("/api/season")
def api_season_set():
    data = request.get_json(force=True) or {}
    override = str(data.get("override") or "auto").strip().lower()
    valid = {"auto", "winter", "spring", "summer", "monsoon", "autumn"}
    if override not in valid:
        return jsonify({"ok": False, "error": "Unknown season."}), 400
    set_setting("season_override", override)
    return jsonify({"ok": True, "season": resolve_season(override)})


@app.get("/api/models")
def api_models():
    cfg = get_config()
    usage = get_usage_summary()
    return jsonify({
        "ok": True,
        "models": list_models(cfg, is_pro=(usage["tier"] == "pro")),
        "active_model": get_setting("active_model", "chatgpt"),
    })


@app.post("/api/models/select")
def api_models_select():
    data = request.get_json(force=True) or {}
    model_id = str(data.get("model") or "").strip().lower()
    if model_id not in MODELS:
        return jsonify({"ok": False, "error": "Unknown model."}), 400
    set_setting("active_model", model_id)
    return jsonify({"ok": True, "active_model": model_id})


@app.post("/api/sync/status")
def api_sync_status():
    _, err = require_auth("sync")
    if err:
        return err
    migrated = migrate_guest_to_user()
    return jsonify({"ok": True, "synced": True, "migrated_conversations": migrated, "usage": get_usage_summary()})


def db_get_safe_user():
    user = get_authenticated_user()
    return user


# --- Usage / Pass ---
@app.get("/api/usage")
def api_usage():
    return jsonify({"ok": True, "usage": get_usage_summary()})


@app.post("/api/pass/activate")
def api_pass_activate():
    _, err = require_auth("pass")
    if err:
        return err
    data = request.get_json(force=True) or {}
    key = (data.get("key") or "").strip()
    if auth_client:
        status, result = auth_client.activate_pass(key)
        if status >= 400:
            return jsonify(result), status
        return jsonify({"ok": True, "message": "Fusync AI Pro Pass activated and linked to your Fusync Account.", "usage": get_usage_summary()})
    ok, norm, reason = validate_key(key)
    if not ok:
        return jsonify({"ok": False, "error": reason}), 400
    # check if key is in demo list or generally valid signature; track redemption locally
    known = read_keys_from_file()
    # accept any validly signed key; if it's a known demo key, enforce single-use
    conn = get_conn()
    row = conn.execute("SELECT * FROM pass_keys WHERE key=?", (norm,)).fetchone()
    if row and row["redeemed"]:
        conn.close()
        return jsonify({"ok": False, "error": "This pass key has already been redeemed on this device."}), 400
    # if known list exists and key not in it, still allow if signature valid (OEM flexibility) but mark as redeemed
    conn.execute("INSERT OR IGNORE INTO pass_keys (key, tier, duration_days, redeemed, redeemed_at) VALUES (?, 'pro', 365, 0, NULL)", (norm,))
    conn.execute("UPDATE pass_keys SET redeemed=1, redeemed_at=? WHERE key=?", (utc_iso(), norm))
    conn.commit()
    conn.close()
    set_pass_state("pro", pass_key=norm, duration_days=365)
    return jsonify({"ok": True, "message": "Fusync AI Pro Pass activated.", "usage": get_usage_summary()})


@app.post("/api/pass/deactivate")
def api_pass_deactivate():
    _, err = require_auth("pass")
    if err:
        return err
    if auth_client:
        auth_client.deactivate_pass()
    else:
        reset_to_free()
    return jsonify({"ok": True, "message": "Returned to Free tier.", "usage": get_usage_summary()})


# --- Conversations ---
@app.get("/api/conversations")
def api_list_conversations():
    q = request.args.get("q")
    return jsonify({"ok": True, "conversations": list_conversations(q)})


@app.post("/api/conversations")
def api_create_conversation():
    data = request.get_json(silent=True) or {}
    title = data.get("title") or "New chat"
    cid = create_conversation(title)
    return jsonify({"ok": True, "id": cid, "conversation": {"id": cid, "title": title}})


@app.get("/api/conversations/<int:cid>/messages")
def api_get_messages(cid):
    return jsonify({"ok": True, "messages": get_messages(cid)})


@app.patch("/api/conversations/<int:cid>")
def api_patch_conversation(cid):
    data = request.get_json(force=True) or {}
    if "title" in data:
        rename_conversation(cid, data["title"])
    if data.get("toggle_pin"):
        toggle_pin(cid)
    return jsonify({"ok": True})


@app.delete("/api/conversations/<int:cid>")
def api_delete_conversation(cid):
    delete_conversation(cid)
    return jsonify({"ok": True})


@app.delete("/api/conversations")
@app.post("/api/conversations/clear")
def api_clear_conversations():
    clear_all_conversations()
    return jsonify({"ok": True, "message": "Chat history cleared."})


# --- File extraction ---
def extract_text_from_upload(file_storage):
    name = (file_storage.filename or "upload").lower()
    data = file_storage.read()
    if name.endswith(".txt") or name.endswith(".md") or name.endswith(".csv") or name.endswith(".log"):
        try:
            text = data.decode("utf-8", errors="ignore")
        except Exception:
            text = data.decode("latin-1", errors="ignore")
        return text, "text"
    if name.endswith(".pdf"):
        try:
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(data))
            pages = []
            for i, page in enumerate(reader.pages[:30]):
                pages.append(page.extract_text() or "")
            return "\n\n".join(pages).strip(), "pdf"
        except Exception as e:
            return f"[Could not extract PDF text: {e}]", "pdf"
    if name.endswith(".docx"):
        try:
            import docx
            doc = docx.Document(io.BytesIO(data))
            return "\n".join(p.text for p in doc.paragraphs), "docx"
        except Exception as e:
            return f"[Could not extract DOCX text: {e}]", "docx"
    # fallback try as text
    try:
        return data.decode("utf-8", errors="ignore"), "unknown"
    except Exception:
        return "[Unsupported file type for text extraction. You can still ask about this file by name.]", "unknown"


@app.post("/api/upload")
def api_upload():
    # Guests get 3 uploads/day; signed-in Free 5/day; Pro Pass 50/day.
    usage = get_usage_summary()
    if usage["remaining"]["uploads_today"] <= 0:
        if not usage["authenticated"]:
            return auth_wall(
                "vision",
                "You've used your 3 free guest uploads today. Sign in with Fusync ID for 5 uploads/day, "
                "or activate a Pro Pass for 50/day.",
            )
        return jsonify({"ok": False, "error": "Upload limit reached for your current tier.", "usage": usage}), 429
    if "file" not in request.files:
        return jsonify({"ok": False, "error": "No file uploaded."}), 400
    f = request.files["file"]
    name = f.filename or "upload"
    lower = name.lower()
    # allow images and docs
    is_image = any(lower.endswith(ext) for ext in [".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"])
    is_doc = any(lower.endswith(ext) for ext in [".pdf", ".txt", ".md", ".csv", ".log", ".docx"])
    if not (is_image or is_doc):
        return jsonify({"ok": False, "error": "Unsupported file type. Use image, PDF, TXT, MD, CSV, LOG, or DOCX."}), 400

    f.stream.seek(0)
    raw = f.read()
    if len(raw) > 12 * 1024 * 1024:
        return jsonify({"ok": False, "error": "File too large (max 12 MB)."}), 400

    log_usage("upload")
    if is_image:
        mime = "image/png"
        if lower.endswith('.jpg') or lower.endswith('.jpeg'): mime = 'image/jpeg'
        elif lower.endswith('.webp'): mime = 'image/webp'
        elif lower.endswith('.gif'): mime = 'image/gif'
        elif lower.endswith('.bmp'): mime = 'image/bmp'
        b64 = base64.b64encode(raw).decode('ascii')
        return jsonify({
            "ok": True,
            "file": {
                "name": name,
                "kind": "image",
                "mime": mime,
                "data_base64": b64,
                "size": len(raw),
            },
            "usage": get_usage_summary(),
        })
    else:
        # reconstruct storage-like object for extractor
        class _FS:
            filename = name
            def read(self): return raw
        text, kind = extract_text_from_upload(_FS())
        # cap text length to keep prompts reasonable
        max_chars = 20000
        trimmed = text[:max_chars]
        return jsonify({
            "ok": True,
            "file": {
                "name": name,
                "kind": "doc",
                "doc_type": kind,
                "text": trimmed,
                "truncated": len(text) > max_chars,
                "size": len(raw),
            },
            "usage": get_usage_summary(),
        })


# --- Screen capture ---
@app.post("/api/screen/capture")
def api_screen_capture():
    _, err = require_auth("screen")
    if err:
        return err
    usage = get_usage_summary()
    if usage["tier"] != "pro":
        return jsonify({"ok": False, "error": "Screen Vision is available on Fusync AI Pro Pass. Upgrade in My Pass to use this feature.", "usage": usage}), 403
    if usage["remaining"]["screen_today"] <= 0:
        return jsonify({"ok": False, "error": "Screen Vision daily limit reached for your plan.", "usage": usage}), 429
    try:
        from PIL import ImageGrab
        img = ImageGrab.grab()
        # downscale for size
        img.thumbnail((1600, 1600))
        buf = io.BytesIO()
        img.save(buf, format="PNG", optimize=True)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        log_usage("screen")
        return jsonify({"ok": True, "file": {"name": "screen-capture.png", "kind": "image", "mime": "image/png", "data_base64": b64}, "usage": get_usage_summary()})
    except Exception as e:
        return jsonify({"ok": False, "error": f"Screen capture failed: {e}"}), 500


# --- Local actions ---
@app.post("/api/actions/execute")
def api_action_execute():
    data = request.get_json(force=True) or {}
    intent = data.get("intent") or {}
    # Only allow safe actions
    action = intent.get("action")
    if action not in {"pc_specs", "open_app", "open_setting", "search_files", "open_path", "image_generate"}:
        return jsonify({"ok": False, "error": "Action not allowed."}), 400
    if action != "pc_specs":
        _, err = require_auth("advanced_tools")
        if err:
            return err
    # confirm gate for opening apps/settings/paths comes from UI; backend executes allowlisted only
    result = execute_intent(intent)
    return jsonify(result)


@app.post("/api/actions/parse")
def api_action_parse():
    data = request.get_json(force=True) or {}
    text = data.get("text", "")
    intent = parse_local_intent(text)
    if intent:
        intent["requires_auth"] = intent.get("action") != "pc_specs" and not get_authenticated_user()
    return jsonify({"ok": True, "intent": intent})


# --- Local action message persistence (for safe PC actions handled client+backend) ---
@app.post("/api/conversations/<int:cid>/messages/local")
def api_persist_local_action(cid):
    data = request.get_json(force=True) or {}
    user_text = (data.get("user") or "").strip()
    assistant_text = (data.get("assistant") or "").strip()
    if not user_text and not assistant_text:
        return jsonify({"ok": False, "error": "Empty"}), 400
    # ensure conversation exists
    convs = [c for c in list_conversations() if c["id"] == int(cid)]
    if not convs:
        return jsonify({"ok": False, "error": "Conversation not found"}), 404
    if user_text:
        add_message(cid, "user", user_text, meta=json.dumps({"local_action": True}))
    if assistant_text:
        add_message(cid, "assistant", assistant_text, meta=json.dumps({"local_action": True}))
    return jsonify({"ok": True})


# --- Chat streaming ---
def build_messages_for_provider(history, user_text, attachments=None):
    # attachments: list of {kind:'image', mime, data_base64} or {kind:'doc', name, text}
    msgs = [{"role": "system", "content": SYSTEM_PROMPT}]
    # include recent history (trim)
    for m in history[-20:]:
        role = m.get("role")
        if role not in ("user", "assistant"):
            continue
        msgs.append({"role": role, "content": m.get("content", "")})

    # build current user message
    doc_texts = []
    images = []
    for a in (attachments or []):
        if a.get("kind") == "image" and a.get("data_base64"):
            images.append({"type": "image", "mime": a.get("mime", "image/png"), "data": a.get("data_base64")})
        elif a.get("kind") == "doc":
            doc_texts.append(f"File: {a.get('name','document')}\nContent:\n{a.get('text','')}")
    composed_text = user_text or ""
    if doc_texts:
        composed_text += "\n\n---\nAttached document content (for analysis):\n" + "\n\n".join(doc_texts)
    if images:
        # multimodal content as list
        content = [{"type": "text", "text": composed_text or "Please analyze this image."}] + images
        msgs.append({"role": "user", "content": content})
    else:
        msgs.append({"role": "user", "content": composed_text})
    return msgs


@app.post("/api/chat")
def api_chat():
    data = request.get_json(force=True) or {}
    conversation_id = data.get("conversation_id")
    text = (data.get("message") or "").strip()
    attachments = data.get("attachments") or []
    requested_provider = data.get("provider")  # optional override
    model_id = str(data.get("model") or get_setting("active_model", "chatgpt")).strip().lower()
    if not text and not attachments:
        return jsonify({"ok": False, "error": "Message is empty."}), 400

    # quota check (messages + uploads for guests)
    usage = get_usage_summary()
    if attachments and usage["remaining"]["uploads_today"] <= 0:
        if not usage["authenticated"]:
            return auth_wall(
                "vision",
                "You've used your 3 free guest uploads today. Sign in with Fusync ID for 5 uploads/day, "
                "or activate a Pro Pass for 50/day.",
            )
        return jsonify({"ok": False, "error": "Upload limit reached for your current tier.", "usage": usage}), 429
    if intent := parse_local_intent(text):
        if intent.get("action") in {"open_app", "open_setting", "search_files", "open_path"} and not get_authenticated_user():
            return auth_wall("advanced_tools")

    if usage["remaining"]["messages_24h"] <= 0:
        return jsonify({"ok": False, "error": "Message limit reached for your current tier. Upgrade to Fusync AI Pro Pass for higher limits.", "usage": usage, "limit_reached": True}), 429

    # ensure conversation
    if not conversation_id:
        conversation_id = create_conversation("New chat")
    else:
        # verify exists
        convs = [c for c in list_conversations() if c["id"] == int(conversation_id)]
        if not convs:
            conversation_id = create_conversation("New chat")

    # store user message (store a readable version; omit raw base64)
    display_text = text
    if attachments:
        names = [a.get("name", "attachment") for a in attachments]
        if names:
            display_text = (text + ("\n\n" if text else "") + "[Attachments: " + ", ".join(names) + "]").strip()
    add_message(conversation_id, "user", display_text, meta=json.dumps({"attachments": [{"name": a.get("name"), "kind": a.get("kind")} for a in attachments]}))
    log_usage("message")

    history = get_messages(conversation_id)
    # remove the message we just added from history for provider build? we appended it; build_messages will append again - avoid duplication
    history_for_model = history[:-1]
    cfg = get_config()
    if not configured_provider_names(cfg):
        return jsonify({
            "ok": False,
            "error": "Fusync AI is temporarily unavailable while the AI service is being configured.",
            "availability": provider_availability(cfg),
        }), 503
    is_pro = usage.get("tier") == "pro"
    cat_provider, cat_model = resolve_model(model_id, cfg, is_pro=is_pro)
    provider = requested_provider or cat_provider or cfg.get("primary_provider") or "openai"
    if cat_provider and cat_model and not requested_provider:
        # Override the selected provider's model for this turn
        cfg[f"{cat_provider}_model"] = cat_model
        if provider_configured(cat_provider, cfg):
            cfg["primary_provider"] = cat_provider
        else:
            # selected model has no key; let stream_with_fallback use any configured provider
            configured = configured_provider_names(cfg)
            if configured:
                provider = configured[0]
                cfg["primary_provider"] = provider

    def generate():
        yield sse({"type": "start", "conversation_id": conversation_id})
        full = []
        errored = None
        used_provider = None
        try:
            messages = build_messages_for_provider(history_for_model, text, attachments)
            for event in stream_with_fallback(messages, cfg, preferred=provider):
                if event.get("type") == "delta":
                    full.append(event.get("content", ""))
                if event.get("type") == "meta":
                    used_provider = event.get("provider")
                if event.get("type") == "error":
                    errored = event.get("error")
                yield sse(event)
        except GeneratorExit:
            return
        except Exception as e:
            errored = str(e)
            yield sse({"type": "error", "error": errored})
        finally:
            # save assistant message if we got any content
            final_text = "".join(full).strip()
            if final_text:
                add_message(conversation_id, "assistant", final_text, meta=json.dumps({"provider": used_provider}))
            elif errored:
                # store the error as assistant message so user sees it in history
                add_message(conversation_id, "assistant", f"⚠️ {errored}", meta=json.dumps({"error": True}))
            yield sse({"type": "final", "conversation_id": conversation_id, "usage": get_usage_summary()})

    headers = {
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
        "Connection": "keep-alive",
    }
    return Response(generate(), headers=headers)


# --- Startup toggle (Windows) ---
def set_startup_enabled(enabled: bool):
    if os.name != 'nt':
        return
    import winreg
    run_key = r"Software\Microsoft\Windows\CurrentVersion\Run"
    app_name = "FusyncAI"
    # command to run - use the pythonw + desktop_main.py in this workspace
    if getattr(sys, "frozen", False):
        # Packaged EXE: autostart the EXE directly
        exe = Path(sys.executable).resolve()
        cmd = f'"{exe}"'
    else:
        # Source run: autostart via pythonw without console window
        pythonw = sys.executable.replace("python.exe", "pythonw.exe")
        main_py = str((RESOURCE_DIR / "desktop_main.py").resolve())
        cmd = f'"{pythonw}" "{main_py}"'
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, run_key, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, app_name, 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(key, app_name)
            except FileNotFoundError:
                pass


def create_app():
    return app


if __name__ == "__main__":
    host = os.getenv("FUSYNC_HOST", "127.0.0.1")
    port = int(os.getenv("FUSYNC_PORT", "5137"))
    debug = os.getenv("FUSYNC_DEBUG", "false").lower() == "true"
    print(f"Fusync AI server starting on http://{host}:{port}")
    app.run(host=host, port=port, debug=debug, threaded=True)

