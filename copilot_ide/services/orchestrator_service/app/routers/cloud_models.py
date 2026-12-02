"""Cloud LLM API key management, provider testing, model discovery, and Ollama tunnel routes."""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Optional

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..config import get_ollama_url
from ..services.llm_providers import (
    ALLOWED_CLOUD_PROVIDERS,
    CLOUD_MODELS,
    _GROQ_LIVE_MODELS,
    _extract_provider_error,
    _fetch_omnikey_models,
    _filter_groq_chat_models,
    _gemini_endpoints,
    _gemini_key_id,
    _get_freellmapi_config,
    _get_groq_key,
    _get_omnikey_config,
    _mask_key,
    _normalize_freellmapi_url,
    _normalize_omnikey_url,
    _remember_gemini_route,
    _select_gemini_error,
    load_api_keys,
    save_api_keys,
)

logger = logging.getLogger(__name__)
router = APIRouter(tags=["cloud-models"])


class ApiKeyRequest(BaseModel):
    provider: str
    api_key: Optional[str] = None
    base_url: Optional[str] = None
    model: Optional[str] = None


class ApiKeyClearRequest(BaseModel):
    provider: str


class OllamaTunnelRequest(BaseModel):
    url: str


class ApiKeyTestRequest(BaseModel):
    provider: str
    api_key: Optional[str] = None
    model: Optional[str] = None
    base_url: Optional[str] = None


@router.get("/api/cloud/keys")
def get_cloud_keys():
    """Return which providers have API keys configured (masked)."""
    keys = load_api_keys()
    fl_key, fl_url, fl_model, fl_from_env = _get_freellmapi_config(keys)
    ok_key, ok_url, ok_model, ok_from_env = _get_omnikey_config(keys)
    groq_key, groq_from_env = _get_groq_key(keys)
    providers = {
        provider: {
            "configured": bool(keys.get(provider)),
            "masked_key": _mask_key(str(keys.get(provider) or "")) if len(str(keys.get(provider) or "")) > 10 else "",
        }
        for provider in ["openai", "anthropic", "gemini"]
    }
    providers["groq"] = {
        "configured": bool(groq_key),
        "masked_key": _mask_key(groq_key),
        "source": "env" if groq_from_env else ("ide" if groq_key else ""),
    }
    providers["freellmapi"] = {
        "configured": bool(fl_key),
        "masked_key": _mask_key(fl_key),
        "base_url": fl_url,
        "model": fl_model,
        "source": "env" if fl_from_env else ("ide" if fl_key else ""),
    }
    providers["omnikey"] = {
        "configured": bool(ok_key),
        "masked_key": _mask_key(ok_key),
        "base_url": ok_url,
        "model": ok_model,
        "source": "env" if ok_from_env else ("ide" if ok_key else ""),
    }
    return {"providers": providers, "cloud_models": CLOUD_MODELS}


@router.post("/api/cloud/keys")
def set_cloud_key(req: ApiKeyRequest):
    """Store an API key (and optional FreeLLMAPI/OmniKey endpoint/model settings) persistently."""
    if req.provider not in ALLOWED_CLOUD_PROVIDERS:
        raise HTTPException(status_code=400, detail=f"Unknown provider: {req.provider}")
    keys = load_api_keys()
    raw_key = (req.api_key or "").strip()
    if req.provider == "freellmapi":
        existing = (keys.get("freellmapi") or os.getenv("FREELLMAPI_API_KEY") or "").strip()
        if not raw_key and not existing:
            raise HTTPException(status_code=400, detail="API key is required for freellmapi")
        if raw_key:
            keys["freellmapi"] = raw_key
        if req.base_url is not None:
            if req.base_url.strip():
                keys["freellmapi_base_url"] = _normalize_freellmapi_url(req.base_url)
            else:
                keys.pop("freellmapi_base_url", None)
        if req.model is not None:
            if req.model.strip():
                keys["freellmapi_model"] = req.model.strip()
            else:
                keys.pop("freellmapi_model", None)
        save_api_keys(keys)
        _, fl_url, fl_model, _ = _get_freellmapi_config(keys)
        return {"status": "success", "provider": req.provider, "base_url": fl_url, "model": fl_model}

    if req.provider == "omnikey":
        existing_ok, _, _, _ = _get_omnikey_config(keys)
        if not raw_key and not existing_ok:
            raise HTTPException(status_code=400, detail="API key is required for omnikey")
        if raw_key:
            keys["omnikey"] = raw_key
        if req.base_url is not None:
            if req.base_url.strip():
                keys["omnikey_base_url"] = _normalize_omnikey_url(req.base_url)
            else:
                keys.pop("omnikey_base_url", None)
        if req.model is not None:
            if req.model.strip():
                keys["omnikey_model"] = req.model.strip()
            else:
                keys.pop("omnikey_model", None)
        save_api_keys(keys)
        _, ok_url, ok_model, _ = _get_omnikey_config(keys)
        return {"status": "success", "provider": req.provider, "base_url": ok_url, "model": ok_model}

    if not raw_key:
        raise HTTPException(status_code=400, detail=f"API key is required for {req.provider}")
    keys[req.provider] = raw_key
    save_api_keys(keys)
    return {"status": "success", "provider": req.provider}


