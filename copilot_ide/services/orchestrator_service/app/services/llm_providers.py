"""Cloud LLM key management, provider routing, and OpenAI-compatible SSE streaming."""

from __future__ import annotations

import hashlib
import json as json_module
import os
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit, urlunsplit

import httpx

API_KEYS_FILE = (
    Path("/app/data/api_keys.json")
    if os.path.exists("/app")
    else Path(os.path.expanduser("~/.archon_api_keys.json"))
)
DEFAULT_FREELLMAPI_URL = (
    "http://host.docker.internal:31415/v1"
    if (os.path.exists("/.dockerenv") or os.path.exists("/app"))
    else "http://127.0.0.1:31415/v1"
)
DEFAULT_OMNIKEY_URL = "https://omnikey-ai-unified-key-manager.onrender.com/v1beta"
ALLOWED_CLOUD_PROVIDERS = ["openai", "anthropic", "gemini", "groq", "openrouter", "freellmapi", "omnikey"]
_GROQ_LIVE_MODELS: set[str] = set()
_GEMINI_VERTEX_KEYS: set[str] = set()

CLOUD_MODELS = {
    "openai": ["gpt-4.1", "gpt-4.1-mini", "gpt-4.1-nano", "o3", "o4-mini"],
    "anthropic": ["claude-sonnet-4-20250514", "claude-3-7-sonnet-latest", "claude-3-5-haiku-latest"],
    "gemini": [
        "gemini-2.5-pro",
        "gemini-2.5-flash",
        "gemini-2.5-flash-lite",
    ],
    "groq": [
        "openai/gpt-oss-120b",
        "openai/gpt-oss-20b",
        "llama-3.3-70b-versatile",
    ],
    "openrouter": [
        "qwen/qwen3-coder:free",
        "deepseek/deepseek-chat-v3-0324:free",
        "anthropic/claude-sonnet-4",
    ],
}


