"""LangSmith Observability Wrapper for Archon.

Provides tracing for LLM calls, tool executions, agent turns, and conformance checks.
Supports parent-child run nesting via contextvars, structured token/usage metadata,
and mirrors LANGSMITH_* env vars into LANGCHAIN_* so LangChain and LangGraph trace
into the same project. Zero-overhead when LangSmith is not configured.
"""

from __future__ import annotations

import contextvars
import os
import time
import uuid
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, Optional

# Global state
_LANGSMITH_AVAILABLE = False
_LANGSMITH_CLIENT = None
_TRACING_ENABLED = False
_ENV_BOOTSTRAPPED = False
_CURRENT_RUN_TREE: contextvars.ContextVar[Optional[Any]] = contextvars.ContextVar(
    "archon_current_run_tree", default=None
)


def _truthy(val: Optional[str]) -> bool:
    return (val or "").strip().lower() in ("true", "1", "yes", "on")


def ensure_langsmith_env() -> bool:
    """Load LANGSMITH_* from root .env outside pytest and mirror LANGSMITH_* -> LANGCHAIN_*."""
    global _ENV_BOOTSTRAPPED
    if not _ENV_BOOTSTRAPPED:
        _ENV_BOOTSTRAPPED = True
        if "PYTEST_CURRENT_TEST" not in os.environ:
            try:
                from dotenv import dotenv_values

                repo_root = Path(__file__).resolve().parent.parent
                root_env = repo_root / ".env"
                if root_env.is_file():
                    vals = dotenv_values(root_env)
                    for k, v in vals.items():
                        if k and v and k.startswith(("LANGSMITH_", "LANGCHAIN_")):
                            os.environ.setdefault(k, v)
            except Exception:
                pass

    api_key = (os.getenv("LANGSMITH_API_KEY") or os.getenv("LANGCHAIN_API_KEY") or "").strip()
    project = (os.getenv("LANGSMITH_PROJECT") or os.getenv("LANGCHAIN_PROJECT") or "archon").strip() or "archon"
    tracing_raw = (
        os.getenv("LANGSMITH_TRACING_V2")
        or os.getenv("LANGSMITH_TRACING")
        or os.getenv("LANGCHAIN_TRACING_V2")
        or os.getenv("LANGCHAIN_TRACING")
        or ""
    )
    enabled = bool(api_key and _truthy(tracing_raw))

    if enabled:
        if not os.getenv("LANGCHAIN_API_KEY"):
            os.environ["LANGCHAIN_API_KEY"] = api_key
        if not os.getenv("LANGSMITH_API_KEY"):
            os.environ["LANGSMITH_API_KEY"] = api_key
        if not os.getenv("LANGCHAIN_TRACING_V2"):
            os.environ["LANGCHAIN_TRACING_V2"] = "true"
        if not os.getenv("LANGSMITH_TRACING_V2"):
            os.environ["LANGSMITH_TRACING_V2"] = "true"
        if not os.getenv("LANGCHAIN_PROJECT"):
            os.environ["LANGCHAIN_PROJECT"] = project
        if not os.getenv("LANGSMITH_PROJECT"):
            os.environ["LANGSMITH_PROJECT"] = project

    return enabled


def _init_langsmith() -> bool:
    """Initialize LangSmith client if configured. Returns True if tracing is active."""
    global _LANGSMITH_AVAILABLE, _LANGSMITH_CLIENT, _TRACING_ENABLED

    if "PYTEST_CURRENT_TEST" in os.environ:
        return bool(_TRACING_ENABLED and _LANGSMITH_CLIENT is not None)

    if not ensure_langsmith_env():
        _TRACING_ENABLED = False
        _LANGSMITH_CLIENT = None
        return False

    if _TRACING_ENABLED and _LANGSMITH_CLIENT is not None:
        return True

    api_key = (os.getenv("LANGSMITH_API_KEY") or os.getenv("LANGCHAIN_API_KEY") or "").strip()
    try:
        from langsmith import Client
        import langsmith.run_trees  # noqa: F401

        _LANGSMITH_CLIENT = Client(api_key=api_key)
        _TRACING_ENABLED = True
        _LANGSMITH_AVAILABLE = True
        return True
    except ImportError:
        _LANGSMITH_AVAILABLE = False
        _TRACING_ENABLED = False
        return False
    except Exception:
        _TRACING_ENABLED = False
        return False


def is_tracing_enabled() -> bool:
    """Check if LangSmith tracing is active."""
    return _init_langsmith()


