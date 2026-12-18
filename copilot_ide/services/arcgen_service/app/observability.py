"""Observability, Token Ledger, and LangSmith Tracing for ArcGen Service.

Self-contained so the ArcGen microservice and native `archon ui` work independently
without importing `conformance/`.
- Normalizes token usage from Groq/OpenAI-compat, Gemini/OmniKey, Ollama, and Google ADK.
- Accumulates thread-safe per-step and per-model telemetry inside an active `RunLedger`.
- Emits hierarchical LangSmith `RunTree` spans (`arcgen.<mode>` -> stage chains -> `llm` spans)
  with native `usage_metadata`, latency timings, and shareable UI run URLs.
"""
from __future__ import annotations

import contextvars
import logging
import os
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

logger = logging.getLogger(__name__)

_ENV_LOADED = False
_LS_CLIENT = None
_LS_ENABLED = False

_CURRENT_RUN_TREE: contextvars.ContextVar[Optional[Any]] = contextvars.ContextVar(
    "arcgen_current_run_tree", default=None
)
_ACTIVE_LEDGER: contextvars.ContextVar[Optional["RunLedger"]] = contextvars.ContextVar(
    "arcgen_active_ledger", default=None
)


def _truthy(val: Optional[str]) -> bool:
    return (val or "").strip().lower() in ("true", "1", "yes", "on")


def _load_dotenv_once() -> None:
    global _ENV_LOADED
    if _ENV_LOADED:
        return
    _ENV_LOADED = True
    if "PYTEST_CURRENT_TEST" in os.environ:
        return
    try:
        from dotenv import dotenv_values

        app_root = Path(__file__).resolve().parent.parent  # .../arcgen_service
        for env_file in (
            app_root.parent.parent.parent / ".env",  # repo root .env
            app_root.parent.parent / ".env",         # copilot_ide/.env
            app_root / ".env",
        ):
            if env_file.is_file():
                vals = dotenv_values(env_file)
                for k, v in vals.items():
                    if k and v and k.startswith(("LANGSMITH_", "LANGCHAIN_")):
                        os.environ.setdefault(k, v)
    except Exception:
        pass


def ensure_langsmith_env() -> bool:
    """Ensure LangSmith env vars are loaded and mirrored to LANGCHAIN_* if configured."""
    _load_dotenv_once()
    api_key = (os.getenv("LANGSMITH_API_KEY") or os.getenv("LANGCHAIN_API_KEY") or "").strip()
    project = (os.getenv("LANGSMITH_PROJECT") or os.getenv("LANGCHAIN_PROJECT") or "archon").strip() or "archon"
    tracing = (
        os.getenv("LANGSMITH_TRACING_V2")
        or os.getenv("LANGSMITH_TRACING")
        or os.getenv("LANGCHAIN_TRACING_V2")
        or os.getenv("LANGCHAIN_TRACING")
        or ""
    )
    enabled = bool(api_key and _truthy(tracing))
    if enabled:
        os.environ.setdefault("LANGSMITH_API_KEY", api_key)
        os.environ.setdefault("LANGCHAIN_API_KEY", api_key)
        os.environ.setdefault("LANGSMITH_TRACING_V2", "true")
        os.environ.setdefault("LANGCHAIN_TRACING_V2", "true")
        os.environ.setdefault("LANGSMITH_PROJECT", project)
        os.environ.setdefault("LANGCHAIN_PROJECT", project)
    return enabled


def _init_langsmith() -> bool:
    global _LS_CLIENT, _LS_ENABLED
    if "PYTEST_CURRENT_TEST" in os.environ:
        return bool(_LS_ENABLED and _LS_CLIENT is not None)
    if not ensure_langsmith_env():
        _LS_CLIENT = None
        _LS_ENABLED = False
        return False
    if _LS_ENABLED and _LS_CLIENT is not None:
        return True
    api_key = (os.getenv("LANGSMITH_API_KEY") or os.getenv("LANGCHAIN_API_KEY") or "").strip()
    try:
        from langsmith import Client
        import langsmith.run_trees  # noqa: F401

        _LS_CLIENT = Client(api_key=api_key)
        _LS_ENABLED = True
        return True
    except Exception:
        _LS_CLIENT = None
        _LS_ENABLED = False
        return False


def get_langsmith_status() -> Dict[str, Any]:
    """Return secret-free LangSmith connectivity/config state."""
    enabled = _init_langsmith()
    project = (os.getenv("LANGSMITH_PROJECT") or os.getenv("LANGCHAIN_PROJECT") or "archon").strip() or "archon"
    return {"enabled": enabled, "project": project}


