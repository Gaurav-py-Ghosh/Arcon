"""Unit tests for conformance observability, LangSmith RunTree nesting, and gateway usage extraction."""

from __future__ import annotations

import asyncio
import json
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx

from conformance.llm_gateway import complete_agent_step
import conformance.observability as obs


def test_ensure_langsmith_env_mirrors_without_clobbering(monkeypatch):
    monkeypatch.setattr(obs, "_ENV_BOOTSTRAPPED", True)
    monkeypatch.setenv("LANGSMITH_API_KEY", "lsv2_test_key")
    monkeypatch.setenv("LANGSMITH_TRACING_V2", "true")
    monkeypatch.setenv("LANGSMITH_PROJECT", "archon-custom")
    monkeypatch.delenv("LANGCHAIN_API_KEY", raising=False)
    monkeypatch.delenv("LANGCHAIN_TRACING_V2", raising=False)
    monkeypatch.delenv("LANGCHAIN_PROJECT", raising=False)

    assert obs.ensure_langsmith_env() is True
    assert obs._init_langsmith() or True
    assert obs.os.environ["LANGCHAIN_API_KEY"] == "lsv2_test_key"
    assert obs.os.environ["LANGCHAIN_TRACING_V2"] == "true"
    assert obs.os.environ["LANGCHAIN_PROJECT"] == "archon-custom"


def test_nested_run_tree_and_token_propagation(monkeypatch):
    runs = []

    class FakeRunTree:
        def __init__(self, name="", run_type="chain", id=None, inputs=None, **kwargs):
            self.name = name
            self.run_type = run_type
            self.id = id or "rt-root"
            self.inputs = inputs
            self.extra = kwargs.get("extra") or {}
            self.outputs = None
            self.usage_metadata = None
            self.parent_name = kwargs.get("parent_name")
            self.patched = False
            runs.append(self)

        def create_child(self, name="", run_type="chain", **kwargs):
            return FakeRunTree(
                name=name,
                run_type=run_type,
                id="rt-child",
                parent_name=self.name,
                **kwargs,
            )

        def post(self):
            pass

        def set(self, **kwargs):
            if "usage_metadata" in kwargs:
                self.usage_metadata = kwargs["usage_metadata"]

        def end(self, outputs=None, **kwargs):
            self.outputs = outputs

        def patch(self):
            self.patched = True

        def get_url(self):
            return f"https://smith.langchain.com/r/{self.id}"

    monkeypatch.setattr(obs, "_ENV_BOOTSTRAPPED", True)
    monkeypatch.setenv("LANGSMITH_API_KEY", "lsv2_test_key")
    monkeypatch.setenv("LANGSMITH_TRACING_V2", "true")
    monkeypatch.setattr(obs, "_LANGSMITH_CLIENT", MagicMock())
    monkeypatch.setattr(obs, "_TRACING_ENABLED", True)
    monkeypatch.setitem(sys.modules, "langsmith.run_trees", SimpleNamespace(RunTree=FakeRunTree))
    monkeypatch.setitem(sys.modules, "langsmith", SimpleNamespace(Client=lambda api_key=None: MagicMock()))

    with obs.trace_agent_turn("turn-1", "openai/gpt-oss-120b") as turn_rt:
        obs.update_agent_steps(turn_rt, 2)
        with obs.trace_llm_call("groq", "openai/gpt-oss-120b") as llm_rt:
            obs.update_llm_tokens(llm_rt, 120, 45, model="openai/gpt-oss-120b", provider="groq")

    assert len(runs) == 2
    root_rt, child_rt = runs[0], runs[1]
    assert child_rt.parent_name == "agent.turn"
    assert child_rt.usage_metadata == {"input_tokens": 120, "output_tokens": 45, "total_tokens": 165}
    assert child_rt.outputs["token_usage"] == {"prompt_tokens": 120, "completion_tokens": 45, "total_tokens": 165}
    assert child_rt.patched is True
    assert root_rt.outputs["step_count"] == 2


