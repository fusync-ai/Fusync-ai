"""Provider adapters with streaming support and automatic env-based fallback.

Each stream_* yields text chunks (str). On fatal errors it raises ProviderError.
API keys are never logged or returned to the browser; only provider names and
redacted error messages leave the server.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import struct
from datetime import datetime, timezone
from urllib.parse import urlparse

import requests

DEFAULT_TIMEOUT = 60

# Every server-side key read from environment variables. Never expose values.
ENV_KEY_MAP = {
    "openai_api_key": "OPENAI_API_KEY",
    "gemini_api_key": "GEMINI_API_KEY",
    "openrouter_api_key": "OPENROUTER_API_KEY",
    "anthropic_api_key": "ANTHROPIC_API_KEY",
    "xai_api_key": "XAI_API_KEY",
    "groq_api_key": "GROQ_API_KEY",
    "freellmapi_key": "FREELLMAPI_KEY",
    "aws_access_key_id": "AWS_ACCESS_KEY_ID",
    "aws_secret_access_key": "AWS_SECRET_ACCESS_KEY",
    "aws_session_token": "AWS_SESSION_TOKEN",
    "aws_region": "AWS_REGION",
    "bedrock_model_id": "BEDROCK_MODEL_ID",
}

ENV_MODEL_DEFAULTS = {
    "openai_model": ("OPENAI_MODEL", "gpt-4o-mini"),
    "gemini_model": ("GEMINI_MODEL", "gemini-1.5-flash"),
    "openrouter_model": ("OPENROUTER_MODEL", "openai/gpt-4o-mini"),
    "anthropic_model": ("ANTHROPIC_MODEL", "claude-3-5-haiku-latest"),
    "xai_model": ("XAI_MODEL", "grok-3-mini"),
    "groq_model": ("GROQ_MODEL", "llama-3.1-8b-instant"),
    "freellm_model": ("FREELLMAPI_MODEL", "auto"),
    "bedrock_model": ("BEDROCK_MODEL_ID", "amazon.nova-lite-v1:0"),
}

# Single ordered fallback chain used by the provider manager.
PROVIDER_ORDER_DEFAULT = [
    "openai", "gemini", "anthropic", "xai", "groq", "openrouter", "freellm", "bedrock",
]

# Logical model families exposed in the UI, with their preferred native providers.
MODEL_FAMILY_PROVIDERS = {
    "chatgpt": ("openai",),
    "gemini": ("gemini",),
    "claude": ("anthropic", "openrouter", "freellm"),
    "grok": ("xai", "openrouter", "freellm"),
    "nova": ("bedrock", "openrouter", "freellm"),
}


def merge_env_keys(cfg: dict | None) -> dict:
    """Return a config copy filled from environment variables (env only fills blanks)."""
    out = dict(cfg or {})
    for cfg_key, env_key in ENV_KEY_MAP.items():
        if not str(out.get(cfg_key) or "").strip():
            env_val = os.getenv(env_key, "").strip()
            if env_val:
                out[cfg_key] = env_val
    for cfg_key, (env_key, default) in ENV_MODEL_DEFAULTS.items():
        if not str(out.get(cfg_key) or "").strip():
            out[cfg_key] = os.getenv(env_key, "").strip() or default
    if not str(out.get("aws_region") or "").strip():
        out["aws_region"] = os.getenv("AWS_DEFAULT_REGION", "").strip() or "us-east-1"
    return out


def redact_secrets(text: str, cfg: dict | None = None) -> str:
    """Strip any API key material before surfacing an error to the client."""
    out = str(text or "")
    values = [str((cfg or {}).get(k) or "") for k in ENV_KEY_MAP]
    values += [os.getenv(env_key, "") for env_key in ENV_KEY_MAP.values()]
    for val in values:
        if val and len(val) >= 6:
            out = out.replace(val, "[redacted]")
    out = re.sub(r"Bearer\s+[A-Za-z0-9._\-]+", "Bearer [redacted]", out, flags=re.I)
    out = re.sub(r"\b(sk-[A-Za-z0-9._\-]{8,}|AIza[A-Za-z0-9._\-]{8,}|gsk_[A-Za-z0-9]{8,}|freellmapi-[A-Za-z0-9._\-]{8,})\b", "[redacted]", out)
    return out


def configured_provider_names(cfg: dict | None) -> list[str]:
    merged = merge_env_keys(cfg)
    return [p for p in PROVIDER_ORDER_DEFAULT if provider_configured(p, merged)]


class ProviderError(Exception):
    def __init__(self, message, status_code=None, provider=None):
        super().__init__(message)
        self.status_code = status_code
        self.provider = provider


def _raise_for_status(resp, provider):
    if resp.status_code >= 400:
        msg = redact_secrets(resp.text[:500])
        raise ProviderError(f"{provider} error {resp.status_code}: {msg}", resp.status_code, provider)


def stream_openai(messages, model, api_key, base_url="https://api.openai.com/v1/chat/completions", extra_headers=None, provider="openai"):
    if not api_key:
        raise ProviderError(f"{provider} API key is missing.", provider=provider)
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    if extra_headers:
        headers.update(extra_headers)
    payload = {"model": model, "messages": messages, "stream": True, "temperature": 0.6}
    with requests.post(base_url, headers=headers, json=payload, stream=True, timeout=DEFAULT_TIMEOUT) as r:
        _raise_for_status(r, provider)
        # Some OpenAI-compatible gateways reply with plain JSON instead of SSE.
        if "application/json" in (r.headers.get("Content-Type") or "").lower():
            try:
                obj = r.json()
                chunk = obj.get("choices", [{}])[0].get("message", {}).get("content")
                if chunk:
                    yield chunk
            except Exception as e:
                raise ProviderError(f"{provider} returned invalid JSON: {redact_secrets(e)}", provider=provider)
            return
        for line in r.iter_lines(decode_unicode=True):
            if not line or not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                obj = json.loads(data)
                delta = obj.get("choices", [{}])[0].get("delta", {})
                chunk = delta.get("content")
                if chunk:
                    yield chunk
            except Exception:
                continue


def stream_openrouter(messages, model, api_key):
    if not api_key:
        raise ProviderError("OpenRouter API key is missing.", provider="openrouter")
    headers = {
        "HTTP-Referer": "https://fusync.local",
        "X-Title": "Fusync AI",
    }
    yield from stream_openai(
        messages, model, api_key,
        base_url="https://openrouter.ai/api/v1/chat/completions",
        extra_headers=headers,
        provider="openrouter",
    )


def stream_groq(messages, model, api_key):
    if not api_key:
        raise ProviderError("Groq API key is missing.", provider="groq")
    yield from stream_openai(
        messages, model, api_key,
        base_url="https://api.groq.com/openai/v1/chat/completions",
        provider="groq",
    )


def stream_xai(messages, model, api_key):
    if not api_key:
        raise ProviderError("xAI API key is missing.", provider="xai")
    yield from stream_openai(
        messages, model, api_key,
        base_url="https://api.x.ai/v1/chat/completions",
        provider="xai",
    )


def stream_freellm(messages, model, api_key):
    """FreeLLMAPI unified OpenAI-compatible router (URL configurable via FREELLMAPI_URL)."""
    if not api_key:
        raise ProviderError("FreeLLMAPI key is missing.", provider="freellm")
    base = os.getenv("FREELLMAPI_URL", os.getenv("FREELLMAPI_BASE_URL", "http://localhost:3001/v1")).rstrip("/")
    yield from stream_openai(
        messages, model or "auto", api_key,
        base_url=f"{base}/chat/completions",
        provider="freellm",
    )


def stream_anthropic(messages, model, api_key):
    """Anthropic Messages API with SSE streaming."""
    if not api_key:
        raise ProviderError("Anthropic API key is missing.", provider="anthropic")
    system_text = ""
    chat = []
    for m in messages:
        role = m.get("role")
        content = m.get("content", "")
        if isinstance(content, list):
            content = "\n".join(
                p.get("text", "") if isinstance(p, dict) else str(p) for p in content
            )
        if role == "system":
            system_text += str(content) + "\n"
        elif role in ("user", "assistant"):
            chat.append({"role": role, "content": str(content)})
    payload = {
        "model": model or "claude-3-5-haiku-latest",
        "max_tokens": 2048,
        "stream": True,
        "messages": chat or [{"role": "user", "content": "Hello"}],
    }
    if system_text.strip():
        payload["system"] = system_text.strip()
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "Content-Type": "application/json",
    }
    with requests.post("https://api.anthropic.com/v1/messages", headers=headers, json=payload,
                       stream=True, timeout=DEFAULT_TIMEOUT) as r:
        _raise_for_status(r, "anthropic")
        for line in r.iter_lines(decode_unicode=True):
            if not line or not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if not data or data == "[DONE]":
                continue
            try:
                obj = json.loads(data)
                if obj.get("type") == "content_block_delta":
                    chunk = obj.get("delta", {}).get("text")
                    if chunk:
                        yield chunk
            except Exception:
                continue


def _gemini_parts_from_content(content):
    # content can be string or list of parts (our internal format)
    parts = []
    if isinstance(content, str):
        return [{"text": content}]
    if isinstance(content, list):
        for p in content:
            if isinstance(p, str):
                parts.append({"text": p})
            elif isinstance(p, dict) and p.get("type") == "text":
                parts.append({"text": p.get("text", "")})
            elif isinstance(p, dict) and p.get("type") == "image":
                # p: {type:'image', mime, data(base64)}
                parts.append({"inline_data": {"mime_type": p.get("mime", "image/png"), "data": p.get("data", "")}})
        return parts or [{"text": ""}]
    return [{"text": str(content)}]


def stream_gemini(messages, model, api_key):
    if not api_key:
        raise ProviderError("Gemini API key is missing.", provider="gemini")
    # Convert OpenAI-style messages to Gemini contents
    system_text = ""
    contents = []
    for m in messages:
        role = m.get("role")
        content = m.get("content", "")
        if role == "system":
            system_text += (content if isinstance(content, str) else str(content)) + "\n"
            continue
        g_role = "user" if role == "user" else "model"
        contents.append({"role": g_role, "parts": _gemini_parts_from_content(content)})
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:streamGenerateContent?alt=sse&key={api_key}"
    payload = {"contents": contents}
    if system_text.strip():
        payload["systemInstruction"] = {"parts": [{"text": system_text.strip()}]}
    payload["generationConfig"] = {"temperature": 0.6, "maxOutputTokens": 2048}
    with requests.post(url, json=payload, stream=True, timeout=DEFAULT_TIMEOUT) as r:
        _raise_for_status(r, "gemini")
        for line in r.iter_lines(decode_unicode=True):
            if not line or not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if not data:
                continue
            try:
                obj = json.loads(data)
                candidates = obj.get("candidates", [])
                if not candidates:
                    continue
                parts = candidates[0].get("content", {}).get("parts", [])
                for part in parts:
                    text = part.get("text")
                    if text:
                        yield text
            except Exception:
                continue


def _text_from_content(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for p in content:
            if isinstance(p, str):
                parts.append(p)
            elif isinstance(p, dict) and p.get("type") == "text":
                parts.append(str(p.get("text", "")))
        return "\n".join(parts)
    return str(content or "")


def _bedrock_sigv4_headers(url, payload_bytes, cfg):
    """Sign an AWS Bedrock Runtime request using SigV4 (stdlib only)."""
    parsed = urlparse(url)
    host = parsed.netloc
    region = str(cfg.get("aws_region") or "us-east-1").strip()
    service = "bedrock"
    access = str(cfg.get("aws_access_key_id") or "").strip()
    secret = str(cfg.get("aws_secret_access_key") or "").strip()
    amz_date = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    date_stamp = amz_date[:8]
    payload_hash = hashlib.sha256(payload_bytes).hexdigest()
    headers = {
        "content-type": "application/json",
        "host": host,
        "x-amz-content-sha256": payload_hash,
        "x-amz-date": amz_date,
    }
    token = str(cfg.get("aws_session_token") or "").strip()
    if token:
        headers["x-amz-security-token"] = token
    signed_headers = ";".join(sorted(headers))
    canonical_headers = "".join(f"{k}:{headers[k].strip()}\n" for k in sorted(headers))
    canonical_request = "\n".join([
        "POST", parsed.path, parsed.query or "", canonical_headers, signed_headers, payload_hash,
    ])
    scope = f"{date_stamp}/{region}/{service}/aws4_request"
    string_to_sign = "\n".join([
        "AWS4-HMAC-SHA256", amz_date, scope,
        hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
    ])

    def _sign(key, msg):
        return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

    k_date = _sign(("AWS4" + secret).encode("utf-8"), date_stamp)
    k_region = _sign(k_date, region)
    k_service = _sign(k_region, service)
    k_signing = _sign(k_service, "aws4_request")
    signature = hmac.new(k_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    headers["Authorization"] = (
        f"AWS4-HMAC-SHA256 Credential={access}/{scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    return headers


def _bedrock_event_text(buffer):
    """Extract text deltas from AWS binary event-stream frames in `buffer`."""
    while len(buffer) >= 12:
        total = struct.unpack(">I", buffer[0:4])[0]
        if total < 16 or len(buffer) < total:
            return
        frame = bytes(buffer[:total])
        del buffer[:total]
        headers_len = struct.unpack(">I", frame[4:8])[0]
        payload = frame[12 + headers_len:total - 4]
        if not payload:
            continue
        try:
            obj = json.loads(payload.decode("utf-8"))
        except Exception:
            continue
        text = (obj.get("contentBlockDelta") or {}).get("delta", {}).get("text")
        if text:
            yield text


def stream_bedrock(messages, model, cfg):
    """Amazon Nova via AWS Bedrock Runtime converse-stream (SigV4)."""
    if not provider_configured("bedrock", cfg):
        raise ProviderError("AWS Bedrock credentials are missing.", provider="bedrock")
    region = str(cfg.get("aws_region") or "us-east-1").strip()
    model = model or cfg.get("bedrock_model") or "amazon.nova-lite-v1:0"
    system_text = ""
    chat = []
    for m in messages:
        role = m.get("role")
        content = _text_from_content(m.get("content"))
        if role == "system":
            system_text += content + "\n"
        elif role in ("user", "assistant"):
            chat.append({"role": role, "content": [{"text": content}]})
    if not chat:
        chat = [{"role": "user", "content": [{"text": "Hello"}]}]
    payload = {
        "messages": chat,
        "inferenceConfig": {"maxTokens": 2048, "temperature": 0.6},
    }
    if system_text.strip():
        payload["system"] = [{"text": system_text.strip()}]
    body = json.dumps(payload).encode("utf-8")
    url = f"https://bedrock-runtime.{region}.amazonaws.com/model/{model}/converse-stream"
    headers = _bedrock_sigv4_headers(url, body, cfg)
    with requests.post(url, headers=headers, data=body, stream=True, timeout=DEFAULT_TIMEOUT) as r:
        _raise_for_status(r, "bedrock")
        buffer = bytearray()
        for chunk in r.iter_content(chunk_size=4096):
            if not chunk:
                continue
            buffer.extend(chunk)
            yield from _bedrock_event_text(buffer)


PROVIDER_STREAMERS = {
    "openai": lambda messages, cfg: stream_openai(messages, cfg.get("openai_model") or "gpt-4o-mini", cfg.get("openai_api_key")),
    "openrouter": lambda messages, cfg: stream_openrouter(messages, cfg.get("openrouter_model") or "openai/gpt-4o-mini", cfg.get("openrouter_api_key")),
    "groq": lambda messages, cfg: stream_groq(messages, cfg.get("groq_model") or "llama-3.1-8b-instant", cfg.get("groq_api_key")),
    "gemini": lambda messages, cfg: stream_gemini(messages, cfg.get("gemini_model") or "gemini-1.5-flash", cfg.get("gemini_api_key")),
    "anthropic": lambda messages, cfg: stream_anthropic(messages, cfg.get("anthropic_model") or "claude-3-5-haiku-latest", cfg.get("anthropic_api_key")),
    "xai": lambda messages, cfg: stream_xai(messages, cfg.get("xai_model") or "grok-3-mini", cfg.get("xai_api_key")),
    "freellm": lambda messages, cfg: stream_freellm(messages, cfg.get("freellm_model") or "auto", cfg.get("freellmapi_key")),
    "bedrock": lambda messages, cfg: stream_bedrock(
        messages,
        (cfg.get("nova_model") if cfg.get("bedrock_model") == "amazon.nova-lite-v1:0" else None)
        or cfg.get("bedrock_model") or "amazon.nova-lite-v1:0",
        cfg,
    ),
}

PROVIDER_KEY_REQUIREMENTS = {
    "openai": ("openai_api_key",),
    "gemini": ("gemini_api_key",),
    "openrouter": ("openrouter_api_key",),
    "groq": ("groq_api_key",),
    "anthropic": ("anthropic_api_key",),
    "xai": ("xai_api_key",),
    "freellm": ("freellmapi_key",),
    "bedrock": ("aws_access_key_id", "aws_secret_access_key"),
}


def provider_configured(name, cfg):
    return all(str(cfg.get(k) or "").strip() for k in PROVIDER_KEY_REQUIREMENTS.get(name, ()))


def provider_availability(cfg=None):
    """Boolean-only availability for /api/v1/health (never expose keys or key names)."""
    cfg = merge_env_keys(cfg)
    available = {
        family: any(provider_configured(p, cfg) for p in providers)
        for family, providers in MODEL_FAMILY_PROVIDERS.items()
    }
    available["fallback_ready"] = any(provider_configured(p, cfg) for p in PROVIDER_ORDER_DEFAULT)
    return available


def stream_with_fallback(messages, cfg, preferred=None):
    """Yield dict events: {type:'meta'|'delta'|'notice'|'error'|'done', ...}.

    Reads all provider keys from cfg and environment variables, tries the
    preferred provider first, then falls back automatically to any configured
    provider. Errors are redacted and clearly describe what is missing.
    """
    cfg = merge_env_keys(cfg)
    preferred = preferred or cfg.get("primary_provider") or "openai"
    order = [preferred] + [p for p in PROVIDER_ORDER_DEFAULT if p != preferred]
    configured = [p for p in order if provider_configured(p, cfg)]
    if not configured:
        yield {
            "type": "error",
            "error": "Fusync AI is temporarily unavailable while the AI service is being configured. Please try again shortly.",
        }
        return

    last_err = None
    for name in configured:
        try:
            yield {"type": "meta", "provider": name, "model": cfg.get(f"{name}_model", "")}
            any_chunk = False
            for chunk in PROVIDER_STREAMERS[name](messages, cfg):
                any_chunk = True
                yield {"type": "delta", "content": chunk}
            if any_chunk:
                yield {"type": "done", "provider": name}
                return
            last_err = ProviderError(f"{name} returned an empty response.", provider=name)
        except ProviderError as e:
            last_err = ProviderError(redact_secrets(str(e), cfg), e.status_code, name)
            # On rate limit/auth/transient errors, fall back to the next provider
            yield {"type": "notice", "message": f"{name} unavailable ({e.status_code or 'error'}). Trying fallback..."}
            continue
        except requests.RequestException as e:
            last_err = ProviderError(f"{name} network error: {redact_secrets(e, cfg)}", provider=name)
            yield {"type": "notice", "message": f"{name} network error. Trying fallback..."}
            continue
        except Exception as e:
            last_err = ProviderError(f"{name} error: {redact_secrets(e, cfg)}", provider=name)
            yield {"type": "notice", "message": f"{name} error. Trying fallback..."}
            continue
    # all configured providers failed
    msg = str(last_err) if last_err else "All configured providers failed."
    if last_err and getattr(last_err, "status_code", None) == 429:
        msg = f"Rate limit reached on {getattr(last_err, 'provider', 'provider')} (429). {msg}"
    yield {"type": "error", "error": msg}