def get_run_url(run_tree: Optional[Any]) -> Optional[str]:
    if run_tree is None:
        return None
    try:
        url = run_tree.get_url()
        return str(url) if url else None
    except Exception:
        return None


def make_usage(
    input_tokens: Any = 0,
    output_tokens: Any = 0,
    total_tokens: Any = None,
    reasoning_tokens: Any = 0,
    cached_tokens: Any = 0,
) -> Dict[str, int]:
    """Build a normalized integer token-usage dict."""
    def _int(v: Any) -> int:
        try:
            return max(0, int(v or 0))
        except (TypeError, ValueError):
            return 0

    inp = _int(input_tokens)
    out = _int(output_tokens)
    tot = _int(total_tokens) if total_tokens is not None else (inp + out)
    if tot == 0 and (inp or out):
        tot = inp + out
    return {
        "input_tokens": inp,
        "output_tokens": out,
        "total_tokens": tot,
        "reasoning_tokens": _int(reasoning_tokens),
        "cached_tokens": _int(cached_tokens),
    }


def extract_openai_usage(resp_data: Any) -> Dict[str, int]:
    """Extract usage from Groq / OpenAI-compatible chat completion JSON."""
    if not isinstance(resp_data, dict):
        return make_usage()
    usage = resp_data.get("usage")
    if not isinstance(usage, dict):
        return make_usage()
    out_details = usage.get("completion_tokens_details") or {}
    in_details = usage.get("prompt_tokens_details") or {}
    return make_usage(
        input_tokens=usage.get("prompt_tokens", usage.get("input_tokens", 0)),
        output_tokens=usage.get("completion_tokens", usage.get("output_tokens", 0)),
        total_tokens=usage.get("total_tokens"),
        reasoning_tokens=out_details.get("reasoning_tokens", 0) if isinstance(out_details, dict) else 0,
        cached_tokens=in_details.get("cached_tokens", 0) if isinstance(in_details, dict) else 0,
    )


def extract_gemini_usage(resp_data: Any) -> Dict[str, int]:
    """Extract usage from Gemini / OmniKey `:generateContent` JSON."""
    if not isinstance(resp_data, dict):
        return make_usage()
    um = resp_data.get("usageMetadata") or resp_data.get("usage_metadata")
    if not isinstance(um, dict):
        return make_usage()
    return make_usage(
        input_tokens=um.get("promptTokenCount", um.get("prompt_token_count", 0)),
        output_tokens=um.get("candidatesTokenCount", um.get("candidates_token_count", 0)),
        total_tokens=um.get("totalTokenCount", um.get("total_token_count")),
        reasoning_tokens=um.get("thoughtsTokenCount", um.get("thoughts_token_count", 0)),
        cached_tokens=um.get("cachedContentTokenCount", um.get("cached_content_token_count", 0)),
    )


def extract_ollama_usage(resp_data: Any) -> Dict[str, int]:
    """Extract usage from Ollama SDK dict/object or `/api/chat` REST JSON."""
    if resp_data is None:
        return make_usage()
    if isinstance(resp_data, dict):
        inp = resp_data.get("prompt_eval_count", 0)
        out = resp_data.get("eval_count", 0)
    else:
        inp = getattr(resp_data, "prompt_eval_count", 0)
        out = getattr(resp_data, "eval_count", 0)
    return make_usage(input_tokens=inp, output_tokens=out)


def extract_adk_usage(usage_meta: Any) -> Dict[str, int]:
    """Extract usage from Google ADK / google.genai GenerateContentResponseUsageMetadata."""
    if usage_meta is None:
        return make_usage()
    if isinstance(usage_meta, dict):
        return make_usage(
            input_tokens=usage_meta.get("prompt_token_count", usage_meta.get("input_tokens", 0)),
            output_tokens=usage_meta.get("candidates_token_count", usage_meta.get("output_tokens", 0)),
            total_tokens=usage_meta.get("total_token_count", usage_meta.get("total_tokens")),
            reasoning_tokens=usage_meta.get("thoughts_token_count", 0),
            cached_tokens=usage_meta.get("cached_content_token_count", 0),
        )
    return make_usage(
        input_tokens=getattr(usage_meta, "prompt_token_count", 0) or getattr(usage_meta, "input_tokens", 0),
        output_tokens=getattr(usage_meta, "candidates_token_count", 0) or getattr(usage_meta, "output_tokens", 0),
        total_tokens=getattr(usage_meta, "total_token_count", None) or getattr(usage_meta, "total_tokens", None),
        reasoning_tokens=getattr(usage_meta, "thoughts_token_count", 0),
        cached_tokens=getattr(usage_meta, "cached_content_token_count", 0),
    )


