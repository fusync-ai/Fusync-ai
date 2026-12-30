import json
import os
import time
import requests

# Provider adapters with streaming support.
# Each stream_* yields text chunks (str). On fatal errors it raises.

DEFAULT_TIMEOUT = 60


def _env(key, default=""):
    return os.getenv(key, default)


class ProviderError(Exception):
    def __init__(self, message, status_code=None, provider=None):
        super().__init__(message)
        self.status_code = status_code
        self.provider = provider


def _raise_for_status(resp, provider):
    if resp.status_code >= 400:
        msg = resp.text[:500]
        raise ProviderError(f"{provider} error {resp.status_code}: {msg}", resp.status_code, provider)


def stream_openai(messages, model, api_key, base_url="https://api.openai.com/v1/chat/completions", extra_headers=None):
    if not api_key:
        raise ProviderError("OpenAI API key is missing.", provider="openai")
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    if extra_headers:
        headers.update(extra_headers)
    payload = {"model": model, "messages": messages, "stream": True, "temperature": 0.6}
    with requests.post(base_url, headers=headers, json=payload, stream=True, timeout=DEFAULT_TIMEOUT) as r:
        _raise_for_status(r, "openai")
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
    )


def stream_groq(messages, model, api_key):
    if not api_key:
        raise ProviderError("Groq API key is missing.", provider="groq")
    yield from stream_openai(
        messages, model, api_key,
        base_url="https://api.groq.com/openai/v1/chat/completions",
    )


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


PROVIDER_STREAMERS = {
    "openai": lambda messages, cfg: stream_openai(messages, cfg.get("openai_model") or "gpt-4o-mini", cfg.get("openai_api_key")),
    "openrouter": lambda messages, cfg: stream_openrouter(messages, cfg.get("openrouter_model") or "openai/gpt-4o-mini", cfg.get("openrouter_api_key")),
    "groq": lambda messages, cfg: stream_groq(messages, cfg.get("groq_model") or "llama-3.1-8b-instant", cfg.get("groq_api_key")),
    "gemini": lambda messages, cfg: stream_gemini(messages, cfg.get("gemini_model") or "gemini-1.5-flash", cfg.get("gemini_api_key")),
}

PROVIDER_ORDER_DEFAULT = ["openai", "gemini", "groq", "openrouter"]


def provider_configured(name, cfg):
    key_map = {
        "openai": "openai_api_key",
        "gemini": "gemini_api_key",
        "openrouter": "openrouter_api_key",
        "groq": "groq_api_key",
    }
    return bool((cfg.get(key_map.get(name, "")) or "").strip())


def stream_with_fallback(messages, cfg, preferred=None):
    """Yield dict events: {type:'meta'|'delta'|'error'|'done', ...}
    Tries preferred provider first, then others that are configured.
    """
    preferred = preferred or cfg.get("primary_provider") or "openai"
    order = [preferred] + [p for p in PROVIDER_ORDER_DEFAULT if p != preferred]
    # keep only configured providers, but still try preferred to surface a clear error if none configured
    configured = [p for p in order if provider_configured(p, cfg)]
    if preferred not in configured:
        # include preferred at front so user sees the real configuration error
        configured = [preferred] + configured
    # if nothing configured at all, error clearly
    if not any(provider_configured(p, cfg) for p in configured):
        yield {"type": "error", "error": "No AI provider API key is configured. Open Settings and add an API key (OpenAI, Gemini, Groq, or OpenRouter)."}
        return

    last_err = None
    for name in configured:
        if not provider_configured(name, cfg):
            continue
        try:
            yield {"type": "meta", "provider": name, "model": cfg.get(f"{name}_model", "")}
            any_chunk = False
            for chunk in PROVIDER_STREAMERS[name](messages, cfg):
                any_chunk = True
                yield {"type": "delta", "content": chunk}
            if any_chunk:
                yield {"type": "done", "provider": name}
                return
            # empty response, try next
            last_err = ProviderError(f"{name} returned an empty response.", provider=name)
        except ProviderError as e:
            last_err = e
            # On rate limit/auth/transient errors, fall back to next provider
            yield {"type": "notice", "message": f"{name} unavailable ({e.status_code or 'error'}). Trying fallback..."}
            continue
        except requests.RequestException as e:
            last_err = ProviderError(f"{name} network error: {e}", provider=name)
            yield {"type": "notice", "message": f"{name} network error. Trying fallback..."}
            continue
        except Exception as e:
            last_err = ProviderError(f"{name} error: {e}", provider=name)
            yield {"type": "notice", "message": f"{name} error. Trying fallback..."}
            continue
    # all failed
    msg = str(last_err) if last_err else "All providers failed."
    # friendly rate-limit message
    if last_err and getattr(last_err, "status_code", None) == 429:
        msg = f"Rate limit reached on {getattr(last_err,'provider','provider')} (429). {msg}"
    yield {"type": "error", "error": msg}
