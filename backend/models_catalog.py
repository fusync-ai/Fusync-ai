"""Available chat models for Fusync AI.

A single provider manager (backend.providers) resolves each logical model family
(ChatGPT, Gemini, Claude, Grok, Nova) to its configured provider and falls back
automatically across all configured env keys, including AWS Bedrock for Nova.
"""

from __future__ import annotations

try:
    from .providers import (
        merge_env_keys, provider_configured, MODEL_FAMILY_PROVIDERS,
    )
except ImportError:  # pragma: no cover - direct script / PyInstaller import
    from providers import (
        merge_env_keys, provider_configured, MODEL_FAMILY_PROVIDERS,
    )

# (provider, free_model, pro_model) routes in priority order per model family.
MODEL_ROUTES = {
    "chatgpt": [
        ("openai", "gpt-4o-mini", "gpt-4o"),
    ],
    "gemini": [
        ("gemini", "gemini-1.5-flash", "gemini-1.5-pro"),
    ],
    "claude": [
        ("anthropic", "claude-3-5-haiku-latest", "claude-3-5-sonnet-latest"),
        ("openrouter", "anthropic/claude-3.5-haiku", "anthropic/claude-3.5-sonnet"),
        ("freellm", "anthropic/claude-3.5-haiku", "anthropic/claude-3.5-sonnet"),
    ],
    "grok": [
        ("xai", "grok-3-mini", "grok-3"),
        ("openrouter", "x-ai/grok-2-mini", "x-ai/grok-2-1212"),
        ("freellm", "x-ai/grok-2-mini", "x-ai/grok-2-1212"),
    ],
    "nova": [
        ("bedrock", "amazon.nova-lite-v1:0", "amazon.nova-pro-v1:0"),
        ("openrouter", "amazon/nova-lite-v1", "amazon/nova-pro-v1"),
        ("freellm", "amazon/nova-lite-v1", "amazon/nova-pro-v1"),
    ],
}

MODELS = {
    "chatgpt": {
        "id": "chatgpt", "label": "ChatGPT", "provider": "openai",
        "free_model": "gpt-4o-mini", "pro_model": "gpt-4o",
        "vendor": "OpenAI", "badge": "Fast",
        "description": "OpenAI GPT-4o family — balanced reasoning & speed",
    },
    "gemini": {
        "id": "gemini", "label": "Gemini", "provider": "gemini",
        "free_model": "gemini-1.5-flash", "pro_model": "gemini-1.5-pro",
        "vendor": "Google", "badge": "Multimodal",
        "description": "Google Gemini — fast, long-context intelligence",
    },
    "claude": {
        "id": "claude", "label": "Claude", "provider": "anthropic",
        "free_model": "claude-3-5-haiku-latest", "pro_model": "claude-3-5-sonnet-latest",
        "vendor": "Anthropic", "badge": "Writing",
        "description": "Anthropic Claude — nuanced writing & analysis",
    },
    "grok": {
        "id": "grok", "label": "Grok", "provider": "xai",
        "free_model": "grok-3-mini", "pro_model": "grok-3",
        "vendor": "xAI", "badge": "Realtime",
        "description": "xAI Grok — direct, witty, up-to-date answers",
    },
    "nova": {
        "id": "nova", "label": "Nova", "provider": "bedrock",
        "free_model": "amazon.nova-lite-v1:0", "pro_model": "amazon.nova-pro-v1:0",
        "vendor": "Amazon Bedrock", "badge": "Efficient",
        "description": "Amazon Nova — fast, cost-effective everyday assistant",
    },
}


def list_models(cfg=None, is_pro=False):
    """Return model catalog with boolean `configured` flag (no secrets)."""
    cfg = merge_env_keys(cfg)
    out = []
    for key, m in MODELS.items():
        routes = MODEL_ROUTES.get(key, [])
        chosen = next(
            ((p, fm, pm) for p, fm, pm in routes if provider_configured(p, cfg)),
            routes[0] if routes else (m["provider"], m["free_model"], m["pro_model"]),
        )
        out.append({
            "id": key,
            "label": m["label"],
            "vendor": m["vendor"],
            "provider": chosen[0],
            "badge": m["badge"],
            "description": m["description"],
            "model": (chosen[2] if is_pro else chosen[1]),
            "configured": provider_configured(chosen[0], cfg),
        })
    return out


def resolve_model(model_id, cfg=None, is_pro=False):
    """Return (provider_name, model_name) for the best configured route, or (None, None)."""
    key = (model_id or "").lower()
    routes = MODEL_ROUTES.get(key)
    if not routes:
        return None, None
    cfg = merge_env_keys(cfg)
    for provider, free_model, pro_model in routes:
        if provider_configured(provider, cfg):
            return provider, (pro_model if is_pro else free_model)
    # No dedicated route configured: still route to the preferred provider so
    # the provider manager's automatic fallback can use any other configured key.
    provider, free_model, pro_model = routes[0]
    return provider, (pro_model if is_pro else free_model)