class RunLedger:
    """Thread-safe per-job accumulator for LLM calls, tokens, durations, and pipeline steps."""

    def __init__(
        self,
        job_id: str = "",
        mode: str = "jury",
        emit_fn: Optional[Any] = None,
    ) -> None:
        self.job_id = job_id
        self.mode = mode
        self._emit_fn = emit_fn
        self.started_at = time.perf_counter()
        self._lock = threading.Lock()
        self.llm_calls: List[Dict[str, Any]] = []
        self.steps: List[Dict[str, Any]] = []
        self.langsmith: Dict[str, Any] = {
            **get_langsmith_status(),
            "trace_id": None,
            "url": None,
        }

    def emit_trace(
        self,
        channel: str,
        agent: str,
        hook: str,
        message: str,
        *,
        level: str = "info",
        agent_id: Optional[str] = None,
        status: Optional[str] = None,
        tool: Optional[Dict[str, Any]] = None,
        state: Optional[Dict[str, Any]] = None,
        tokens: Optional[Dict[str, int]] = None,
        duration_ms: Optional[int] = None,
        model: Optional[str] = None,
        provider: Optional[str] = None,
        attempts: Optional[int] = None,
        step_kind: Optional[str] = None,
        langsmith: Optional[Dict[str, Any]] = None,
    ) -> None:
        if self._emit_fn is None:
            return
        payload: Dict[str, Any] = {
            "type": "trace",
            "offset_ms": int((time.perf_counter() - self.started_at) * 1000),
            "channel": channel,
            "agent": agent,
            "hook": hook,
            "message": message,
            "level": level,
        }
        if agent_id:
            payload["agent_id"] = agent_id
        if status:
            payload["status"] = status
        if tool:
            payload["tool"] = tool
        if state:
            payload["state"] = state
        if tokens is not None:
            payload["tokens"] = tokens
        if duration_ms is not None:
            payload["duration_ms"] = int(duration_ms)
        if model:
            payload["model"] = model
        if provider:
            payload["provider"] = provider
        if attempts is not None:
            payload["attempts"] = int(attempts)
        if step_kind:
            payload["step_kind"] = step_kind
        if langsmith is not None:
            payload["langsmith"] = langsmith
        try:
            self._emit_fn(payload)
        except Exception:
            pass

    def mark_llm_cursor(self) -> int:
        with self._lock:
            return len(self.llm_calls)

    def record_llm_call(self, entry: Dict[str, Any]) -> None:
        with self._lock:
            self.llm_calls.append(dict(entry))

    def summarize_llm_since(self, cursor: int) -> Dict[str, Any]:
        with self._lock:
            slice_calls = self.llm_calls[cursor:]
        in_tok = sum(int(c.get("input_tokens") or 0) for c in slice_calls)
        out_tok = sum(int(c.get("output_tokens") or 0) for c in slice_calls)
        tot_tok = sum(int(c.get("total_tokens") or 0) for c in slice_calls)
        reas_tok = sum(int(c.get("reasoning_tokens") or 0) for c in slice_calls)
        cache_tok = sum(int(c.get("cached_tokens") or 0) for c in slice_calls)
        attempts = sum(int(c.get("attempts") or 1) for c in slice_calls)
        models = list(dict.fromkeys(str(c.get("model") or "") for c in slice_calls if c.get("model")))
        providers = list(dict.fromkeys(str(c.get("provider") or "") for c in slice_calls if c.get("provider")))
        failovers = [str(c["failover_from"]) for c in slice_calls if c.get("failover_from")]
        return {
            "calls": len(slice_calls),
            "attempts": attempts,
            "tokens": make_usage(in_tok, out_tok, tot_tok, reas_tok, cache_tok),
            "models": models,
            "model": models[-1] if models else "",
            "providers": providers,
            "provider": providers[-1] if providers else "",
            "failover_from": failovers[-1] if failovers else None,
        }

    def record_step(self, step_dict: Dict[str, Any]) -> None:
        with self._lock:
            idx = len(self.steps) + 1
            rec = {
                "id": step_dict.get("id") or f"step-{idx}",
                "step": step_dict.get("step") or "",
                "agent": step_dict.get("agent") or "",
                "channel": step_dict.get("channel") or "PHASE_B",
                "kind": step_dict.get("kind") or "deterministic",
                "provider": step_dict.get("provider") or "",
                "model": step_dict.get("model") or "",
                "input_tokens": int(step_dict.get("input_tokens") or 0),
                "output_tokens": int(step_dict.get("output_tokens") or 0),
                "total_tokens": int(step_dict.get("total_tokens") or 0),
                "reasoning_tokens": int(step_dict.get("reasoning_tokens") or 0),
                "cached_tokens": int(step_dict.get("cached_tokens") or 0),
                "duration_ms": int(step_dict.get("duration_ms") or 0),
                "attempts": int(step_dict.get("attempts") or 1),
                "status": step_dict.get("status") or "passed",
                "summary": step_dict.get("summary") or "",
                "offset_ms": int(step_dict.get("offset_ms") or ((time.perf_counter() - self.started_at) * 1000)),
            }
            self.steps.append(rec)

    def summary(self) -> Dict[str, Any]:
        with self._lock:
            calls = list(self.llm_calls)
            steps = list(self.steps)
        in_tok = sum(int(c.get("input_tokens") or 0) for c in calls)
        out_tok = sum(int(c.get("output_tokens") or 0) for c in calls)
        tot_tok = sum(int(c.get("total_tokens") or 0) for c in calls)
        reas_tok = sum(int(c.get("reasoning_tokens") or 0) for c in calls)
        cache_tok = sum(int(c.get("cached_tokens") or 0) for c in calls)
        by_model: Dict[str, Dict[str, Any]] = {}
        for c in calls:
            key = f"{c.get('provider') or 'llm'}:{c.get('model') or 'unknown'}"
            bucket = by_model.setdefault(
                key,
                {
                    "provider": c.get("provider") or "",
                    "model": c.get("model") or "",
                    "calls": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "total_tokens": 0,
                    "duration_ms": 0,
                },
            )
            bucket["calls"] += 1
            bucket["input_tokens"] += int(c.get("input_tokens") or 0)
            bucket["output_tokens"] += int(c.get("output_tokens") or 0)
            bucket["total_tokens"] += int(c.get("total_tokens") or 0)
            bucket["duration_ms"] += int(c.get("duration_ms") or 0)
        return {
            "job_id": self.job_id,
            "mode": self.mode,
            "total_input_tokens": in_tok,
            "total_output_tokens": out_tok,
            "total_tokens": tot_tok,
            "total_reasoning_tokens": reas_tok,
            "total_cached_tokens": cache_tok,
            "total_llm_calls": len(calls),
            "total_duration_ms": int((time.perf_counter() - self.started_at) * 1000),
            "by_model": by_model,
            "steps": steps,
            "langsmith": dict(self.langsmith),
        }