def load_api_keys() -> dict:
    merged: dict = {}
    try:
        from conformance.platform_config import legacy_keys_snapshot

        merged.update(legacy_keys_snapshot())
    except Exception:
        pass
    if API_KEYS_FILE.exists():
        try:
            raw = json_module.loads(API_KEYS_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if k not in merged and v:
                        merged[k] = v
        except Exception:
            pass
    return merged


def save_api_keys(keys: dict) -> None:
    try:
        from conformance.platform_config import (
            ALL_CLOUD_PROVIDERS,
            SecretStore,
            load_platform_config,
            save_platform_config,
        )

        sec = SecretStore()
        for prov in ALL_CLOUD_PROVIDERS:
            val = str(keys.get(prov) or "").strip()
            if val:
                sec.set_key(prov, val)
            else:
                # Only clear if explicitly absent when clearing via API
                existing, source = sec.get_key(prov)
                if existing and source in ("keyring", "credentials", "legacy"):
                    sec.clear_key(prov)

        cfg = load_platform_config()
        cfg_changed = False
        for prov in ("omnikey", "freellmapi", "openrouter"):
            url_key = f"{prov}_base_url"
            mod_key = f"{prov}_model"
            if keys.get(url_key):
                cfg.provider_urls[prov] = str(keys[url_key]).strip()
                cfg_changed = True
            if keys.get(mod_key):
                cfg.provider_models[prov] = str(keys[mod_key]).strip()
                cfg_changed = True
            elif mod_key not in keys and prov in cfg.provider_models:
                cfg.provider_models.pop(prov, None)
                cfg_changed = True
        if cfg_changed:
            save_platform_config(cfg)
    except Exception:
        pass

    try:
        API_KEYS_FILE.parent.mkdir(parents=True, exist_ok=True)
        API_KEYS_FILE.write_text(json_module.dumps(keys, indent=2), encoding="utf-8")
    except Exception:
        pass


def _mask_key(val: str) -> str:
    if not val:
        return ""
    if len(val) > 10:
        return val[:6] + "..." + val[-4:]
    return "***"


def _get_groq_key(keys: Optional[dict] = None) -> tuple[str, bool]:
    data = keys if keys is not None else load_api_keys()
    ide_key = str(data.get("groq") or "").strip()
    arcgen_key = ""
    if not ide_key:
        for settings_path in (
            Path("/workspace/services/arcgen_service/output/llm_settings.json"),
            Path(__file__).resolve().parent.parent.parent.parent / "arcgen_service" / "output" / "llm_settings.json",
        ):
            if settings_path.is_file():
                try:
                    arcgen_key = str(
                        (json_module.loads(settings_path.read_text(encoding="utf-8")).get("keys") or {}).get("groq") or ""
                    ).strip()
                    if arcgen_key:
                        break
                except Exception:
                    pass
    env_key = (os.getenv("GROQ_API_KEY") or os.getenv("GROQ_API_KEY_2") or "").strip()
    resolved = ide_key or arcgen_key or env_key
    from_env = bool(not ide_key and resolved)
    return resolved, from_env


def _filter_groq_chat_models(data: list) -> list[str]:
    skip = (
        "whisper", "tts", "guard", "prompt-guard", "orpheus",
        "arabic-saudi", "embed", "audio", "vision", "clip", "playai",
    )
    preferred = ("openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b")
    raw = {
        str(m.get("id", "")).strip()
        for m in (data or [])
        if isinstance(m, dict)
        and str(m.get("id", "")).strip()
        and not any(s in str(m.get("id", "")).lower() for s in skip)
    }
    ordered = [m for m in preferred if m in raw]
    rest = sorted(m for m in raw if m not in ordered)
    return ordered + rest


def _normalize_freellmapi_url(raw: Optional[str] = None) -> str:
    cleaned = (raw or "").strip().rstrip("/")
    if not cleaned:
        return DEFAULT_FREELLMAPI_URL
    for suffix in ("/chat/completions", "/models"):
        if cleaned.endswith(suffix):
            cleaned = cleaned[: -len(suffix)].rstrip("/")
    parsed = urlsplit(cleaned if "://" in cleaned else f"http://{cleaned}")
    host = parsed.hostname or ""
    in_docker = os.path.exists("/.dockerenv") or os.path.exists("/app")
    if in_docker and host in ("localhost", "127.0.0.1"):
        port_part = f":{parsed.port}" if parsed.port else ""
        netloc = f"host.docker.internal{port_part}"
    else:
        netloc = parsed.netloc
    path = parsed.path.rstrip("/") or "/v1"
    return urlunsplit((parsed.scheme or "http", netloc, path, "", "")).rstrip("/")


def _get_freellmapi_config(keys: Optional[dict] = None) -> tuple[str, str, str, bool]:
    data = keys if keys is not None else load_api_keys()
    ide_key = str(data.get("freellmapi") or "").strip()
    env_key = (os.getenv("FREELLMAPI_API_KEY") or "").strip()
    from_env = bool(not ide_key and env_key)
    api_key = ide_key or env_key
    raw_url = str(data.get("freellmapi_base_url") or os.getenv("FREELLMAPI_BASE_URL") or "").strip()
    model = str(data.get("freellmapi_model") or os.getenv("FREELLMAPI_MODEL") or "auto").strip() or "auto"
    return api_key, _normalize_freellmapi_url(raw_url), model, from_env


def _normalize_omnikey_url(raw: Optional[str] = None) -> str:
    cleaned = (raw or "").strip().rstrip("/")
    if not cleaned:
        return DEFAULT_OMNIKEY_URL
    parsed = urlsplit(cleaned if "://" in cleaned else f"https://{cleaned}")
    path = parsed.path.rstrip("/") or "/v1beta"
    return urlunsplit((parsed.scheme or "https", parsed.netloc, path, "", "")).rstrip("/")


def _get_omnikey_config(keys: Optional[dict] = None) -> tuple[str, str, str, bool]:
    data = keys if keys is not None else load_api_keys()
    ide_key = str(data.get("omnikey") or "").strip()
    arcgen_key = ""
    if not ide_key:
        for settings_path in (
            Path("/workspace/services/arcgen_service/output/llm_settings.json"),
            Path(__file__).resolve().parent.parent.parent.parent / "arcgen_service" / "output" / "llm_settings.json",
        ):
            if settings_path.is_file():
                try:
                    arcgen_key = str(
                        (json_module.loads(settings_path.read_text(encoding="utf-8")).get("keys") or {}).get("omnikey") or ""
                    ).strip()
                    if arcgen_key:
                        break
                except Exception:
                    pass
    env_key = (os.getenv("OMNIKEY_API_KEY") or os.getenv("omnikey") or "").strip()
    api_key = ide_key or env_key or arcgen_key
    from_env = bool(not ide_key and env_key)
    raw_url = str(data.get("omnikey_base_url") or os.getenv("OMNIKEY_BASE_URL") or "").strip()
    model = str(data.get("omnikey_model") or os.getenv("OMNIKEY_MODEL") or "auto").strip() or "auto"
    return api_key, _normalize_omnikey_url(raw_url), model, from_env


async def _fetch_omnikey_models(api_key: str, base_url: str) -> list[str]:
    fallback = [
        "omnikey:auto",
        "omnikey:qwen/qwen3-coder:free",
        "omnikey:minimax/minimax-m2.5:free",
        "omnikey:gemini-2.5-flash",
    ]
    if not api_key:
        return []
    preferred = (
        "qwen/qwen3-coder:free",
        "minimax/minimax-m2.5:free",
        "qwen/qwen3-next-80b-a3b-instruct:free",
        "gemini-2.5-flash",
        "gemini-3.5-flash",
        "deepseek-ai/deepseek-v4-flash",
    )
    excluded = ("imagen", "flux", "embed", "whisper", "tts", "audio", "clip", "vision")
    try:
        async with httpx.AsyncClient(timeout=4.0) as ok_client:
            res = await ok_client.get(
                f"{base_url}/models?key={api_key}",
                headers={"x-goog-api-key": api_key},
            )
        if res.status_code != 200:
            return fallback
        raw_names: list[str] = []
        for entry in res.json().get("models", []):
            name = str(entry.get("name", "")).removeprefix("models/").strip()
            if name and not any(tok in name.lower() for tok in excluded) and name not in raw_names:
                raw_names.append(name)
        ordered = ["omnikey:auto"]
        raw_set = set(raw_names)
        for p in preferred:
            if p in raw_set and f"omnikey:{p}" not in ordered:
                ordered.append(f"omnikey:{p}")
        for name in raw_names:
            tag = f"omnikey:{name}"
            if ":free" in name.lower() and tag not in ordered:
                ordered.append(tag)
            if len(ordered) >= 10:
                break
        return ordered if len(ordered) > 1 else fallback
    except Exception:
        return fallback


def _gemini_key_id(api_key: str) -> str:
    return hashlib.sha256(api_key.strip().encode("utf-8")).hexdigest()


def _remember_gemini_route(key_id: str, kind: str) -> None:
    if kind == "vertex":
        _GEMINI_VERTEX_KEYS.add(key_id)
    else:
        _GEMINI_VERTEX_KEYS.discard(key_id)


def _gemini_endpoints(api_key: str, model: str, stream: bool = False) -> list[tuple[str, str]]:
    """Return ordered (kind, url) candidates for Gemini keys."""
    key = api_key.strip()
    action = "streamGenerateContent?alt=sse" if stream else "generateContent"
    aistudio = ("aistudio", f"https://generativelanguage.googleapis.com/v1beta/models/{model}:{action}")
    if not key.startswith("AQ."):
        return [aistudio]
    vertex = ("vertex", f"https://aiplatform.googleapis.com/v1/publishers/google/models/{model}:{action}")
    if _gemini_key_id(key) in _GEMINI_VERTEX_KEYS:
        return [vertex, aistudio]
    return [aistudio, vertex]


def _select_gemini_error(errors: list[tuple[str, int, str]]) -> str:
    if len(errors) > 1 and errors[0][1] in (400, 401) and errors[1][1] == 403:
        return errors[1][2]
    return errors[0][2]


def _extract_provider_error(body: str, status_code: int) -> str:
    """Extract a clean human-readable message from JSON error payloads."""
    try:
        parsed = json_module.loads(body)
        if isinstance(parsed, list) and parsed:
            parsed = parsed[0]
        if isinstance(parsed, dict):
            err = parsed.get("error")
            if isinstance(err, dict) and err.get("message"):
                return f"HTTP {status_code}: {err['message']}"
            if isinstance(err, str) and err:
                return f"HTTP {status_code}: {err}"
            if parsed.get("message"):
                return f"HTTP {status_code}: {parsed['message']}"
    except Exception:
        pass
    compact = " ".join(body.split())[:200]
    return f"HTTP {status_code}: {compact}"


async def _stream_openai_compatible(
    endpoint: str,
    api_key: str,
    model: str,
    messages: list,
    temperature: float,
    provider_label: str,
    timeout_s: float = 60.0,
):
    headers = {"Content-Type": "application/json"}
    if api_key and api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"
    async with httpx.AsyncClient() as client:
        async with client.stream(
            "POST",
            endpoint,
            headers=headers,
            json={"model": model, "messages": messages, "stream": True, "temperature": temperature},
            timeout=timeout_s,
        ) as response:
            if response.status_code != 200:
                err_body = (await response.aread()).decode("utf-8", errors="replace")
                yield f"data: {json_module.dumps({'error': f'{provider_label} API Error: {_extract_provider_error(err_body, response.status_code)}'})}\n\n"
                return
            async for line in response.aiter_lines():
                if line.startswith("data: ") and line.strip() != "data: [DONE]":
                    try:
                        chunk = json_module.loads(line[6:])
                        choices = chunk.get("choices") or []
                        token = (choices[0].get("delta", {}) if choices else {}).get("content", "")
                        if token:
                            yield f"data: {json_module.dumps({'token': token})}\n\n"
                    except (json_module.JSONDecodeError, IndexError):
                        continue
            yield f"data: {json_module.dumps({'done': True})}\n\n"
