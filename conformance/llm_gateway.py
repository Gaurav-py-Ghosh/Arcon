"""Unified Cloud + Local LLM discovery, routing, and SSE streaming gateway."""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

import httpx

from conformance.platform_config import (
    ALL_CLOUD_PROVIDERS,
    LocalEndpointConfig,
    PlatformConfig,
    SecretStore,
    load_platform_config,
    load_workspace_session,
    normalize_runtime_url,
)
from conformance.observability import (
    trace_llm_call,
    update_llm_tokens,
    is_tracing_enabled,
)

VALID_CLOUD_MODELS: Dict[str, List[str]] = {
    "openai": ["gpt-4.1", "gpt-4.1-mini", "gpt-4.1-nano", "o3", "o4-mini"],
    "anthropic": ["claude-sonnet-4-20250514", "claude-3-7-sonnet-latest", "claude-3-5-haiku-latest"],
    "gemini": ["gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.5-flash-lite"],
    "groq": ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "llama-3.3-70b-versatile", "llama-3.1-8b-instant"],
    "openrouter": ["qwen/qwen3-coder:free", "deepseek/deepseek-chat-v3-0324:free", "anthropic/claude-sonnet-4"],
}

PREFIX_CLOUD_PROVIDERS: Tuple[str, ...] = (
    "openai",
    "anthropic",
    "gemini",
    "groq",
    "omnikey",
    "openrouter",
    "freellmapi",
)

_NO_NATIVE_TOOLS_MODELS: set[str] = set()


def _normalize_usage(
    prompt_tokens: Any = 0,
    completion_tokens: Any = 0,
    total_tokens: Any = None,
) -> Dict[str, int]:
    """Normalize provider-specific token counters into prompt/completion/total integers."""
    try:
        p = max(0, int(prompt_tokens or 0))
    except (TypeError, ValueError):
        p = 0
    try:
        c = max(0, int(completion_tokens or 0))
    except (TypeError, ValueError):
        c = 0
    try:
        t = max(0, int(total_tokens)) if total_tokens is not None else (p + c)
    except (TypeError, ValueError):
        t = p + c
    if t == 0 and (p or c):
        t = p + c
    return {"prompt_tokens": p, "completion_tokens": c, "total_tokens": t}


def probe_local_endpoint(
    ep: LocalEndpointConfig,
    api_key: str = "",
    timeout: float = 1.5,
    transport: Optional[httpx.BaseTransport] = None,
) -> Tuple[bool, List[str], str]:
    """Probe an Ollama or OpenAI-compatible local server without requiring an API key."""
    if not ep.enabled:
        return False, [], "disabled"

    default_path = "" if ep.kind == "ollama" else "/v1"
    base = normalize_runtime_url(ep.base_url, default_path)
    if not base:
        return False, [], "empty base_url"

    headers: Dict[str, str] = {}
    if api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"

    try:
        with httpx.Client(timeout=timeout, transport=transport) as client:
            if ep.kind == "ollama":
                resp = client.get(f"{base}/api/tags", headers=headers)
                if resp.status_code != 200:
                    return False, [], f"HTTP {resp.status_code}"
                models = [str(m.get("name", "")).strip() for m in (resp.json().get("models") or []) if m.get("name")]
                if not models and ep.default_model:
                    models = [ep.default_model]
                return True, models, ""

            resp = client.get(f"{base}/models", headers=headers)
            if resp.status_code != 200:
                return False, [], f"HTTP {resp.status_code}"
            payload = resp.json()
            data = payload.get("data") if isinstance(payload, dict) else []
            models = [
                str(m.get("id", "")).strip()
                for m in (data or [])
                if isinstance(m, dict) and str(m.get("id", "")).strip()
            ]
            if not models and ep.default_model:
                models = [ep.default_model]
            return True, models, ""
    except Exception as exc:
        return False, [], str(exc)


def _format_local_model_id(ep_name: str, ep_kind: str, model_id: str) -> str:
    if ep_name == "ollama" and ep_kind == "ollama":
        return model_id
    return f"{ep_name}:{model_id}"


