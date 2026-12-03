"""Cloud LLM API key management, provider testing, model discovery, and Ollama tunnel routes."""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional

import httpx
from fastapi import APIRouter, HTTPException, Request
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
        for provider in ["openai", "anthropic", "gemini", "openrouter"]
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
    """Return all available models: local Ollama/LM Studio/OpenAI-compat + configured cloud providers."""
    platform_snapshot: dict = {}
    local_models: list[str] = []
    try:
        from conformance.llm_gateway import discover_models
        from ..services.workspace_paths import get_active_workspace_root

        platform_snapshot = discover_models(workspace=get_active_workspace_root(), probe_live=True, timeout=1.5)
        local_models = [m for m in platform_snapshot.get("local_models", []) if m]
    except Exception:
        async with httpx.AsyncClient(timeout=3.0) as client:
            try:
                response = await client.get(f"{get_ollama_url()}/api/tags")
                if response.status_code == 200:
                    local_models = [m["name"] for m in response.json().get("models", [])]
            except Exception:
                local_models = []

    keys = load_api_keys()
    cloud_models_available: list[str] = []
    for provider, models in CLOUD_MODELS.items():
        if provider != "groq" and keys.get(provider):
            for m in models:
                tag = f"openrouter:{m}" if provider == "openrouter" else m
                if tag not in cloud_models_available:
                    cloud_models_available.append(tag)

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

    all_models = local_models + cloud_models_available
    if not all_models:
        all_models = ["gemma3:4b"]

    active_model = platform_snapshot.get("active_model") or all_models[0]
    if active_model == "auto":
        active_model = all_models[0]
    return {
        "models": all_models,
        "active_model": active_model,
        "roles": platform_snapshot.get("roles", {}),
        "local_endpoints": platform_snapshot.get("local_endpoints", {}),
    }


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
            if req.provider in ("openai", "groq", "openrouter", "freellmapi"):
                if req.provider == "openai":
                    test_model = req.model or "gpt-4.1-mini"
                    endpoint = "https://api.openai.com/v1/chat/completions"
                elif req.provider == "openrouter":
                    test_model = req.model or "qwen/qwen3-coder:free"
                    endpoint = "https://openrouter.ai/api/v1/chat/completions"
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
                test_model = req.model or "gemini-2.5-flash"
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


# ── Unified Platform Config, Local Endpoints & Workspace Session Sync ──


class PlatformConfigUpdateRequest(BaseModel):
    active_model: Optional[str] = None
    roles: Optional[dict] = None
    permission_mode: Optional[str] = None
    project_scoped: bool = False


class LocalEndpointRequest(BaseModel):
    name: str
    kind: str = "openai_compat"
    base_url: str
    default_model: str = ""
    enabled: bool = True
    api_key: Optional[str] = None
    activate: bool = False


class LocalEndpointTestRequest(BaseModel):
    name: Optional[str] = None
    kind: str = "openai_compat"
    base_url: str
    default_model: str = ""
    api_key: Optional[str] = None


class WorkspaceSessionUpdateRequest(BaseModel):
    workspace_path: Optional[str] = None
    blueprint: Optional[str] = None
    active_model: Optional[str] = None
    permission_mode: Optional[str] = None
    chat_history: Optional[list] = None


class PlatformInitRequest(BaseModel):
    target_path: Optional[str] = None
    create_dir: bool = True
    project_name: Optional[str] = None
    blueprint: str = "clean"
    stack: str = "python"
    prompt: Optional[str] = None
    arcgen_graph: Optional[dict] = None
    model: Optional[str] = None
    overwrite: bool = False


@router.get("/api/platform/config")
def get_platform_config_route():
    from conformance.platform_config import SecretStore, load_platform_config
    from ..services.workspace_paths import get_active_workspace_root

    ws = get_active_workspace_root()
    cfg = load_platform_config(workspace=ws)
    sec = SecretStore()
    return {
        "config": cfg.model_dump(mode="json"),
        "cloud_providers": sec.status_map(),
        "workspace_path": str(ws),
        "eval_mode": os.getenv("ARCHON_EVAL_MODE") == "1" or cfg.eval_mode,
    }