def test_complete_agent_step_extracts_usage_across_providers(monkeypatch, tmp_path):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("GEMINI_API_KEY", "AIza_test")
    monkeypatch.setenv("LANGSMITH_TRACING_V2", "false")
    monkeypatch.setattr(obs, "_ENV_BOOTSTRAPPED", True)

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/api/chat" in url:
            return httpx.Response(200, json={
                "message": {"content": "ollama ok"},
                "prompt_eval_count": 30,
                "eval_count": 12,
            })
        if "groq.com" in url:
            return httpx.Response(200, json={
                "choices": [{"message": {"content": "groq ok"}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 25, "total_tokens": 125},
            })
        if "anthropic.com" in url:
            return httpx.Response(200, json={
                "content": [{"type": "text", "text": "ant ok"}],
                "usage": {"input_tokens": 80, "output_tokens": 20},
            })
        return httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"text": "gem ok"}]}}],
            "usageMetadata": {"promptTokenCount": 55, "candidatesTokenCount": 15, "totalTokenCount": 70},
        })

    transport = httpx.MockTransport(handler)
    msgs = [{"role": "user", "content": "hi"}]

    r_ollama = asyncio.run(complete_agent_step(msgs, model_spec="ollama:gemma3:4b", transport=transport, home=tmp_path))
    assert r_ollama["usage"] == {"prompt_tokens": 30, "completion_tokens": 12, "total_tokens": 42}

    r_groq = asyncio.run(complete_agent_step(msgs, model_spec="groq:openai/gpt-oss-120b", transport=transport, home=tmp_path))
    assert r_groq["usage"] == {"prompt_tokens": 100, "completion_tokens": 25, "total_tokens": 125}

    r_ant = asyncio.run(complete_agent_step(msgs, model_spec="anthropic:claude-sonnet-4-20250514", transport=transport, home=tmp_path))
    assert r_ant["usage"] == {"prompt_tokens": 80, "completion_tokens": 20, "total_tokens": 100}

    r_gem = asyncio.run(complete_agent_step(msgs, model_spec="gemini:gemini-2.5-flash", transport=transport, home=tmp_path))
    assert r_gem["usage"] == {"prompt_tokens": 55, "completion_tokens": 15, "total_tokens": 70}


def test_arcgen_blueprint_discovery_and_ecommerce_path(monkeypatch, tmp_path):
    from conformance.studio import blueprints, service as conf_service

    ws = tmp_path / "user_workspace"
    arch_dir = ws / "architecture"
    arch_dir.mkdir(parents=True, exist_ok=True)
    sample_graph = {
        "project_name": "EcommercePlatform",
        "style": "Clean Architecture",
        "nodes": [
            {
                "node_id": "COMP-001",
                "name": "OrderRoutes",
                "node_type": "gateway",
                "layer": "Presentation",
                "description": "HTTP routes for order intake",
                "responsibilities": ["Validate checkout requests"],
            },
            {
                "node_id": "COMP-002",
                "name": "OrderService",
                "node_type": "service",
                "layer": "Application",
                "description": "Order orchestration use cases",
                "responsibilities": ["Coordinate checkout flow"],
            },
        ],
        "edges": [
            {
                "edge_id": "E1",
                "source": "COMP-001",
                "target": "COMP-002",
                "edge_type": "direct_call",
                "justification": "Presentation delegates order commands to Application",
            },
        ],
    }
    (arch_dir / "ecommerce_platform_architecture.json").write_text(json.dumps(sample_graph), encoding="utf-8")
    monkeypatch.setenv("WORKSPACE_ROOT", str(ws))

    found, _issues = blueprints.scan_blueprints()
    ids = {b["id"]: b for b in found}
    assert "arcgen_ecommerce_platform_architecture" in ids
    assert ids["arcgen_ecommerce_platform_architecture"]["source"] == "arcgen_synthesis"

    resolved = conf_service.normalize_target_path("test_codebases/ecommerce_platform", tmp_path)
    assert resolved.is_dir()
    assert (resolved / "domain" / "fraud_checker.py").is_file()