def discover_models(
    workspace: Optional[Path] = None,
    probe_live: bool = True,
    timeout: float = 1.5,
    transport: Optional[httpx.BaseTransport] = None,
    home: Optional[Path] = None,
) -> Dict[str, Any]:
    """Discover all available local + cloud models and resolve effective default selection."""
    sec = SecretStore(home=home)
    cfg = load_platform_config(workspace=workspace, home=sec.home)

    local_models: List[str] = []
    local_status: Dict[str, Dict[str, Any]] = {}

    for ep_name, ep in cfg.local_endpoints.items():
        if not ep.enabled:
            local_status[ep_name] = {
                "name": ep_name,
                "kind": ep.kind,
                "base_url": ep.base_url,
                "enabled": False,
                "reachable": False,
                "models": [],
                "error": "disabled",
            }
            continue

        ep_key, _ = sec.get_key(f"local:{ep_name}")
        reachable = False
        found: List[str] = []
        err = ""
        if probe_live:
            reachable, found, err = probe_local_endpoint(ep, api_key=ep_key, timeout=timeout, transport=transport)
        if not found and ep.default_model and (ep_name != "lmstudio" or reachable):
            found = [ep.default_model]

        tagged: List[str] = []
        for m in found:
            full = _format_local_model_id(ep_name, ep.kind, m)
            tagged.append(full)
            if full not in local_models:
                local_models.append(full)

        local_status[ep_name] = {
            "name": ep_name,
            "kind": ep.kind,
            "base_url": normalize_runtime_url(ep.base_url, "" if ep.kind == "ollama" else "/v1"),
            "default_model": ep.default_model,
            "enabled": ep.enabled,
            "reachable": reachable,
            "models": tagged,
            "error": err,
        }

    cloud_models: List[str] = []
    cloud_status = sec.status_map(ALL_CLOUD_PROVIDERS)

    for prov in ("omnikey", "groq", "openai", "anthropic", "gemini", "openrouter", "freellmapi"):
        if not cloud_status.get(prov, {}).get("configured"):
            continue
        if prov in VALID_CLOUD_MODELS:
            for m in VALID_CLOUD_MODELS[prov]:
                tag = f"{prov}:{m}" if prov == "openrouter" else m
                if tag not in cloud_models:
                    cloud_models.append(tag)
        elif prov == "omnikey":
            pref = cfg.provider_models.get("omnikey") or os.getenv("OMNIKEY_MODEL") or "auto"
            for tag in (f"omnikey:{pref}", "omnikey:auto", "omnikey:gemini-2.5-flash"):
                if tag not in cloud_models:
                    cloud_models.append(tag)
        elif prov == "freellmapi":
            pref = cfg.provider_models.get("freellmapi") or os.getenv("FREELLMAPI_MODEL") or "auto"
            for tag in (f"freellmapi:{pref}", "freellmapi:auto"):
                if tag not in cloud_models:
                    cloud_models.append(tag)

    combined = list(dict.fromkeys(local_models + cloud_models))
    if not combined:
        combined = ["gemma3:4b"]

    effective = ""
    if workspace is not None:
        ws_session = load_workspace_session(workspace)
        if ws_session.active_model and ws_session.active_model != "auto":
            effective = ws_session.active_model
    if not effective and cfg.active_model and cfg.active_model != "auto":
        effective = cfg.active_model
    if not effective:
        effective = combined[0]

    return {
        "models": combined,
        "local_models": local_models,
        "cloud_models": cloud_models,
        "active_model": effective,
        "roles": cfg.roles,
        "local_endpoints": local_status,
        "cloud_providers": cloud_status,
    }


def resolve_model_spec(
    model_spec: Optional[str],
    role: str = "coder",
    workspace: Optional[Path] = None,
    home: Optional[Path] = None,
) -> Dict[str, Any]:
    """Resolve model string (`provider:model` or bare tag like `gemma3:4b`) to concrete endpoint + auth."""
    sec = SecretStore(home=home)
    cfg = load_platform_config(workspace=workspace, home=sec.home)

    chosen = (model_spec or "").strip()
    if not chosen or chosen == "auto":
        role_override = (cfg.roles.get(role) or "").strip()
        if role_override and role_override != "auto":
            chosen = role_override
        elif cfg.active_model and cfg.active_model != "auto":
            chosen = cfg.active_model
        elif workspace is not None:
            ws_model = load_workspace_session(workspace).active_model
            chosen = ws_model if ws_model and ws_model != "auto" else ""

    if not chosen:
        discovered = discover_models(workspace=workspace, probe_live=False, home=sec.home)
        chosen = discovered["active_model"]

    provider = ""
    model = chosen
    if ":" in chosen:
        prefix, rest = chosen.split(":", 1)
        p_low = prefix.strip().lower()
        if p_low in PREFIX_CLOUD_PROVIDERS or p_low in cfg.local_endpoints:
            provider = p_low
            model = rest.strip() or (cfg.provider_models.get(p_low) or "")

    if not provider:
        for p_name, m_list in VALID_CLOUD_MODELS.items():
            if chosen in m_list:
                provider = p_name
                break
        if not provider:
            if chosen.startswith("gemini-"):
                provider = "gemini"
            elif chosen.startswith("claude-"):
                provider = "anthropic"
            elif chosen.startswith(("llama-", "meta-llama/", "qwen/", "openai/gpt-oss", "moonshotai/", "mixtral-")):
                provider = "groq"
            elif chosen.startswith(("gpt-", "o3", "o4-")):
                provider = "openai"
            else:
                provider = "ollama"

    if provider in cfg.local_endpoints:
        ep = cfg.local_endpoints[provider]
        ep_key, _ = sec.get_key(f"local:{provider}")
        resolved_model = model or ep.default_model or "gemma3:4b"
        return {
            "spec": chosen,
            "provider": provider,
            "kind": ep.kind,
            "model": resolved_model,
            "base_url": normalize_runtime_url(ep.base_url, "" if ep.kind == "ollama" else "/v1"),
            "api_key": ep_key,
            "requires_key": False,
        }

    api_key, _ = sec.get_key(provider)
    base_url = cfg.provider_urls.get(provider, "")
    return {
        "spec": chosen,
        "provider": provider,
        "kind": provider,
        "model": model or cfg.provider_models.get(provider, "") or "auto",
        "base_url": normalize_runtime_url(base_url),
        "api_key": api_key,
        "requires_key": True,
    }


