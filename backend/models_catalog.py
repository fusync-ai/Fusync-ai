"""Available chat models for Fusync AI.

Guest users can send normal text messages across any model whose provider key
is configured on this PC. Pro Pass unlocks priority/advanced variants where
configured. Media/tools require Fusync ID authentication (enforced server-side).
"""

from __future__ import annotations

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
        "vendor": "Anthropic via OpenRouter",
        "badge": "Writing",
        "description": "Anthropic Claude — nuanced writing & analysis",
    },
    "grok": {
        "id": "grok",
        "label": "Grok",
        "provider": "openrouter",
        "free_model": "x-ai/grok-2-mini",
        "pro_model": "x-ai/grok-2-1212",
        "vendor": "xAI via OpenRouter",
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


def list_models(cfg=None, is_pro=False):
    """Return model catalog with `configured` flag based on local API keys."""
    out = []
    for key, m in MODELS.items():
        provider = m["provider"]
        configured = bool((cfg or {}).get(f"{provider}_api_key"))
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
    return m["provider"], (m["pro_model"] if is_pro else m["free_model"])