def get_active_ledger() -> Optional[RunLedger]:
    return _ACTIVE_LEDGER.get()


@contextmanager
def trace_arcgen_run(
    job_id: str,
    mode: str,
    inputs: Optional[Dict[str, Any]] = None,
    emit_fn: Optional[Any] = None,
) -> Iterator[RunLedger]:
    """Open an active RunLedger + root LangSmith RunTree for an ArcGen job."""
    ledger = RunLedger(job_id=job_id, mode=mode, emit_fn=emit_fn)
    ledger_tok = _ACTIVE_LEDGER.set(ledger)
    root_rt = None
    rt_tok = None

    if _init_langsmith():
        from langsmith.run_trees import RunTree

        project = ledger.langsmith.get("project") or "archon"
        try:
            root_rt = RunTree(
                name=f"arcgen.{mode}",
                run_type="chain",
                id=uuid.uuid4(),
                inputs={"job_id": job_id, "mode": mode, **(inputs or {})},
                project_name=project,
                client=_LS_CLIENT,
            )
            root_rt.post()
            ledger.langsmith["trace_id"] = str(root_rt.id)
            ledger.langsmith["url"] = get_run_url(root_rt)
            rt_tok = _CURRENT_RUN_TREE.set(root_rt)
        except Exception as exc:
            logger.debug("LangSmith root RunTree failed: %s", exc)
            root_rt = None

    err: Optional[str] = None
    try:
        yield ledger
    except Exception as exc:
        err = str(exc)
        raise
    finally:
        if rt_tok is not None:
            _CURRENT_RUN_TREE.reset(rt_tok)
        _ACTIVE_LEDGER.reset(ledger_tok)
        if root_rt is not None:
            summary = ledger.summary()
            try:
                if summary["total_tokens"]:
                    root_rt.set(
                        usage_metadata={
                            "input_tokens": summary["total_input_tokens"],
                            "output_tokens": summary["total_output_tokens"],
                            "total_tokens": summary["total_tokens"],
                        }
                    )
                root_rt.end(outputs=summary, error=err)
                root_rt.patch()
            except Exception as exc:
                logger.debug("LangSmith root RunTree finalize failed: %s", exc)