def get_langsmith_status() -> Dict[str, Any]:
    """Return safe, secret-free LangSmith status metadata for UI & telemetry payloads."""
    enabled = _init_langsmith()
    project = (
        os.getenv("LANGSMITH_PROJECT") or os.getenv("LANGCHAIN_PROJECT") or "archon"
    ).strip() or "archon"
    return {"enabled": enabled, "project": project}


def get_run_url(run_tree: Optional[Any]) -> Optional[str]:
    """Safely return the shareable LangSmith UI URL for a RunTree, or None."""
    if run_tree is None:
        return None
    try:
        url = run_tree.get_url()
        return str(url) if url else None
    except Exception:
        return None


def _start_run_tree(
    name: str,
    run_type: str,
    inputs: Dict[str, Any],
    metadata: Optional[Dict[str, Any]] = None,
) -> Optional[Any]:
    """Create and post a RunTree nested under the current context RunTree if present."""
    if not _init_langsmith():
        return None

    from langsmith.run_trees import RunTree

    project = (
        os.getenv("LANGSMITH_PROJECT") or os.getenv("LANGCHAIN_PROJECT") or "archon"
    ).strip() or "archon"
    extra = dict(metadata or {})
    parent = _CURRENT_RUN_TREE.get()
    try:
        if parent is not None:
            rt = parent.create_child(
                name=name,
                run_type=run_type,
                run_id=uuid.uuid4(),
                inputs=inputs,
                extra=extra,
            )
        else:
            rt = RunTree(
                name=name,
                run_type=run_type,
                id=uuid.uuid4(),
                inputs=inputs,
                extra=extra,
                project_name=project,
                client=_LANGSMITH_CLIENT,
            )
        rt.post()
        return rt
    except Exception:
        return None


def _finish_run_tree(
    run_tree: Optional[Any],
    outputs: Dict[str, Any],
    error: Optional[str] = None,
) -> None:
    if run_tree is None:
        return
    try:
        run_tree.end(outputs=outputs, error=error)
        run_tree.patch()
    except Exception:
        pass


@contextmanager
def trace_llm_call(
    provider: str,
    model: str,
    role: str = "coder",
    metadata: Optional[Dict[str, Any]] = None,
) -> Iterator[Optional[Any]]:
    """Context manager to trace an LLM call with token usage and latency."""
    extra = {"metadata": {"ls_provider": provider, "ls_model_name": model, **(metadata or {})}}
    run_tree = _start_run_tree(
        name=f"llm.call.{provider}",
        run_type="llm",
        inputs={"provider": provider, "model": model, "role": role},
        metadata=extra,
    )
    if run_tree is None:
        yield None
        return

    token = _CURRENT_RUN_TREE.set(run_tree)
    start_time = time.perf_counter()
    error: Optional[str] = None

    try:
        yield run_tree
    except Exception as e:
        error = str(e)
        raise
    finally:
        _CURRENT_RUN_TREE.reset(token)
        latency_ms = int((time.perf_counter() - start_time) * 1000)
        recorded = (run_tree.extra or {}).get("token_usage") or {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
        }
        _finish_run_tree(
            run_tree,
            outputs={"latency_ms": latency_ms, "token_usage": recorded, "error": error},
            error=error,
        )


@contextmanager
def trace_tool_call(
    tool_name: str,
    args_summary: str = "",
    metadata: Optional[Dict[str, Any]] = None,
) -> Iterator[Optional[Any]]:
    """Context manager to trace a tool execution."""
    run_tree = _start_run_tree(
        name=f"agent.tool.{tool_name}",
        run_type="tool",
        inputs={"tool": tool_name, "args_summary": args_summary},
        metadata=metadata,
    )
    if run_tree is None:
        yield None
        return

    token = _CURRENT_RUN_TREE.set(run_tree)
    start_time = time.perf_counter()
    error: Optional[str] = None
    success = True

    try:
        yield run_tree
    except Exception as e:
        error = str(e)
        success = False
        raise
    finally:
        _CURRENT_RUN_TREE.reset(token)
        latency_ms = int((time.perf_counter() - start_time) * 1000)
        _finish_run_tree(
            run_tree,
            outputs={"latency_ms": latency_ms, "success": success, "error": error},
            error=error,
        )


@contextmanager
def trace_agent_turn(
    turn_id: str,
    model: str,
    role: str = "coder",
    permission_mode: str = "approval",
    metadata: Optional[Dict[str, Any]] = None,
) -> Iterator[Optional[Any]]:
    """Context manager to trace a complete agent turn (multiple steps)."""
    run_tree = _start_run_tree(
        name="agent.turn",
        run_type="chain",
        inputs={
            "turn_id": turn_id,
            "model": model,
            "role": role,
            "permission_mode": permission_mode,
        },
        metadata=metadata,
    )
    if run_tree is None:
        yield None
        return

    token = _CURRENT_RUN_TREE.set(run_tree)
    start_time = time.perf_counter()
    error: Optional[str] = None

    try:
        yield run_tree
    except Exception as e:
        error = str(e)
        raise
    finally:
        _CURRENT_RUN_TREE.reset(token)
        latency_ms = int((time.perf_counter() - start_time) * 1000)
        extra = run_tree.extra or {}
        _finish_run_tree(
            run_tree,
            outputs={
                "latency_ms": latency_ms,
                "step_count": int(extra.get("step_count") or 0),
                "token_usage": extra.get("token_usage"),
                "error": error,
            },
            error=error,
        )