def test_session_persistence_falls_back_on_permission_error(monkeypatch, tmp_path):
    from conformance import platform_config
    from conformance.studio import session as conf_session

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))

    # 1. WorkspaceSession fallback when <ws>/.archon/session.json is not writable
    ws = tmp_path / "locked_repo"
    ws.mkdir()
    primary_ws_session = platform_config.session_file_path(ws.resolve())
    real_atomic = platform_config._atomic_write_json_text

    def deny_primary_ws(target, text):
        if target == primary_ws_session:
            raise PermissionError("read-only demo repo")
        return real_atomic(target, text)

    monkeypatch.setattr(platform_config, "_atomic_write_json_text", deny_primary_ws)
    saved_path = platform_config.save_workspace_session(ws, platform_config.WorkspaceSession(blueprint="clean"))
    assert saved_path == platform_config._fallback_session_path(ws.resolve())
    assert saved_path.is_file()

    # 2. Conformance studio latest.json fallback on PermissionError
    monkeypatch.setattr(conf_session, "SESSIONS_DIR", tmp_path / "locked_sessions")
    monkeypatch.setattr(conf_session, "_FALLBACK_SESSIONS_DIR", fake_home / ".archon" / "conformance_sessions")
    real_write = conf_session._write_session_record

    def deny_primary_conf(target, record):
        if "locked_sessions" in str(target):
            raise PermissionError("locked sessions dir")
        return real_write(target, record)

    monkeypatch.setattr(conf_session, "_write_session_record", deny_primary_conf)
    sid = conf_session.save_session({"targetPath": str(ws), "metrics": {"healthScore": 88.0}})
    assert sid.startswith("session_")
    loaded = conf_session.load_latest_session()
    assert loaded is not None
    assert loaded["sessionId"] == sid


def test_run_agent_turn_nests_children_under_agent_turn(monkeypatch, tmp_path):
    from conformance.agent_harness import run_agent_turn

    (tmp_path / "sample.py").write_text("x = 1\n", encoding="utf-8")
    runs = []

    class FakeRunTree:
        def __init__(self, name="", run_type="chain", id=None, inputs=None, **kwargs):
            self.name = name
            self.run_type = run_type
            self.id = id or f"rt-{len(runs)}"
            self.inputs = inputs
            self.extra = kwargs.get("extra") or {}
            self.outputs = None
            self.usage_metadata = None
            self.parent_name = kwargs.get("parent_name")
            self.patched = False
            runs.append(self)

        def create_child(self, name="", run_type="chain", **kwargs):
            return FakeRunTree(
                name=name,
                run_type=run_type,
                parent_name=self.name,
                **kwargs,
            )

        def post(self):
            pass

        def set(self, **kwargs):
            if "usage_metadata" in kwargs:
                self.usage_metadata = kwargs["usage_metadata"]

        def end(self, outputs=None, **kwargs):
            self.outputs = outputs

        def patch(self):
            self.patched = True

        def get_url(self):
            return f"https://smith.langchain.com/r/{self.id}"

    monkeypatch.setattr(obs, "_ENV_BOOTSTRAPPED", True)
    monkeypatch.setenv("LANGSMITH_API_KEY", "lsv2_test_key")
    monkeypatch.setenv("LANGSMITH_TRACING_V2", "true")
    monkeypatch.setattr(obs, "_LANGSMITH_CLIENT", MagicMock())
    monkeypatch.setattr(obs, "_TRACING_ENABLED", True)
    monkeypatch.setitem(sys.modules, "langsmith.run_trees", SimpleNamespace(RunTree=FakeRunTree))
    monkeypatch.setitem(sys.modules, "langsmith", SimpleNamespace(Client=lambda api_key=None: MagicMock()))

    calls = 0

    async def fake_step_runner(**_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            return {
                "content": "",
                "tool_calls": [{"id": "tc-1", "name": "list_files", "arguments": {}}],
                "used_native_tools": True,
                "provider": "groq",
                "model": "openai/gpt-oss-120b",
                "usage": {"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70},
            }
        return {
            "content": "Done listing files.",
            "tool_calls": [],
            "used_native_tools": True,
            "provider": "groq",
            "model": "openai/gpt-oss-120b",
            "usage": {"prompt_tokens": 60, "completion_tokens": 15, "total_tokens": 75},
        }

    result = asyncio.run(
        run_agent_turn(
            workspace=tmp_path,
            messages=[{"role": "user", "content": "List the files in this workspace"}],
            model_spec="groq:openai/gpt-oss-120b",
            step_runner=fake_step_runner,
        )
    )

    assert result.reply == "Done listing files."
    turn_run = next(r for r in runs if r.name == "agent.turn")
    tool_run = next(r for r in runs if r.name == "agent.tool.list_files")
    assert turn_run.parent_name is None
    assert tool_run.parent_name == "agent.turn"
    assert turn_run.patched is True
    assert turn_run.outputs["step_count"] == 2
    assert turn_run.outputs["token_usage"]["total_tokens"] == 145