@router.put("/api/platform/config")
def update_platform_config_route(req: PlatformConfigUpdateRequest):
    from conformance.platform_config import (
        load_platform_config,
        load_workspace_session,
        save_platform_config,
        save_workspace_session,
    )
    from ..services.workspace_paths import get_active_workspace_root

    ws = get_active_workspace_root()
    cfg = load_platform_config(workspace=ws if req.project_scoped else None)
    if req.active_model is not None:
        cfg.active_model = req.active_model.strip() or "auto"
    if req.roles:
        for k, v in req.roles.items():
            if k in ("coder", "architect", "classifier"):
                cfg.roles[k] = str(v or "").strip()
    if req.permission_mode in ("approval", "auto_edit", "full_auto"):
        cfg.permission_mode = req.permission_mode  # type: ignore[assignment]
    saved_path = save_platform_config(cfg, project_workspace=ws if req.project_scoped else None)

    sess = load_workspace_session(ws)
    if req.active_model is not None:
        sess.active_model = cfg.active_model
    if req.permission_mode in ("approval", "auto_edit", "full_auto"):
        sess.permission_mode = cfg.permission_mode
    save_workspace_session(ws, sess)
    return {"status": "saved", "path": str(saved_path), "config": cfg.model_dump(mode="json")}


@router.get("/api/platform/local-endpoints")
def list_local_endpoints_route():
    from conformance.llm_gateway import discover_models
    from ..services.workspace_paths import get_active_workspace_root

    snap = discover_models(workspace=get_active_workspace_root(), probe_live=True, timeout=1.5)
    return {"local_endpoints": snap["local_endpoints"], "local_models": snap["local_models"]}


@router.post("/api/platform/local-endpoints")
def save_local_endpoint_route(req: LocalEndpointRequest):
    from conformance.llm_gateway import probe_local_endpoint
    from conformance.platform_config import (
        LocalEndpointConfig,
        SecretStore,
        load_platform_config,
        normalize_runtime_url,
        save_platform_config,
    )

    clean_name = req.name.strip().lower().replace(" ", "-")
    if not clean_name:
        raise HTTPException(status_code=400, detail="Endpoint name is required")
    kind = "ollama" if req.kind == "ollama" else "openai_compat"
    norm_url = normalize_runtime_url(req.base_url, "" if kind == "ollama" else "/v1")
    if not norm_url:
        raise HTTPException(status_code=400, detail="base_url is required")

    cfg = load_platform_config()
    ep = LocalEndpointConfig(
        name=clean_name,
        kind=kind,
        base_url=norm_url,
        default_model=req.default_model.strip(),
        enabled=req.enabled,
    )
    cfg.local_endpoints[clean_name] = ep

    sec = SecretStore()
    if req.api_key is not None:
        if req.api_key.strip():
            sec.set_key(f"local:{clean_name}", req.api_key.strip())
        else:
            sec.clear_key(f"local:{clean_name}")

    ep_key, _ = sec.get_key(f"local:{clean_name}")
    reachable, found_models, err = probe_local_endpoint(ep, api_key=ep_key, timeout=2.0)
    if req.activate:
        chosen = ep.default_model or (found_models[0] if found_models else "")
        if chosen:
            cfg.active_model = chosen if (clean_name == "ollama" and kind == "ollama") else f"{clean_name}:{chosen}"
    save_platform_config(cfg)
    return {
        "status": "saved",
        "endpoint": ep.model_dump(mode="json"),
        "reachable": reachable,
        "models": found_models,
        "error": err,
        "active_model": cfg.active_model,
    }


@router.delete("/api/platform/local-endpoints/{name}")
def delete_local_endpoint_route(name: str):
    from conformance.platform_config import SecretStore, load_platform_config, save_platform_config

    clean = name.strip().lower()
    cfg = load_platform_config()
    if clean in ("ollama", "lmstudio"):
        raise HTTPException(status_code=400, detail=f"Built-in endpoint '{clean}' cannot be deleted; disable it instead.")
    if clean not in cfg.local_endpoints:
        raise HTTPException(status_code=404, detail=f"Unknown local endpoint: {clean}")
    cfg.local_endpoints.pop(clean, None)
    SecretStore().clear_key(f"local:{clean}")
    save_platform_config(cfg)
    return {"status": "deleted", "name": clean}


@router.post("/api/platform/local-endpoints/test")
def test_local_endpoint_route(req: LocalEndpointTestRequest):
    from conformance.llm_gateway import probe_local_endpoint
    from conformance.platform_config import LocalEndpointConfig, SecretStore, normalize_runtime_url

    kind = "ollama" if req.kind == "ollama" else "openai_compat"
    norm_url = normalize_runtime_url(req.base_url, "" if kind == "ollama" else "/v1")
    ep = LocalEndpointConfig(
        name=(req.name or "custom").strip().lower(),
        kind=kind,
        base_url=norm_url,
        default_model=req.default_model.strip(),
        enabled=True,
    )
    key = (req.api_key or "").strip()
    if not key and req.name:
        key, _ = SecretStore().get_key(f"local:{req.name.strip().lower()}")
    start = time.time()
    ok, models, err = probe_local_endpoint(ep, api_key=key, timeout=3.0)
    latency = int((time.time() - start) * 1000)
    if ok:
        return {"status": "ok", "latency_ms": latency, "models": models, "base_url": norm_url}
    return {"status": "error", "message": err or "Endpoint unreachable", "base_url": norm_url}