@contextmanager
def trace_conformance_check(
    blueprint: str,
    target_path: str,
    metadata: Optional[Dict[str, Any]] = None,
) -> Iterator[Optional[Any]]:
    """Context manager to trace a conformance check."""
    run_tree = _start_run_tree(
        name="conformance.check",
        run_type="tool",
        inputs={"blueprint": blueprint, "target_path": target_path},
        metadata=metadata,
    )
    if run_tree is None:
        yield None
        return

    token = _CURRENT_RUN_TREE.set(run_tree)
    start_time = time.perf_counter()
    error: Optional[str] = None

    try:
        yield run_tree
    except Exception as e:
        error = str(e)
        raise
    finally:
        _CURRENT_RUN_TREE.reset(token)
        latency_ms = int((time.perf_counter() - start_time) * 1000)
        extra = run_tree.extra or {}
        _finish_run_tree(
            run_tree,
            outputs={
                "latency_ms": latency_ms,
                "result": extra.get("result"),
                "error": error,
            },
            error=error,
        )


def update_llm_tokens(
    run_tree: Optional[Any],
    prompt_tokens: int,
    completion_tokens: int,
    *,
    reasoning_tokens: int = 0,
    cached_tokens: int = 0,
    model: Optional[str] = None,
    provider: Optional[str] = None,
) -> None:
    """Update token usage and native LangSmith usage_metadata on a RunTree."""
    if run_tree is None:
        return
    p_tok = max(0, int(prompt_tokens or 0))
    c_tok = max(0, int(completion_tokens or 0))
    total = p_tok + c_tok
    usage_dict: Dict[str, int] = {
        "prompt_tokens": p_tok,
        "completion_tokens": c_tok,
        "total_tokens": total,
    }
    if reasoning_tokens:
        usage_dict["reasoning_tokens"] = max(0, int(reasoning_tokens))
    if cached_tokens:
        usage_dict["cached_tokens"] = max(0, int(cached_tokens))

    run_tree.extra = {**(run_tree.extra or {}), "token_usage": usage_dict}
    meta_patch: Dict[str, Any] = {}
    if provider:
        meta_patch["ls_provider"] = provider
    if model:
        meta_patch["ls_model_name"] = model
    try:
        run_tree.set(
            usage_metadata={
                "input_tokens": p_tok,
                "output_tokens": c_tok,
                "total_tokens": total,
            },
            metadata=meta_patch or None,
        )
    except Exception:
        pass


def update_agent_steps(run_tree: Optional[Any], step_count: int) -> None:
    """Update step count on an agent turn run tree."""
    if run_tree is None:
        return
    run_tree.extra = {**(run_tree.extra or {}), "step_count": step_count}


def update_conformance_result(
    run_tree: Optional[Any],
    score: float,
    violations: int,
    cycles: int,
) -> None:
    """Update conformance result on a check run tree."""
    if run_tree is None:
        return
    run_tree.extra = {
        **(run_tree.extra or {}),
        "result": {"score": score, "violations": violations, "cycles": cycles},
    }


# Decorator versions for convenience
def traced_llm_call(provider: str, model: str, role: str = "coder"):
    """Decorator to trace an async LLM call function."""
    def decorator(func: Callable) -> Callable:
        @wraps(func)
        async def wrapper(*args, **kwargs):
            with trace_llm_call(provider, model, role) as rt:
                result = await func(*args, **kwargs)
                if rt and isinstance(result, dict):
                    usage = result.get("usage") or result.get("token_usage")
                    if usage:
                        update_llm_tokens(
                            rt,
                            usage.get("prompt_tokens", 0),
                            usage.get("completion_tokens", 0),
                        )
                return result

        return wrapper

    return decorator


def traced_tool_call(tool_name: str):
    """Decorator to trace a tool function."""
    def decorator(func: Callable) -> Callable:
        @wraps(func)
        async def wrapper(*args, **kwargs):
            args_summary = str(kwargs)[:200]
            with trace_tool_call(tool_name, args_summary):
                return await func(*args, **kwargs)

        return wrapper

    return decorator