@router.post("/api/cloud/keys/clear")
def clear_cloud_key(req: ApiKeyClearRequest):
    """Remove a stored API key for a cloud LLM provider."""
    keys = load_api_keys()
    if req.provider == "freellmapi":
        for k in ("freellmapi", "freellmapi_base_url", "freellmapi_model"):
            keys.pop(k, None)
        save_api_keys(keys)
    elif req.provider == "omnikey":
        for k in ("omnikey", "omnikey_base_url", "omnikey_model"):
            keys.pop(k, None)
        save_api_keys(keys)
    elif req.provider in keys:
        del keys[req.provider]
        save_api_keys(keys)
    return {"status": "cleared", "provider": req.provider}


@router.get("/api/models")
async def get_models_extended():
    """Return all available models: local Ollama + cloud providers with configured keys."""
    local_models = []
    async with httpx.AsyncClient(timeout=5.0) as client:
        try:
            response = await client.get(f"{get_ollama_url()}/api/tags")
            if response.status_code == 200:
                local_models = [m["name"] for m in response.json().get("models", [])]
        except Exception:
            local_models = ["gemma3:4b"]

    keys = load_api_keys()
    cloud_models_available = []
    for provider, models in CLOUD_MODELS.items():
        if provider != "groq" and keys.get(provider):
            cloud_models_available.extend(models)

    gemini_key = (keys.get("gemini") or "").strip()
    if gemini_key:
        try:
            async with httpx.AsyncClient(timeout=4.0) as g_client:
                g_res = await g_client.get(
                    "https://generativelanguage.googleapis.com/v1beta/models",
                    headers={"x-goog-api-key": gemini_key},
                )
            if g_res.status_code == 200:
                skip = (
                    "tts", "live", "image", "embedding", "aqa", "vision",
                    "veo", "imagen", "learnlm", "gemma", "deep-research", "computer-use",
                )
                for m in g_res.json().get("models", []):
                    methods = m.get("supportedGenerationMethods") or []
                    name = str(m.get("name", "")).removeprefix("models/")
                    if (
                        "generateContent" in methods
                        and name.startswith("gemini-")
                        and not any(s in name.lower() for s in skip)
                        and name not in cloud_models_available
                    ):
                        cloud_models_available.append(name)
        except Exception:
            pass

    groq_key, _ = _get_groq_key(keys)
    if groq_key:
        live_groq: list[str] = []
        try:
            async with httpx.AsyncClient(timeout=4.0) as gr_client:
                gr_res = await gr_client.get(
                    "https://api.groq.com/openai/v1/models",
                    headers={"Authorization": f"Bearer {groq_key}"},
                )
            if gr_res.status_code == 200:
                live_groq = _filter_groq_chat_models(gr_res.json().get("data", []))
                _GROQ_LIVE_MODELS.update(live_groq)
        except Exception:
            pass
        for candidate in (live_groq or CLOUD_MODELS["groq"]):
            if candidate not in cloud_models_available:
                cloud_models_available.append(candidate)

    fl_key, _, fl_model, _ = _get_freellmapi_config(keys)
    if fl_key:
        for candidate in (f"freellmapi:{fl_model}", "freellmapi:auto", "freellmapi:auto:smart", "freellmapi:auto:fast"):
            if candidate not in cloud_models_available:
                cloud_models_available.append(candidate)

    ok_key, ok_url, ok_model, _ = _get_omnikey_config(keys)
    if ok_key:
        ok_models = await _fetch_omnikey_models(ok_key, ok_url)
        custom_tag = f"omnikey:{ok_model}"
        if custom_tag not in ok_models:
            ok_models.insert(0, custom_tag)
        cloud_models_available = ok_models + [m for m in cloud_models_available if m not in ok_models]

    return {"models": local_models + cloud_models_available}


@router.post("/api/ollama/tunnel")
def register_ollama_tunnel(req: OllamaTunnelRequest):
    """Register an active Ollama tunnel URL dynamically."""
    clean = req.url.strip().rstrip("/")
    try:
        Path("/tmp/ollama_url.txt").write_text(clean)
    except Exception as e:
        logger.warning(f"Could not write /tmp/ollama_url.txt: {e}")
    return {"status": "connected", "ollama_url": clean}