@router.get("/api/platform/session")
def get_platform_session_route():
    from conformance.platform_config import load_platform_config, load_workspace_session
    from ..services.workspace_paths import get_active_workspace_root

    ws = get_active_workspace_root()
    cfg = load_platform_config(workspace=ws)
    sess = load_workspace_session(ws)
    return {
        "session": sess.model_dump(mode="json"),
        "workspace_path": str(ws),
        "project_name": ws.name,
        "eval_mode": os.getenv("ARCHON_EVAL_MODE") == "1" or cfg.eval_mode,
    }


@router.put("/api/platform/session")
def update_platform_session_route(req: WorkspaceSessionUpdateRequest):
    from conformance.platform_config import load_workspace_session, save_workspace_session
    from ..services.workspace_paths import get_active_workspace_root

    ws = Path(req.workspace_path).resolve() if req.workspace_path and Path(req.workspace_path).is_dir() else get_active_workspace_root()
    sess = load_workspace_session(ws)
    if req.blueprint is not None:
        sess.blueprint = req.blueprint
    if req.active_model is not None:
        sess.active_model = req.active_model
    if req.permission_mode in ("approval", "auto_edit", "full_auto"):
        sess.permission_mode = req.permission_mode  # type: ignore[assignment]
    if req.chat_history is not None:
        sess.chat_history = req.chat_history
    save_workspace_session(ws, sess)
    return {"status": "saved", "session": sess.model_dump(mode="json")}


@router.post("/api/platform/init")
async def platform_init_route(req: PlatformInitRequest):
    """Initialize `.archon/ruleset.json`, optionally scaffold starter code, and sync Studio conformance state."""
    from conformance.scaffolder import init_workspace_async
    from conformance.studio.service import ConformanceService
    from ..services.workspace_paths import add_recent_project, get_active_workspace_root, set_active_workspace_root

    if req.target_path and req.target_path.strip():
        target = Path(req.target_path.strip()).expanduser().resolve()
        if not target.exists():
            if not req.create_dir:
                raise HTTPException(status_code=404, detail=f"Target directory does not exist: {target}")
            target.mkdir(parents=True, exist_ok=True)
        set_active_workspace_root(target)
        add_recent_project(str(target).replace("\\", "/"))
    else:
        target = get_active_workspace_root()

    res = await init_workspace_async(
        target_dir=target,
        project_name=req.project_name,
        blueprint=req.blueprint,
        stack=req.stack,
        prompt=req.prompt,
        arcgen_graph=req.arcgen_graph,
        model_spec=req.model,
        overwrite=req.overwrite,
    )
    try:
        ConformanceService(str(target)).run_audit(target_path=str(target), blueprint_id="workspace")
    except Exception:
        pass
    return res.model_dump(mode="json")


# ── Self-Serve Discord Bot Setup, Invite & Gateway Bridge ─────────────────────

class DiscordConfigUpdateRequest(BaseModel):
    application_id: Optional[str] = None
    public_key: Optional[str] = None
    guild_id: Optional[str] = None
    channel_id: Optional[str] = None
    approver_ids: Optional[str] = None
    interactions_base_url: Optional[str] = None
    gateway_bridge_enabled: Optional[bool] = None
    bot_token: Optional[str] = None
    webhook_url: Optional[str] = None


class DiscordClearRequest(BaseModel):
    kind: str = "all"  # "bot" | "webhook" | "all"


class DiscordSyncRequest(BaseModel):
    guild_id: Optional[str] = None
    global_scope: bool = False


class DiscordBridgeToggleRequest(BaseModel):
    enabled: bool = True


def make_discord_interaction_handler():
    """Build an interaction callback for `DiscordGatewayBridge` bound to the current workspace."""
    from conformance.discord_bridge import resolve_discord_settings
    from ..ci_approvals.discord_bot import process_discord_interaction

    def _handler(payload: Dict[str, Any], background_runner=None) -> Dict[str, Any]:
        ds = resolve_discord_settings()
        raw_ids = str(ds.get("approver_ids") or "").strip()
        allowed = {x.strip() for x in raw_ids.split(",") if x.strip()} if raw_ids else None
        base_url = str(ds.get("interactions_base_url") or "").strip() or None
        return process_discord_interaction(
            payload,
            allowed_user_ids=allowed,
            background_runner=background_runner,
            base_url=base_url,
        )

    return _handler