def _parse_retry_after_seconds(resp: httpx.Response, default: float = 2.0) -> float:
    """Parse Retry-After header or Groq 'try again in ...' duration with a small safety buffer."""
    try:
        hdr = resp.headers.get("retry-after")
    except Exception:
        hdr = None
    if hdr:
        try:
            return max(0.05, float(hdr) + 0.35)
        except ValueError:
            pass
    text = ""
    try:
        text = resp.text or ""
    except Exception:
        text = ""
    m = re.search(r"try again in (?:(\d+)m)?([\d.]+)(ms|s)\b", text, re.IGNORECASE)
    if m:
        mins = float(m.group(1)) if m.group(1) else 0.0
        val = float(m.group(2))
        unit = m.group(3).lower()
        secs = val / 1000.0 if unit == "ms" else val
        return max(0.05, mins * 60.0 + secs + 0.35)
    return default


def _build_failover_candidates(
    primary: Dict[str, Any],
    workspace: Optional[Path] = None,
    home: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Build ordered failover list: primary -> alternate models (same TPM isolation) -> cross-provider backup."""
    candidates: List[Dict[str, Any]] = [primary]
    prov = primary.get("provider")
    sec = SecretStore(home=home)
    cfg = load_platform_config(workspace=workspace, home=sec.home)

    if prov == "groq":
        primary_model = str(primary.get("model") or "")
        for alt_model in ("llama-3.3-70b-versatile", "llama-3.1-8b-instant"):
            if alt_model != primary_model:
                candidates.append({
                    **primary,
                    "spec": f"groq:{alt_model}",
                    "model": alt_model,
                })
        omnikey_key, _ = sec.get_key("omnikey")
        if not omnikey_key:
            omnikey_key = (os.getenv("OMNIKEY_API_KEY") or "").strip()
        if omnikey_key:
            ok_base = normalize_runtime_url(
                cfg.provider_urls.get("omnikey") or "https://omnikey-ai-unified-key-manager.onrender.com/v1beta"
            )
            candidates.append({
                "spec": "omnikey:auto",
                "provider": "omnikey",
                "kind": "omnikey",
                "model": "auto",
                "base_url": ok_base,
                "api_key": omnikey_key,
                "requires_key": True,
            })
        if primary_model != "openai/gpt-oss-20b":
            candidates.append({
                **primary,
                "spec": "groq:openai/gpt-oss-20b",
                "model": "openai/gpt-oss-20b",
            })
    elif prov == "omnikey":
        if str(primary.get("model") or "") != "auto":
            candidates.append({
                **primary,
                "spec": "omnikey:auto",
                "model": "auto",
            })
        groq_key, _ = sec.get_key("groq")
        if not groq_key:
            groq_key = (os.getenv("GROQ_API_KEY") or os.getenv("GROQ_API_KEY_2") or "").strip()
        if groq_key:
            for alt_model in ("llama-3.1-8b-instant", "llama-3.3-70b-versatile", "openai/gpt-oss-20b"):
                candidates.append({
                    "spec": f"groq:{alt_model}",
                    "provider": "groq",
                    "kind": "groq",
                    "model": alt_model,
                    "base_url": "",
                    "api_key": groq_key,
                    "requires_key": True,
                })
    return candidates


def _is_retryable_status(status: int) -> bool:
    return status in (429, 502, 503, 504)


def _extract_error(body: str, status_code: int) -> str:
    try:
        parsed = json.loads(body)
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
    compact = " ".join((body or "").split())[:200]
    return f"HTTP {status_code}: {compact or 'Request failed'}"


async def stream_chat(
    messages: List[Dict[str, str]],
    model_spec: Optional[str] = None,
    role: str = "coder",
    temperature: float = 0.2,
    workspace: Optional[Path] = None,
    transport: Optional[httpx.AsyncBaseTransport] = None,
    home: Optional[Path] = None,
) -> AsyncIterator[Dict[str, Any]]:
    """Stream tokens uniformly across Ollama, LM Studio, custom local OpenAI-compat, and cloud APIs."""
    primary = resolve_model_spec(model_spec=model_spec, role=role, workspace=workspace, home=home)
    if primary["requires_key"] and not primary["api_key"]:
        yield {"error": f"No API key configured for '{primary['provider']}'. Run `archon models set-key {primary['provider']}`."}
        return

    candidates = _build_failover_candidates(primary, workspace=workspace, home=home)
    last_error = "Request failed"

    for cand_idx, target in enumerate(candidates):
        kind = target["kind"]
        provider = target["provider"]
        model = target["model"]
        base_url = target["base_url"]
        api_key = target["api_key"]
        has_next = cand_idx < len(candidates) - 1

        max_tries = 2 if kind in ("groq", "omnikey") else 1
        for attempt_idx in range(max_tries):
            emitted_any = False
            retry_wait: Optional[float] = None
            should_failover = False

            # Trace the streaming LLM call with LangSmith
            with trace_llm_call(provider, model, role) as rt:
                try:
                    async with httpx.AsyncClient(transport=transport, timeout=None) as client:
                        if kind == "ollama":
                            async with client.stream(
                                "POST",
                                f"{base_url}/api/chat",
                                json={
                                    "model": model,
                                    "messages": messages,
                                    "stream": True,
                                    "options": {"temperature": temperature},
                                },
                            ) as response:
                                if response.status_code != 200:
                                    err = (await response.aread()).decode("utf-8", errors="replace")
                                    yield {"error": _extract_error(err, response.status_code)}
                                    return
                                async for line in response.aiter_lines():
                                    if not line.strip():
                                        continue
                                    try:
                                        chunk = json.loads(line)
                                        tok = (chunk.get("message") or {}).get("content", "")
                                        if tok:
                                            emitted_any = True
                                            yield {"token": tok}
                                        if chunk.get("done"):
                                            u = _normalize_usage(chunk.get("prompt_eval_count"), chunk.get("eval_count"))
                                            if rt and u["total_tokens"]:
                                                update_llm_tokens(rt, u["prompt_tokens"], u["completion_tokens"], model=model, provider=provider)
                                            yield {"done": True}
                                            return
                                    except json.JSONDecodeError:
                                        continue
                                yield {"done": True}
                                return

                        if kind in ("openai_compat", "openai", "groq", "openrouter", "freellmapi"):
                            endpoint_map = {
                                "openai": "https://api.openai.com/v1/chat/completions",
                                "groq": "https://api.groq.com/openai/v1/chat/completions",
                                "openrouter": f"{base_url or 'https://openrouter.ai/api/v1'}/chat/completions",
                                "freellmapi": f"{base_url}/chat/completions",
                                "openai_compat": f"{base_url}/chat/completions",
                            }
                            endpoint = endpoint_map[kind]
                            headers = {"Content-Type": "application/json"}
                            if api_key:
                                headers["Authorization"] = f"Bearer {api_key}"
                            chat_payload: Dict[str, Any] = {
                                "model": model,
                                "messages": messages,
                                "stream": True,
                                "temperature": temperature,
                            }
                            if kind in ("openai", "groq"):
                                chat_payload["stream_options"] = {"include_usage": True}
                            if kind == "groq" and "gpt-oss" in model.lower():
                                chat_payload["reasoning_effort"] = "low"
                            async with client.stream(
                                "POST",
                                endpoint,
                                headers=headers,
                                json=chat_payload,
                            ) as response:
                                if response.status_code != 200:
                                    err_bytes = await response.aread()
                                    err = err_bytes.decode("utf-8", errors="replace")
                                    last_error = _extract_error(err, response.status_code)
                                    if _is_retryable_status(response.status_code):
                                        wait_s = _parse_retry_after_seconds(response, default=2.0)
                                        if attempt_idx + 1 < max_tries and wait_s <= 6.0:
                                            retry_wait = wait_s
                                        elif has_next:
                                            should_failover = True
                                    elif response.status_code == 404 and has_next:
                                        should_failover = True
                                    if retry_wait is None and not should_failover:
                                        yield {"error": last_error}
                                        return
                                else:
                                    stream_usage = _normalize_usage()
                                    async for line in response.aiter_lines():
                                        if line.startswith("data: ") and line.strip() != "data: [DONE]":
                                            try:
                                                chunk = json.loads(line[6:])
                                                choices = chunk.get("choices") or []
                                                tok = (choices[0].get("delta", {}) if choices else {}).get("content", "")
                                                if tok:
                                                    emitted_any = True
                                                    yield {"token": tok}
                                                raw_u = chunk.get("usage")
                                                if isinstance(raw_u, dict):
                                                    stream_usage = _normalize_usage(
                                                        raw_u.get("prompt_tokens"),
                                                        raw_u.get("completion_tokens"),
                                                        raw_u.get("total_tokens"),
                                                    )
                                            except (json.JSONDecodeError, IndexError):
                                                continue
                                    if rt and stream_usage["total_tokens"]:
                                        update_llm_tokens(rt, stream_usage["prompt_tokens"], stream_usage["completion_tokens"], model=model, provider=provider)
                                    yield {"done": True}
                                    return

                        if kind == "anthropic":
                            system_text = "\n\n".join(m["content"] for m in messages if m.get("role") == "system").strip()
                            chat_msgs = [m for m in messages if m.get("role") != "system"]
                            payload: Dict[str, Any] = {
                                "model": model,
                                "max_tokens": 8192,
                                "messages": chat_msgs,
                                "stream": True,
                                "temperature": temperature,
                            }
                            if system_text:
                                payload["system"] = system_text
                            async with client.stream(
                                "POST",
                                "https://api.anthropic.com/v1/messages",
                                headers={
                                    "x-api-key": api_key,
                                    "anthropic-version": "2023-06-01",
                                    "Content-Type": "application/json",
                                },
                                json=payload,
                            ) as response:
                                if response.status_code != 200:
                                    err = (await response.aread()).decode("utf-8", errors="replace")
                                    yield {"error": _extract_error(err, response.status_code)}
                                    return
                                ant_in, ant_out = 0, 0
                                async for line in response.aiter_lines():
                                    if line.startswith("data: "):
                                        try:
                                            chunk = json.loads(line[6:])
                                            ctype = chunk.get("type")
                                            if ctype == "message_start":
                                                u = (chunk.get("message") or {}).get("usage") or {}
                                                ant_in = int(u.get("input_tokens") or ant_in)
                                            elif ctype == "message_delta":
                                                u = chunk.get("usage") or {}
                                                ant_out = int(u.get("output_tokens") or ant_out)
                                            elif ctype == "content_block_delta":
                                                tok = (chunk.get("delta") or {}).get("text", "")
                                                if tok:
                                                    emitted_any = True
                                                    yield {"token": tok}
                                        except json.JSONDecodeError:
                                            continue
                                if rt and (ant_in or ant_out):
                                    update_llm_tokens(rt, ant_in, ant_out, model=model, provider=provider)
                                yield {"done": True}
                                return

                        if kind in ("gemini", "omnikey"):
                            system_text = "\n\n".join(m["content"] for m in messages if m.get("role") == "system").strip()
                            chat_msgs = [m for m in messages if m.get("role") != "system"]
                            contents = [
                                {
                                    "role": "user" if m.get("role") == "user" else "model",
                                    "parts": [{"text": m.get("content", "")}],
                                }
                                for m in chat_msgs
                            ] or [{"role": "user", "parts": [{"text": "Hello"}]}]
                            gem_payload: Dict[str, Any] = {
                                "contents": contents,
                                "generationConfig": {"temperature": temperature},
                            }
                            if system_text:
                                gem_payload["systemInstruction"] = {"parts": [{"text": system_text}]}

                            if kind == "omnikey":
                                ok_base = base_url or "https://omnikey-ai-unified-key-manager.onrender.com/v1beta"
                                endpoint = f"{ok_base}/models/{model}:streamGenerateContent?alt=sse&key={api_key}"
                            else:
                                endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:streamGenerateContent?alt=sse"
                            async with client.stream(
                                "POST",
                                endpoint,
                                headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
                                json=gem_payload,
                            ) as response:
                                if response.status_code != 200:
                                    err_bytes = await response.aread()
                                    err = err_bytes.decode("utf-8", errors="replace")
                                    last_error = _extract_error(err, response.status_code)
                                    if _is_retryable_status(response.status_code):
                                        wait_s = _parse_retry_after_seconds(response, default=2.0)
                                        if attempt_idx + 1 < max_tries and wait_s <= 6.0:
                                            retry_wait = wait_s
                                        elif has_next:
                                            should_failover = True
                                    elif response.status_code == 404 and has_next:
                                        should_failover = True
                                    if retry_wait is None and not should_failover:
                                        yield {"error": last_error}
                                        return
                                else:
                                    gem_usage = _normalize_usage()
                                    async for line in response.aiter_lines():
                                        if line.startswith("data: "):
                                            try:
                                                chunk = json.loads(line[6:])
                                                cands = chunk.get("candidates") or []
                                                if cands:
                                                    for part in (cands[0].get("content") or {}).get("parts") or []:
                                                        tok = part.get("text", "")
                                                        if tok:
                                                            emitted_any = True
                                                            yield {"token": tok}
                                                um = chunk.get("usageMetadata")
                                                if isinstance(um, dict):
                                                    gem_usage = _normalize_usage(
                                                        um.get("promptTokenCount"),
                                                        um.get("candidatesTokenCount"),
                                                        um.get("totalTokenCount"),
                                                    )
                                            except (json.JSONDecodeError, IndexError):
                                                continue
                                    if rt and gem_usage["total_tokens"]:
                                        update_llm_tokens(rt, gem_usage["prompt_tokens"], gem_usage["completion_tokens"], model=model, provider=provider)
                                    yield {"done": True}
                                    return
                except Exception as exc:
                    last_error = f"{provider} error: {exc}"
                    if not emitted_any and has_next:
                        should_failover = True
                    else:
                        yield {"error": last_error}
                        return

            if retry_wait is not None:
                await asyncio.sleep(retry_wait)
                continue
            if should_failover:
                break

    yield {"error": last_error}


def _flatten_tool_messages_for_text(messages: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """Convert tool_calls/tool messages into plain user/assistant turns for models without native tool support."""
    out: List[Dict[str, str]] = []
    for msg in messages:
        role = str(msg.get("role") or "user")
        content = str(msg.get("content") or "")
        if role == "assistant":
            calls = msg.get("tool_calls") or []
            if calls:
                summary = "\n".join(
                    f"[Tool call: {(c.get('function') or {}).get('name', c.get('name', 'tool'))} "
                    f"{(c.get('function') or {}).get('arguments', c.get('arguments', '{}'))}]"
                    for c in calls
                )
                content = f"{content}\n{summary}".strip()
            if content:
                out.append({"role": "assistant", "content": content})
        elif role == "tool":
            name = msg.get("name") or "tool"
            out.append({"role": "user", "content": f"Tool result ({name}):\n{content}"})
        else:
            out.append({"role": role if role in ("system", "user", "assistant") else "user", "content": content})
    return out


def _normalize_tool_calls_openai(raw_calls: Any, offset: int = 0) -> List[Dict[str, Any]]:
    calls: List[Dict[str, Any]] = []
    for idx, item in enumerate(raw_calls or []):
        if not isinstance(item, dict):
            continue
        fn = item.get("function") if isinstance(item.get("function"), dict) else item
        name = str(fn.get("name") or "").strip()
        if not name:
            continue
        raw_args = fn.get("arguments")
        if isinstance(raw_args, dict):
            args = raw_args
        elif isinstance(raw_args, str) and raw_args.strip():
            try:
                parsed = json.loads(raw_args)
                args = parsed if isinstance(parsed, dict) else {"raw": raw_args}
            except json.JSONDecodeError:
                args = {"raw": raw_args}
        else:
            args = {}
        calls.append({
            "id": str(item.get("id") or f"call_{offset + idx + 1}"),
            "name": name,
            "arguments": args,
        })
    return calls


async def complete_agent_step(
    messages: List[Dict[str, Any]],
    tools: Optional[List[Dict[str, Any]]] = None,
    model_spec: Optional[str] = None,
    role: str = "coder",
    temperature: float = 0.2,
    workspace: Optional[Path] = None,
    transport: Optional[httpx.AsyncBaseTransport] = None,
    home: Optional[Path] = None,
    allow_native_tools: bool = True,
) -> Dict[str, Any]:
    """Run one single non-streaming agent turn with automatic fallback from native tools to plain text/XML."""
    primary = resolve_model_spec(model_spec=model_spec, role=role, workspace=workspace, home=home)
    if primary["requires_key"] and not primary["api_key"]:
        return {
            "content": "",
            "tool_calls": [],
            "used_native_tools": False,
            "error": f"No API key configured for '{primary['provider']}'. Run `archon models set-key {primary['provider']}`.",
        }

    candidates = _build_failover_candidates(primary, workspace=workspace, home=home)

    async def _attempt(target: Dict[str, Any], native: bool) -> Tuple[int, Dict[str, Any], Optional[float]]:
        kind = target["kind"]
        provider = target["provider"]
        model = target["model"]
        base_url = target["base_url"]
        api_key = target["api_key"]
        req_msgs = list(messages) if native else _flatten_tool_messages_for_text(messages)
        async with httpx.AsyncClient(transport=transport, timeout=120.0) as client:
            if kind == "ollama":
                payload: Dict[str, Any] = {
                    "model": model,
                    "messages": req_msgs,
                    "stream": False,
                    "options": {"temperature": temperature},
                }
                if native and tools:
                    payload["tools"] = tools
                resp = await client.post(f"{base_url}/api/chat", json=payload)
                if resp.status_code != 200:
                    return resp.status_code, {"error": _extract_error(resp.text, resp.status_code)}, None
                data = resp.json()
                msg_obj = data.get("message") or {}
                calls = _normalize_tool_calls_openai(msg_obj.get("tool_calls")) if native else []
                usage = _normalize_usage(data.get("prompt_eval_count"), data.get("eval_count"))
                return 200, {
                    "content": str(msg_obj.get("content") or ""),
                    "tool_calls": calls,
                    "used_native_tools": native,
                    "usage": usage,
                    "provider": provider,
                    "model": model,
                    "error": None,
                }, None

            if kind in ("openai_compat", "openai", "groq", "openrouter", "freellmapi"):
                endpoint_map = {
                    "openai": "https://api.openai.com/v1/chat/completions",
                    "groq": "https://api.groq.com/openai/v1/chat/completions",
                    "openrouter": f"{base_url or 'https://openrouter.ai/api/v1'}/chat/completions",
                    "freellmapi": f"{base_url}/chat/completions",
                    "openai_compat": f"{base_url}/chat/completions",
                }
                endpoint = endpoint_map[kind]
                headers = {"Content-Type": "application/json"}
                if api_key:
                    headers["Authorization"] = f"Bearer {api_key}"
                payload = {
                    "model": model,
                    "messages": req_msgs,
                    "stream": False,
                    "temperature": temperature,
                }
                if kind == "groq" and "gpt-oss" in model.lower():
                    payload["reasoning_effort"] = "low"
                if native and tools:
                    payload["tools"] = tools
                    payload["tool_choice"] = "auto"
                resp = await client.post(endpoint, headers=headers, json=payload)
                if resp.status_code != 200:
                    wait_s = _parse_retry_after_seconds(resp, default=2.0) if _is_retryable_status(resp.status_code) else None
                    return resp.status_code, {"error": _extract_error(resp.text, resp.status_code)}, wait_s
                raw_data = resp.json()
                choices = raw_data.get("choices") or []
                msg_obj = (choices[0].get("message") or {}) if choices else {}
                calls = _normalize_tool_calls_openai(msg_obj.get("tool_calls")) if native else []
                raw_usage = raw_data.get("usage") or {}
                usage = _normalize_usage(
                    raw_usage.get("prompt_tokens"),
                    raw_usage.get("completion_tokens"),
                    raw_usage.get("total_tokens"),
                )
                return 200, {
                    "content": str(msg_obj.get("content") or ""),
                    "tool_calls": calls,
                    "used_native_tools": native,
                    "usage": usage,
                    "provider": provider,
                    "model": model,
                    "error": None,
                }, None

            if kind == "anthropic":
                sys_text = "\n\n".join(str(m.get("content") or "") for m in req_msgs if m.get("role") == "system").strip()
                ant_msgs: List[Dict[str, Any]] = []
                for m in req_msgs:
                    r = m.get("role")
                    if r == "system":
                        continue
                    if native and r == "assistant" and m.get("tool_calls"):
                        blocks: List[Dict[str, Any]] = []
                        if m.get("content"):
                            blocks.append({"type": "text", "text": str(m["content"])})
                        for tc in m.get("tool_calls") or []:
                            fn = tc.get("function") or {}
                            raw_a = fn.get("arguments") or "{}"
                            try:
                                inp = raw_a if isinstance(raw_a, dict) else json.loads(raw_a)
                            except Exception:
                                inp = {}
                            blocks.append({
                                "type": "tool_use",
                                "id": str(tc.get("id") or "call_1"),
                                "name": str(fn.get("name") or ""),
                                "input": inp,
                            })
                        ant_msgs.append({"role": "assistant", "content": blocks})
                    elif native and r == "tool":
                        ant_msgs.append({
                            "role": "user",
                            "content": [{
                                "type": "tool_result",
                                "tool_use_id": str(m.get("tool_call_id") or "call_1"),
                                "content": str(m.get("content") or ""),
                            }],
                        })
                    else:
                        ant_msgs.append({
                            "role": "assistant" if r == "assistant" else "user",
                            "content": str(m.get("content") or ""),
                        })
                payload = {
                    "model": model,
                    "max_tokens": 8192,
                    "messages": ant_msgs,
                    "temperature": temperature,
                }
                if sys_text:
                    payload["system"] = sys_text
                if native and tools:
                    payload["tools"] = [
                        {
                            "name": t["function"]["name"],
                            "description": t["function"].get("description", ""),
                            "input_schema": t["function"].get("parameters", {"type": "object", "properties": {}}),
                        }
                        for t in tools
                        if isinstance(t, dict) and isinstance(t.get("function"), dict)
                    ]
                resp = await client.post(
                    "https://api.anthropic.com/v1/messages",
                    headers={
                        "x-api-key": api_key,
                        "anthropic-version": "2023-06-01",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
                if resp.status_code != 200:
                    return resp.status_code, {"error": _extract_error(resp.text, resp.status_code)}, None
                data = resp.json()
                text_parts: List[str] = []
                calls: List[Dict[str, Any]] = []
                for blk in data.get("content") or []:
                    if not isinstance(blk, dict):
                        continue
                    if blk.get("type") == "text":
                        text_parts.append(str(blk.get("text") or ""))
                    elif native and blk.get("type") == "tool_use":
                        calls.append({
                            "id": str(blk.get("id") or f"call_{len(calls) + 1}"),
                            "name": str(blk.get("name") or ""),
                            "arguments": blk.get("input") if isinstance(blk.get("input"), dict) else {},
                        })
                raw_usage = data.get("usage") or {}
                usage = _normalize_usage(raw_usage.get("input_tokens"), raw_usage.get("output_tokens"))
                return 200, {
                    "content": "\n".join(text_parts),
                    "tool_calls": calls,
                    "used_native_tools": native,
                    "usage": usage,
                    "provider": provider,
                    "model": model,
                    "error": None,
                }, None

            # Gemini / OmniKey
            sys_text = "\n\n".join(str(m.get("content") or "") for m in req_msgs if m.get("role") == "system").strip()
            gem_contents: List[Dict[str, Any]] = []
            for m in req_msgs:
                r = m.get("role")
                if r == "system":
                    continue
                if native and r == "assistant" and m.get("tool_calls"):
                    parts: List[Dict[str, Any]] = []
                    if m.get("content"):
                        parts.append({"text": str(m["content"])})
                    for tc in m.get("tool_calls") or []:
                        fn = tc.get("function") or {}
                        raw_a = fn.get("arguments") or "{}"
                        try:
                            args_obj = raw_a if isinstance(raw_a, dict) else json.loads(raw_a)
                        except Exception:
                            args_obj = {}
                        parts.append({"functionCall": {"name": str(fn.get("name") or ""), "args": args_obj}})
                    gem_contents.append({"role": "model", "parts": parts})
                elif native and r == "tool":
                    gem_contents.append({
                        "role": "user",
                        "parts": [{
                            "functionResponse": {
                                "name": str(m.get("name") or "tool"),
                                "response": {"output": str(m.get("content") or "")},
                            }
                        }],
                    })
                else:
                    gem_contents.append({
                        "role": "model" if r == "assistant" else "user",
                        "parts": [{"text": str(m.get("content") or "")}],
                    })
            if not gem_contents:
                gem_contents = [{"role": "user", "parts": [{"text": "Hello"}]}]
            gem_payload: Dict[str, Any] = {
                "contents": gem_contents,
                "generationConfig": {"temperature": temperature},
            }
            if sys_text:
                gem_payload["systemInstruction"] = {"parts": [{"text": sys_text}]}
            if native and tools:
                gem_payload["tools"] = [{
                    "functionDeclarations": [
                        {
                            "name": t["function"]["name"],
                            "description": t["function"].get("description", ""),
                            "parameters": t["function"].get("parameters", {"type": "object", "properties": {}}),
                        }
                        for t in tools
                        if isinstance(t, dict) and isinstance(t.get("function"), dict)
                    ]
                }]

            if kind == "omnikey":
                ok_base = base_url or "https://omnikey-ai-unified-key-manager.onrender.com/v1beta"
                endpoint = f"{ok_base}/models/{model}:generateContent?key={api_key}"
            else:
                endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            resp = await client.post(
                endpoint,
                headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
                json=gem_payload,
            )
            if resp.status_code != 200:
                wait_s = _parse_retry_after_seconds(resp, default=2.0) if _is_retryable_status(resp.status_code) else None
                return resp.status_code, {"error": _extract_error(resp.text, resp.status_code)}, wait_s
            data = resp.json()
            cands = data.get("candidates") or []
            text_parts = []
            calls = []
            if cands:
                for part in (cands[0].get("content") or {}).get("parts") or []:
                    if not isinstance(part, dict):
                        continue
                    if part.get("text"):
                        text_parts.append(str(part["text"]))
                    elif native and isinstance(part.get("functionCall"), dict):
                        fc = part["functionCall"]
                        calls.append({
                            "id": f"call_{len(calls) + 1}",
                            "name": str(fc.get("name") or ""),
                            "arguments": fc.get("args") if isinstance(fc.get("args"), dict) else {},
                        })
            um = data.get("usageMetadata") or {}
            usage = _normalize_usage(
                um.get("promptTokenCount"),
                um.get("candidatesTokenCount"),
                um.get("totalTokenCount"),
            )
            return 200, {
                "content": "\n".join(text_parts),
                "tool_calls": calls,
                "used_native_tools": native,
                "usage": usage,
                "provider": provider,
                "model": model,
                "error": None,
            }, None

    last_error = "Request failed"
    last_provider = primary["provider"]
    last_model = primary["model"]
    last_native = bool(allow_native_tools and tools)

    try:
        for cand_idx, target in enumerate(candidates):
            provider = target["provider"]
            model = target["model"]
            kind = target["kind"]
            base_url = target["base_url"]
            model_key = f"{kind}:{provider}:{base_url}:{model}"
            use_native = bool(allow_native_tools and tools and model_key not in _NO_NATIVE_TOOLS_MODELS)
            has_next = cand_idx < len(candidates) - 1
            last_provider, last_model, last_native = provider, model, use_native

            max_tries = 2 if kind in ("groq", "omnikey") else 1
            for attempt_idx in range(max_tries):
                # Trace the LLM call with LangSmith
                with trace_llm_call(provider, model, role) as rt:
                    t_call = time.perf_counter()
                    status, res, wait_s = await _attempt(target, use_native)
                    if status in (400, 404, 422, 501) and use_native:
                        _NO_NATIVE_TOOLS_MODELS.add(model_key)
                        t_retry = time.perf_counter()
                        status2, res2, wait_s2 = await _attempt(target, False)
                        if status2 == 200 and isinstance(res2, dict):
                            res2["latency_ms"] = int((time.perf_counter() - t_retry) * 1000)
                            usage = res2.get("usage") or res2.get("token_usage")
                            if rt and usage:
                                update_llm_tokens(
                                    rt,
                                    usage.get("prompt_tokens", 0),
                                    usage.get("completion_tokens", 0),
                                    model=model,
                                    provider=provider,
                                )
                            return res2
                        status, res, wait_s = status2, res2, wait_s2
                        use_native = False
                        last_native = False

                    if status == 200 and isinstance(res, dict):
                        res["latency_ms"] = int((time.perf_counter() - t_call) * 1000)
                        usage = res.get("usage") or res.get("token_usage")
                        if rt and usage:
                            update_llm_tokens(
                                rt,
                                usage.get("prompt_tokens", 0),
                                usage.get("completion_tokens", 0),
                                model=model,
                                provider=provider,
                            )
                        return res

                    last_error = res.get("error") or f"HTTP {status}"
                    if _is_retryable_status(status):
                        if attempt_idx + 1 < max_tries and wait_s is not None and wait_s <= 6.0:
                            await asyncio.sleep(wait_s)
                            continue
                        if has_next:
                            break
                    elif status == 404 and has_next:
                        break
                    return {
                        "content": "",
                        "tool_calls": [],
                        "used_native_tools": use_native,
                        "provider": provider,
                        "model": model,
                        "latency_ms": int((time.perf_counter() - t_call) * 1000),
                        "error": last_error,
                    }

        return {
            "content": "",
            "tool_calls": [],
            "used_native_tools": last_native,
            "provider": last_provider,
            "model": last_model,
            "error": last_error,
        }
    except Exception as exc:
        return {"content": "", "tool_calls": [], "used_native_tools": last_native, "error": f"{last_provider} error: {exc}"}