@contextmanager
def trace_step(
    name: str,
    run_type: str = "chain",
    inputs: Optional[Dict[str, Any]] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> Iterator[Optional[Any]]:
    """Open a nested LangSmith child RunTree for a pipeline step or jury sitting."""
    parent = _CURRENT_RUN_TREE.get()
    if parent is None:
        yield None
        return

    rt = None
    rt_tok = None
    try:
        rt = parent.create_child(
            name=name,
            run_type=run_type,
            run_id=uuid.uuid4(),
            inputs=inputs or {},
            extra={"metadata": metadata or {}} if metadata else {},
        )
        rt.post()
        rt_tok = _CURRENT_RUN_TREE.set(rt)
    except Exception:
        rt = None

    err: Optional[str] = None
    t0 = time.perf_counter()
    try:
        yield rt
    except Exception as exc:
        err = str(exc)
        raise
    finally:
        if rt_tok is not None:
            _CURRENT_RUN_TREE.reset(rt_tok)
        if rt is not None:
            try:
                rt.end(
                    outputs={
                        "duration_ms": int((time.perf_counter() - t0) * 1000),
                        **(rt.outputs or {}),
                    },
                    error=err,
                )
                rt.patch()
            except Exception:
                pass


def record_llm_span(
    *,
    name: str,
    provider: str,
    model: str,
    inputs: Optional[Dict[str, Any]] = None,
    outputs: Optional[Dict[str, Any]] = None,
    usage: Optional[Dict[str, int]] = None,
    duration_ms: int = 0,
    attempts: int = 1,
    failover_from: Optional[str] = None,
    error: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    emit_span: bool = True,
) -> None:
    """Record an LLM call into the active RunLedger and post a nested LangSmith LLM span."""
    norm_usage = make_usage(
        input_tokens=(usage or {}).get("input_tokens", 0),
        output_tokens=(usage or {}).get("output_tokens", 0),
        total_tokens=(usage or {}).get("total_tokens"),
        reasoning_tokens=(usage or {}).get("reasoning_tokens", 0),
        cached_tokens=(usage or {}).get("cached_tokens", 0),
    )
    ledger = _ACTIVE_LEDGER.get()
    if ledger is not None and emit_span:
        ledger.record_llm_call(
            {
                "step": name,
                "provider": provider,
                "model": model,
                **norm_usage,
                "duration_ms": int(duration_ms),
                "attempts": int(attempts),
                "failover_from": failover_from,
                "ok": error is None,
                "error": error,
            }
        )

    parent = _CURRENT_RUN_TREE.get()
    if not emit_span or parent is None:
        return

    try:
        end_dt = datetime.now(timezone.utc)
        start_dt = end_dt - timedelta(milliseconds=max(1, int(duration_ms)))
        meta_dict = {
            "ls_provider": provider,
            "ls_model_name": model,
            "attempts": attempts,
            **(metadata or {}),
        }
        if failover_from:
            meta_dict["failover_from"] = failover_from
        child = parent.create_child(
            name=name,
            run_type="llm",
            run_id=uuid.uuid4(),
            inputs=inputs or {"provider": provider, "model": model},
            start_time=start_dt,
            extra={"metadata": meta_dict, "token_usage": norm_usage},
        )
        if norm_usage["total_tokens"] or norm_usage["input_tokens"] or norm_usage["output_tokens"]:
            child.set(
                usage_metadata={
                    "input_tokens": norm_usage["input_tokens"],
                    "output_tokens": norm_usage["output_tokens"],
                    "total_tokens": norm_usage["total_tokens"],
                }
            )
        child.end(
            outputs={"duration_ms": int(duration_ms), "usage": norm_usage, **(outputs or {})},
            error=error,
            end_time=end_dt,
        )
        child.post()
    except Exception as exc:
        logger.debug("LangSmith LLM span failed: %s", exc)