def _build_discord_status_payload(request: Optional[Request] = None) -> Dict[str, Any]:
    from conformance.discord_bridge import get_gateway_bridge_status, resolve_discord_settings
    from ..services.workspace_paths import get_active_workspace_root

    ws = get_active_workspace_root()
    ds = resolve_discord_settings(workspace=ws)
    base = ds["interactions_base_url"] or (str(request.base_url).rstrip("/") if request else "http://127.0.0.1:8420")
    return {
        "application_id": ds["application_id"],
        "public_key": ds["public_key"],
        "guild_id": ds["guild_id"],
        "channel_id": ds["channel_id"],
        "approver_ids": ds["approver_ids"],
        "interactions_base_url": ds["interactions_base_url"],
        "interactions_endpoint_url": f"{base}/api/ci/approvals/discord/interactions",
        "gateway_bridge_enabled": ds["gateway_bridge_enabled"],
        "bot_configured": ds["bot_configured"],
        "webhook_configured": ds["webhook_configured"],
        "bot_token_masked": ds["bot_token_masked"],
        "webhook_url_masked": ds["webhook_url_masked"],
        "bot_source": ds["bot_source"],
        "webhook_source": ds["webhook_source"],
        "invite_url": ds["invite_url"],
        "bridge": get_gateway_bridge_status(),
        "workspace_name": ws.name,
    }


@router.get("/api/platform/discord/status")
def discord_status_route(request: Request):
    return _build_discord_status_payload(request)


@router.put("/api/platform/discord/config")
def update_discord_config_route(req: DiscordConfigUpdateRequest, request: Request):
    from conformance.discord_bridge import (
        extract_app_id_from_bot_token,
        fetch_bot_identity,
        resolve_discord_settings,
        start_gateway_bridge,
        stop_gateway_bridge,
    )
    from conformance.platform_config import (
        SecretStore,
        load_platform_config,
        save_platform_config,
    )
    from ..services.workspace_paths import get_active_workspace_root

    ws = get_active_workspace_root()
    cfg = load_platform_config()
    sec = SecretStore()

    if req.bot_token is not None and req.bot_token.strip():
        sec.set_key("discord_bot_token", req.bot_token.strip())
    if req.webhook_url is not None and req.webhook_url.strip():
        sec.set_key("discord_webhook_url", req.webhook_url.strip())

    d = cfg.discord
    if req.application_id is not None:
        d.application_id = req.application_id.strip()
    if req.public_key is not None:
        d.public_key = req.public_key.strip()
    if req.guild_id is not None:
        d.guild_id = req.guild_id.strip()
    if req.channel_id is not None:
        d.channel_id = req.channel_id.strip()
    if req.approver_ids is not None:
        d.approver_ids = req.approver_ids.strip()
    if req.interactions_base_url is not None:
        d.interactions_base_url = req.interactions_base_url.strip().rstrip("/")
    if req.gateway_bridge_enabled is not None:
        d.gateway_bridge_enabled = bool(req.gateway_bridge_enabled)

    # Auto-resolve application_id from bot token or Discord /users/@me if missing
    current_tok, _ = sec.get_key("discord_bot_token")
    if not d.application_id and current_tok.strip():
        inferred = extract_app_id_from_bot_token(current_tok)
        if inferred:
            d.application_id = inferred
        else:
            ident = fetch_bot_identity(current_tok)
            if ident.get("ok") and ident.get("id"):
                d.application_id = str(ident["id"])

    save_platform_config(cfg)
    ds = resolve_discord_settings(workspace=ws)

    if req.gateway_bridge_enabled is True or (d.gateway_bridge_enabled and req.bot_token):
        if ds["bot_token"]:
            start_gateway_bridge(ds["bot_token"], make_discord_interaction_handler())
    elif req.gateway_bridge_enabled is False:
        stop_gateway_bridge()

    return {"status": "saved", **_build_discord_status_payload(request)}


