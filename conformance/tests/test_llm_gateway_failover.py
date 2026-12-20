"""Tests for Retry-After backoff and model/provider failover in conformance.llm_gateway."""
from __future__ import annotations

import asyncio
import json

import httpx

from conformance.llm_gateway import complete_agent_step


def _ok_openai(model: str, text: str = "ok") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": text}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            "model": model,
        },
    )


def _ok_omnikey(text: str = "from-omnikey") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "candidates": [{"content": {"parts": [{"text": text}]}}],
            "usageMetadata": {"promptTokenCount": 8, "candidatesTokenCount": 4, "totalTokenCount": 12},
        },
    )


def test_groq_429_short_wait_retries_same_model(monkeypatch, tmp_path):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_1234567890")
    monkeypatch.delenv("OMNIKEY_API_KEY", raising=False)
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        calls.append(body["model"])
        if len(calls) == 1:
            return httpx.Response(
                429,
                json={"error": {"message": "Rate limit reached. Please try again in 50ms."}},
            )
        return _ok_openai(body["model"], "retried-ok")

    res = asyncio.run(
        complete_agent_step(
            [{"role": "user", "content": "hi"}],
            model_spec="groq:openai/gpt-oss-120b",
            transport=httpx.MockTransport(handler),
            home=tmp_path,
        )
    )
    assert res["error"] is None
    assert res["content"] == "retried-ok"
    assert res["model"] == "openai/gpt-oss-120b"
    assert calls == ["openai/gpt-oss-120b", "openai/gpt-oss-120b"]


def test_groq_429_long_wait_fails_over_to_next_groq_model(monkeypatch, tmp_path):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_1234567890")
    monkeypatch.delenv("OMNIKEY_API_KEY", raising=False)
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        model = body["model"]
        seen.append(model)
        if model == "openai/gpt-oss-120b":
            assert body.get("reasoning_effort") == "low"
            return httpx.Response(
                429,
                json={"error": {"message": "TPM limit reached. Please try again in 45s."}},
            )
        return _ok_openai(model, "failover-ok")

    res = asyncio.run(
        complete_agent_step(
            [{"role": "user", "content": "edit file"}],
            model_spec="groq:openai/gpt-oss-120b",
            transport=httpx.MockTransport(handler),
            home=tmp_path,
        )
    )
    assert res["error"] is None
    assert res["content"] == "failover-ok"
    assert res["provider"] == "groq"
    assert res["model"] == "llama-3.3-70b-versatile"
    assert seen == ["openai/gpt-oss-120b", "llama-3.3-70b-versatile"]


def test_groq_all_429_fails_over_to_omnikey(monkeypatch, tmp_path):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_1234567890")
    monkeypatch.setenv("OMNIKEY_API_KEY", "omnikey_test_1234567890")
    seen_hosts = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_hosts.append(request.url.host)
        if request.url.host == "api.groq.com":
            return httpx.Response(
                429,
                json={"error": {"message": "Rate limit reached. Please try again in 60s."}},
            )
        return _ok_omnikey("omnikey-backup-ok")

    res = asyncio.run(
        complete_agent_step(
            [{"role": "user", "content": "update code"}],
            model_spec="groq:openai/gpt-oss-120b",
            transport=httpx.MockTransport(handler),
            home=tmp_path,
        )
    )
    assert res["error"] is None
    assert res["content"] == "omnikey-backup-ok"
    assert res["provider"] == "omnikey"
    assert "api.groq.com" in seen_hosts
    assert seen_hosts[-1] == "omnikey-ai-unified-key-manager.onrender.com"


def test_omnikey_specific_model_fails_over_to_omnikey_auto_before_groq(monkeypatch, tmp_path):
    monkeypatch.setenv("OMNIKEY_API_KEY", "omnikey_test_1234567890")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_1234567890")
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.host, request.url.path))
        if "gpt-oss-120b:free" in request.url.path:
            return httpx.Response(
                429,
                json={"error": {"message": "Rate limit reached. Please try again in 45s."}},
            )
        if "/models/auto:" in request.url.path:
            return _ok_omnikey("from-omnikey-auto")
        return _ok_openai("groq", "should-not-hit-groq")

    res = asyncio.run(
        complete_agent_step(
            [{"role": "user", "content": "add helper"}],
            model_spec="omnikey:openai/gpt-oss-120b:free",
            transport=httpx.MockTransport(handler),
            home=tmp_path,
        )
    )
    assert res["error"] is None
    assert res["content"] == "from-omnikey-auto"
    assert res["provider"] == "omnikey"
    assert res["model"] == "auto"
    assert all(host != "api.groq.com" for host, _ in seen)


def test_agent_harness_preserves_staged_patches_on_late_429(tmp_path):
    from conformance.agent_harness import run_agent_turn

    target = tmp_path / "calc.py"
    target.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")

    call_num = 0

    async def fake_step(**_kwargs):
        nonlocal call_num
        call_num += 1
        if call_num == 1:
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "name": "edit_file",
                        "arguments": {
                            "path": "calc.py",
                            "diff_or_content": (
                                "<<<<<<< SEARCH\n"
                                "def add(a, b):\n"
                                "    return a + b\n"
                                "=======\n"
                                "def add(a, b):\n"
                                "    return a + b\n\n"
                                "def sub(a, b):\n"
                                "    return a - b\n"
                                ">>>>>>> REPLACE"
                            ),
                        },
                    }
                ],
                "used_native_tools": True,
                "provider": "groq",
                "model": "openai/gpt-oss-20b",
                "usage": {"prompt_tokens": 50, "completion_tokens": 30, "total_tokens": 80},
                "error": None,
            }
        return {
            "content": "",
            "tool_calls": [],
            "used_native_tools": True,
            "provider": "groq",
            "model": "openai/gpt-oss-20b",
            "error": "HTTP 429: Rate limit reached",
        }

    result = asyncio.run(
        run_agent_turn(
            workspace=tmp_path,
            messages=[{"role": "user", "content": "add sub helper"}],
            model_spec="groq:openai/gpt-oss-20b",
            permission_mode="approval",
            active_file_path="calc.py",
            active_file_content=target.read_text(encoding="utf-8"),
            step_runner=fake_step,
            home=tmp_path,
        )
    )
    assert result.error is None
    assert len(result.patches) == 1
    assert "def sub(a, b):" in result.patches[0].after
    assert "Prepared 1 change(s): calc.py" in result.reply
    assert "HTTP 429" in result.reply