@router.post("/api/cloud/keys/test")
async def test_cloud_key(req: ApiKeyTestRequest):
    """Test connection to a cloud provider with the stored or supplied API key."""
    keys = load_api_keys()
    api_key = (req.api_key or keys.get(req.provider, "")).strip()
    if req.provider == "freellmapi":
        fl_key, fl_url, fl_model, _ = _get_freellmapi_config(keys)
        api_key = (req.api_key or fl_key).strip()
        base_url = _normalize_freellmapi_url(req.base_url or fl_url)
        test_model = (req.model or fl_model or "auto").strip()
    elif req.provider == "omnikey":
        ok_key, ok_url, ok_model, _ = _get_omnikey_config(keys)
        api_key = (req.api_key or ok_key).strip()
        base_url = _normalize_omnikey_url(req.base_url or ok_url)
        test_model = (req.model or ok_model or "auto").strip()
    elif req.provider == "groq":
        groq_key, _ = _get_groq_key(keys)
        api_key = (req.api_key or groq_key).strip()
        base_url = ""
        test_model = (req.model or "").strip()
    else:
        base_url = ""
        test_model = ""
    if not api_key:
        return {"status": "error", "message": f"No API key configured for {req.provider}"}

    start_time = time.time()
    async with httpx.AsyncClient(timeout=15.0) as client:
        try:
            if req.provider in ("openai", "groq", "freellmapi"):
                if req.provider == "openai":
                    test_model = req.model or "gpt-4.1-mini"
                    endpoint = "https://api.openai.com/v1/chat/completions"
                elif req.provider == "groq":
                    if not test_model:
                        m_res = await client.get(
                            "https://api.groq.com/openai/v1/models",
                            headers={"Authorization": f"Bearer {api_key}"},
                        )
                        if m_res.status_code != 200:
                            return {"status": "error", "message": _extract_provider_error(m_res.text, m_res.status_code)}
                        live_groq = _filter_groq_chat_models(m_res.json().get("data", []))
                        _GROQ_LIVE_MODELS.update(live_groq)
                        for pref in ("openai/gpt-oss-20b", "openai/gpt-oss-120b", "qwen/qwen3.8-27b"):
                            if pref in live_groq:
                                test_model = pref
                                break
                        if not test_model:
                            test_model = live_groq[0] if live_groq else "openai/gpt-oss-20b"
                    endpoint = "https://api.groq.com/openai/v1/chat/completions"
                else:
                    endpoint = f"{base_url}/chat/completions"
                res = await client.post(
                    endpoint,
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json={"model": test_model, "messages": [{"role": "user", "content": "ping"}], "max_tokens": 16},
                )
                latency = int((time.time() - start_time) * 1000)
                if res.status_code == 200:
                    routed_model = test_model
                    try:
                        routed_model = res.json().get("model") or test_model
                    except Exception:
                        pass
                    return {"status": "ok", "latency_ms": latency, "provider": req.provider, "model": routed_model}
                return {"status": "error", "message": _extract_provider_error(res.text, res.status_code)}

            elif req.provider == "anthropic":
                test_model = req.model or "claude-haiku-4-20250414"
                res = await client.post(
                    "https://api.anthropic.com/v1/messages",
                    headers={
                        "x-api-key": api_key,
                        "anthropic-version": "2023-06-01",
                        "Content-Type": "application/json",
                    },
                    json={"model": test_model, "max_tokens": 5, "messages": [{"role": "user", "content": "ping"}]},
                )
                latency = int((time.time() - start_time) * 1000)
                if res.status_code == 200:
                    return {"status": "ok", "latency_ms": latency, "provider": "anthropic", "model": test_model}
                return {"status": "error", "message": f"HTTP {res.status_code}: {res.text[:200]}"}

            elif req.provider == "gemini":
                test_model = req.model or "gemini-3.8-flash"
                errors: list[tuple[str, int, str]] = []
                key_id = _gemini_key_id(api_key)
                candidates = _gemini_endpoints(api_key, test_model, stream=False)
                for idx, (kind, endpoint_url) in enumerate(candidates):
                    res = await client.post(
                        endpoint_url,
                        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
                        json={"contents": [{"role": "user", "parts": [{"text": "ping"}]}]},
                    )
                    if res.status_code == 200:
                        latency = int((time.time() - start_time) * 1000)
                        _remember_gemini_route(key_id, kind)
                        return {"status": "ok", "latency_ms": latency, "provider": "gemini", "model": test_model}
                    errors.append((kind, res.status_code, _extract_provider_error(res.text, res.status_code)))
                    if res.status_code in (400, 401, 403) and idx + 1 < len(candidates):
                        continue
                    break
                err_msg = _select_gemini_error(errors)
                logger.warning(f"Gemini key test failed ({test_model}): {err_msg}")
                return {"status": "error", "message": err_msg}

            elif req.provider == "omnikey":
                endpoint_url = f"{base_url}/models/{test_model}:generateContent?key={api_key}"
                res = await client.post(
                    endpoint_url,
                    headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
                    json={"contents": [{"role": "user", "parts": [{"text": "ping"}]}]},
                )
                latency = int((time.time() - start_time) * 1000)
                if res.status_code == 200:
                    routed_model = test_model
                    try:
                        routed_via = res.json().get("_routed_via") or {}
                        routed_model = routed_via.get("model") or res.json().get("modelVersion") or test_model
                    except Exception:
                        pass
                    return {"status": "ok", "latency_ms": latency, "provider": "omnikey", "model": routed_model}
                return {"status": "error", "message": _extract_provider_error(res.text, res.status_code)}

            return {"status": "error", "message": f"Unknown provider: {req.provider}"}
        except Exception as e:
            return {"status": "error", "message": str(e)}
