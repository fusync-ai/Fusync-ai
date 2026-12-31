"""Available chat models for Fusync AI.

Guest users can send normal text messages across any model whose provider key
is configured on this PC or in environment variables. Pro Pass unlocks
priority/advanced variants where configured. Media/tools respect tier quotas.
"""

from __future__ import annotations

try:
    from .providers import merge_env_keys
except ImportError:  # pragma: no cover - direct script / PyInstaller import
    from providers import merge_env_keys

MODELS = {
    "chatgpt": {
        "id": "chatgpt",
        "label": "ChatGPT",
        "provider": "openai",
        "free_model": "gpt-4o-mini",
        "pro_model": "gpt-4o",
        "vendor": "OpenAI",
        "badge": "Fast",
        "description": "OpenAI GPT-4o family — balanced reasoning & speed",
    },
    "gemini": {
        "id": "gemini",
        "label": "Gemini",
        "provider": "gemini",
        "free_model": "gemini-1.5-flash",
        "pro_model": "gemini-1.5-pro",
        "vendor": "Google",
        "badge": "Multimodal",
        "description": "Google Gemini — fast, long-context intelligence",
    },
    "claude": {
        "id": "claude",
        "label": "Claude",
        "provider": "openrouter",
        "free_model": "anthropic/claude-3.5-haiku",
        "pro_model": "anthropic/claude-3.5-sonnet",
        "vendor": "Anthropic",
        "badge": "Writing",
        "description": "Anthropic Claude — nuanced writing & analysis",
    },
    "grok": {
        "id": "grok",
        "label": "Grok",
        "provider": "openrouter",
        "free_model": "x-ai/grok-2-mini",
        "pro_model": "x-ai/grok-2-1212",
        "vendor": "xAI",
        "badge": "Realtime",
        "description": "xAI Grok — direct, witty, up-to-date answers",
    },
    "nova": {
        "id": "nova",
        "label": "Nova",
        "provider": "openrouter",
        "free_model": "amazon/nova-lite-v1",
        "pro_model": "amazon/nova-pro-v1",
        "vendor": "Amazon via OpenRouter",
        "badge": "Efficient",
        "description": "Amazon Nova — cost-effective everyday assistant",
    },
}

# Optional direct/native routes when the dedicated vendor key (or unified FreeLLMAPI key) is set.
ALT_ROUTES = {
    "claude": [("anthropic", "claude-3-5-haiku-latest", "claude-3-5-sonnet-latest", "anthropic_api_key")],
    "grok": [("xai", "grok-3-mini", "grok-3", "xai_api_key")],
}
FALLBACK_KEY = "freellmapi_key"


def _configured(cfg, key_name):
    return bool((cfg or {}).get(key_name))


def list_models(cfg=None, is_pro=False):
    """Return model catalog with `configured` flag based on env + local API keys."""
    cfg = merge_env_keys(cfg)
    out = []
    for key, m in MODELS.items():
        provider = m["provider"]
        configured = _configured(cfg, f"{provider}_api_key") or _configured(cfg, FALLBACK_KEY)
        if not configured:
            configured = any(_configured(cfg, route[3]) for route in ALT_ROUTES.get(key, []))
        out.append({
            "id": key,
            "label": m["label"],
            "vendor": m["vendor"],
            "provider": provider,
            "badge": m["badge"],
            "description": m["description"],
            "model": (m["pro_model"] if is_pro else m["free_model"]),
            "configured": configured,
        })
    return out


def resolve_model(model_id, cfg=None, is_pro=False):
    """Return (provider_name, model_name) or (None, None) if unknown."""
    m = MODELS.get((model_id or "").lower())
    if not m:
        return None, None
    cfg = merge_env_keys(cfg)
    if _configured(cfg, f"{m['provider']}_api_key"):
        return m["provider"], (m["pro_model"] if is_pro else m["free_model"])
    for alt_provider, free_model, pro_model, key_name in ALT_ROUTES.get(model_id.lower(), []):
        if _configured(cfg, key_name):
            return alt_provider, (pro_model if is_pro else free_model)
    if _configured(cfg, FALLBACK_KEY):
        return "freellm", (m["pro_model"] if is_pro else m["free_model"])
    return m["provider"], (m["pro_model"] if is_pro else m["free_model"])