@router.delete("/api/platform/discord/credentials")
def clear_discord_credentials_route(kind: str = "all", request: Request = None):  # type: ignore[assignment]
    from conformance.discord_bridge import stop_gateway_bridge
    from conformance.platform_config import SecretStore, load_platform_config, save_platform_config

    sec = SecretStore()
    cfg = load_platform_config()
    norm = (kind or "all").strip().lower()
    if norm in ("bot", "all"):
        sec.clear_key("discord_bot_token")
        cfg.discord.gateway_bridge_enabled = False
        stop_gateway_bridge()
    if norm in ("webhook", "all"):
        sec.clear_key("discord_webhook_url")
    save_platform_config(cfg)
    return {"status": "cleared", "kind": norm, **_build_discord_status_payload(request)}


@router.get("/api/platform/discord/guilds")
def list_discord_guilds_route():
    from conformance.discord_bridge import (
        build_discord_invite_url,
        fetch_bot_guilds,
        fetch_bot_identity,
        resolve_discord_settings,
    )
    from conformance.platform_config import load_platform_config, save_platform_config

    ds = resolve_discord_settings()
    tok = ds["bot_token"]
    if not tok:
        raise HTTPException(status_code=400, detail="Save a Discord Bot Token first.")

    ident = fetch_bot_identity(tok)
    if ident.get("ok") and ident.get("id") and not ds["application_id"]:
        cfg = load_platform_config()
        cfg.discord.application_id = str(ident["id"])
        save_platform_config(cfg)
        ds = resolve_discord_settings()

    guilds_res = fetch_bot_guilds(tok)
    if not guilds_res["ok"]:
        raise HTTPException(status_code=502, detail=guilds_res.get("error") or "Failed to list Discord servers.")
    return {
        "bot": ident,
        "application_id": ds["application_id"],
        "invite_url": build_discord_invite_url(ds["application_id"], guild_id=ds["guild_id"]),
        "guilds": guilds_res["guilds"],
    }


@router.get("/api/platform/discord/guilds/{guild_id}/channels")
def list_discord_guild_channels_route(guild_id: str):
    from conformance.discord_bridge import fetch_guild_channels, resolve_discord_settings

    tok = resolve_discord_settings()["bot_token"]
    if not tok:
        raise HTTPException(status_code=400, detail="Save a Discord Bot Token first.")
    res = fetch_guild_channels(tok, guild_id)
    if not res["ok"]:
        raise HTTPException(status_code=502, detail=res.get("error") or "Failed to list channels.")
    return {"guild_id": guild_id, "channels": res["channels"]}


@router.post("/api/platform/discord/sync-commands")
def sync_discord_commands_route(req: DiscordSyncRequest):
    from conformance.discord_bridge import resolve_discord_settings, sync_discord_slash_commands

    ds = resolve_discord_settings()
    if not ds["bot_token"]:
        raise HTTPException(status_code=400, detail="Bot Token is required to register slash commands.")
    target_guild = "" if req.global_scope else ((req.guild_id or ds["guild_id"] or "").strip())
    res = sync_discord_slash_commands(
        application_id=ds["application_id"],
        bot_token=ds["bot_token"],
        guild_id=target_guild,
    )
    if not res["ok"]:
        raise HTTPException(status_code=502, detail=res.get("error") or "Slash command registration failed.")
    return res


@router.post("/api/platform/discord/test")
def test_discord_connection_route():
    from conformance.discord_bridge import resolve_discord_settings, send_discord_test_message
    from ..services.workspace_paths import get_active_workspace_root

    ws = get_active_workspace_root()
    ds = resolve_discord_settings(workspace=ws)
    res = send_discord_test_message(
        bot_token=ds["bot_token"],
        channel_id=ds["channel_id"],
        webhook_url=ds["webhook_url"],
        workspace_name=ws.name,
    )
    if not res["ok"]:
        raise HTTPException(status_code=400 if res["mode"] == "none" else 502, detail=res["message"])
    return res


@router.post("/api/platform/discord/bridge")
def toggle_discord_bridge_route(req: DiscordBridgeToggleRequest, request: Request):
    from conformance.discord_bridge import (
        resolve_discord_settings,
        start_gateway_bridge,
        stop_gateway_bridge,
    )
    from conformance.platform_config import load_platform_config, save_platform_config

    cfg = load_platform_config()
    ds = resolve_discord_settings()
    if req.enabled:
        if not ds["bot_token"]:
            raise HTTPException(status_code=400, detail="Save a Discord Bot Token before starting the Gateway bridge.")
        cfg.discord.gateway_bridge_enabled = True
        save_platform_config(cfg)
        start_gateway_bridge(ds["bot_token"], make_discord_interaction_handler())
    else:
        cfg.discord.gateway_bridge_enabled = False
        save_platform_config(cfg)
        stop_gateway_bridge()
    return _build_discord_status_payload(request)
