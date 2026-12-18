"""Unit tests for ArcGen observability, token extraction, RunLedger, and LangSmith RunTree nesting."""

from __future__ import annotations

import json
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app import jobs
from app.jury.models import ItemAnswer, JurorSpec, JurorVerdict, JuryTrace, load_rubric
from app.jury.pipeline import JuryRun
from app.llm import BaseLLMClient, GroqClient, OllamaClient, OmniKeyClient
from app.observability import (
    RunLedger,
    extract_adk_usage,
    extract_gemini_usage,
    extract_ollama_usage,
    extract_openai_usage,
    record_llm_span,
    trace_arcgen_run,
    trace_step,
)
from app.router import GenerateArchitectureRequest, _start_job
from app.schemas.requirements import (
    ArchitectureDriverDimension,
    ISO25010Characteristic,
    ISO25010SubCharacteristic,
    NormalizedRequirement,
    PriorityLevel,
    RequirementType,
    SRSDocument,
)


def _sample_srs() -> SRSDocument:
    return SRSDocument(
        project_name="TelemetryTest",
        domain="E-Commerce",
        actors=["Customer"],
        external_systems=["Stripe"],
        data_objects=["Order"],
        functional_requirements=[
            NormalizedRequirement(
                req_id="FR-001",
                raw_text="Customers can place orders online.",
                req_type=RequirementType.FUNCTIONAL,
                priority=PriorityLevel.HIGH,
            )
        ],
        asrs=[
            NormalizedRequirement(
                req_id="ASR-001",
                raw_text="Checkout p99 latency under 100ms at 5k req/s.",
                req_type=RequirementType.ARCHITECTURALLY_SIGNIFICANT,
                iso_characteristic=ISO25010Characteristic.PERFORMANCE_EFFICIENCY,
                iso_sub=ISO25010SubCharacteristic.TIME_BEHAVIOR,
                arch_dimension=ArchitectureDriverDimension.LATENCY_BUDGET,
                priority=PriorityLevel.CRITICAL,
            )
        ],
    )


def test_usage_extractors_normalize_all_provider_formats():
    u_openai = extract_openai_usage({
        "usage": {
            "prompt_tokens": 120,
            "completion_tokens": 45,
            "total_tokens": 165,
            "completion_tokens_details": {"reasoning_tokens": 12},
            "prompt_tokens_details": {"cached_tokens": 30},
        }
    })
    assert u_openai == {
        "input_tokens": 120,
        "output_tokens": 45,
        "total_tokens": 165,
        "reasoning_tokens": 12,
        "cached_tokens": 30,
    }

    u_gemini = extract_gemini_usage({
        "usageMetadata": {
            "promptTokenCount": 210,
            "candidatesTokenCount": 90,
            "totalTokenCount": 310,
            "thoughtsTokenCount": 10,
            "cachedContentTokenCount": 5,
        }
    })
    assert u_gemini == {
        "input_tokens": 210,
        "output_tokens": 90,
        "total_tokens": 310,
        "reasoning_tokens": 10,
        "cached_tokens": 5,
    }

    u_ollama = extract_ollama_usage({"prompt_eval_count": 300, "eval_count": 80})
    assert u_ollama["input_tokens"] == 300
    assert u_ollama["output_tokens"] == 80
    assert u_ollama["total_tokens"] == 380

    u_adk = extract_adk_usage(SimpleNamespace(prompt_token_count=50, candidates_token_count=20, total_token_count=70))
    assert u_adk["input_tokens"] == 50
    assert u_adk["output_tokens"] == 20
    assert u_adk["total_tokens"] == 70


def test_llm_clients_record_tokens_into_active_ledger(monkeypatch):
    # Fake LangSmith client/RunTree disabled so test is 100% offline
    monkeypatch.setenv("LANGSMITH_TRACING_V2", "false")
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)

    with trace_arcgen_run("job-llm", "plain", {}) as ledger:
        # 1. GroqClient mocked
        groq = GroqClient(api_key="gsk_test", model="openai/gpt-oss-120b")
        mock_groq_resp = MagicMock()
        mock_groq_resp.status_code = 200
        mock_groq_resp.json.return_value = {
            "choices": [{"message": {"content": '{"nodes": []}'}}],
            "usage": {"prompt_tokens": 111, "completion_tokens": 22, "total_tokens": 133},
        }
        with patch.object(groq, "_post_with_retry", return_value=mock_groq_resp):
            out = groq.generate_json("sys json", "usr")
        assert out == {"nodes": []}
        assert groq.last_usage["input_tokens"] == 111
        assert groq.last_usage["output_tokens"] == 22

        # 2. OmniKeyClient mocked
        ok = OmniKeyClient(api_key="ok_test", base_url="http://localhost:9999/v1beta", model="gemini-2.5-flash")
        mock_ok_resp = MagicMock()
        mock_ok_resp.status_code = 200
        mock_ok_resp.json.return_value = {
            "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": '{"ok": true}'}]}}],
            "usageMetadata": {"promptTokenCount": 200, "candidatesTokenCount": 50, "totalTokenCount": 250},
        }
        with patch("app.llm.requests.post", return_value=mock_ok_resp):
            out_ok = ok.generate_json("sys", "usr")
        assert out_ok == {"ok": True}
        assert ok.last_usage["total_tokens"] == 250

        # 3. OllamaClient mocked
        ol = OllamaClient(model="qwen2.5-coder:7b", host="http://localhost:11434")
        fake_sdk = MagicMock()
        fake_sdk.chat.return_value = {
            "message": {"content": '{"hello": "world"}'},
            "prompt_eval_count": 40,
            "eval_count": 10,
        }
        with patch.object(OllamaClient, "client", new=fake_sdk):
            out_ol = ol.generate_json("sys", "usr")
        assert out_ol == {"hello": "world"}
        assert ol.last_usage["total_tokens"] == 50

        summary = ledger.summary()
        assert summary["total_llm_calls"] == 3
        assert summary["total_input_tokens"] == 111 + 200 + 40
        assert summary["total_output_tokens"] == 22 + 50 + 10
        assert summary["total_tokens"] == 433


def test_trace_arcgen_run_nests_langsmith_runtrees(monkeypatch):
    import app.observability as obs

    posted = []
    ended = []
    patched = []

    class FakeRunTree:
        def __init__(self, name="", run_type="chain", id=None, inputs=None, **kwargs):
            self.name = name
            self.run_type = run_type
            self.id = id or "root-1"
            self.inputs = inputs
            self.extra = kwargs.get("extra") or {}
            self.outputs = None
            self.usage_set = None
            self.children = []

        def create_child(self, name="", run_type="chain", **kwargs):
            child = FakeRunTree(name=name, run_type=run_type, id=f"child-{len(self.children) + 1}", **kwargs)
            self.children.append(child)
            return child

        def post(self):
            posted.append(self.name)

        def set(self, **kwargs):
            self.usage_set = kwargs

        def end(self, outputs=None, **kwargs):
            self.outputs = outputs
            ended.append(self.name)

        def patch(self):
            patched.append(self.name)

        def get_url(self):
            return f"https://smith.langchain.com/r/{self.id}"

    monkeypatch.setenv("LANGSMITH_API_KEY", "lsv2_fake")
    monkeypatch.setenv("LANGSMITH_PROJECT", "archon-test")
    monkeypatch.setenv("LANGSMITH_TRACING_V2", "true")
    monkeypatch.setattr(obs, "_LS_CLIENT", MagicMock())
    monkeypatch.setattr(obs, "_LS_ENABLED", True)
    monkeypatch.setitem(sys.modules, "langsmith.run_trees", SimpleNamespace(RunTree=FakeRunTree))
    monkeypatch.setitem(sys.modules, "langsmith", SimpleNamespace(Client=lambda api_key=None: MagicMock()))

    with trace_arcgen_run("j1", "plain", {"project_name": "Demo"}) as ledger:
        assert ledger.langsmith["enabled"] is True
        assert ledger.langsmith["url"] == "https://smith.langchain.com/r/j1" or ledger.langsmith["url"].startswith("https://smith.langchain.com/r/")
        with trace_step("phase_b.generate_nodes"):
            record_llm_span(
                name="llm.generate_json",
                provider="groq",
                model="openai/gpt-oss-120b",
                usage={"input_tokens": 100, "output_tokens": 25},
                duration_ms=420,
            )

    assert "arcgen.plain" in posted
    assert "phase_b.generate_nodes" in posted
    assert "llm.generate_json" in posted
    assert "llm.generate_json" in ended
    assert "arcgen.plain" in patched


def test_jury_run_and_plain_mode_emit_telemetry(monkeypatch, tmp_path):
    monkeypatch.setenv("LANGSMITH_TRACING_V2", "false")
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    monkeypatch.setattr("app.jury.pipeline.TRACE_DIR", tmp_path)
    monkeypatch.setattr("app.phase_b.normalizer.CACHE_DIR", tmp_path / "norm_cache")

    srs = _sample_srs()

    class StubClient(BaseLLMClient):
        model = "stub-gen"

        def is_available(self):
            return True

        def generate_json(self, system_prompt, user_prompt, target_schema=None, temperature=0.1, max_tokens=None):
            if "functional_requirements" in system_prompt.lower() or "normalize" in system_prompt.lower():
                self._record_llm_telemetry(
                    operation="generate_json",
                    provider="groq",
                    model=self.model,
                    usage={"input_tokens": 110, "output_tokens": 40},
                    duration_ms=10,
                )
                return srs.model_dump(mode="json")
            if "edges" in system_prompt.lower() or "available components" in user_prompt.lower():
                self._record_llm_telemetry(
                    operation="generate_json",
                    provider="groq",
                    model=self.model,
                    usage={"input_tokens": 90, "output_tokens": 30},
                    duration_ms=8,
                )
                return {"edges": []}
            if "nodes" in system_prompt.lower() or "components" in user_prompt.lower():
                self._record_llm_telemetry(
                    operation="generate_json",
                    provider="groq",
                    model=self.model,
                    usage={"input_tokens": 150, "output_tokens": 60},
                    duration_ms=12,
                )
                return {
                    "nodes": [
                        {
                            "node_id": "COMP-001",
                            "name": "OrderService",
                            "node_type": "service",
                            "layer": "Application",
                            "description": "Handles checkout",
                            "responsibilities": ["Checkout"],
                            "traced_requirements": ["FR-001", "ASR-001"],
                            "kb_citations": ["PAT-MODULAR-MONOLITH"],
                        }
                    ]
                }
            self._record_llm_telemetry(
                operation="generate_json",
                provider="groq",
                model=self.model,
                usage={"input_tokens": 90, "output_tokens": 30},
                duration_ms=8,
            )
            return {"edges": []}

    class StubPanel:
        def judge_many(self, sittings, on_verdict):
            out = {}
            for cp_name, seats in sittings:
                verdicts = []
                for seat_name, spec, case in seats:
                    items = ["N1", "N2", "N3"] if cp_name == "normalization" else ["A1", "A2", "A3", "A4", "A5"]
                    v = JurorVerdict(
                        juror=seat_name,
                        model=spec.model,
                        family=spec.family,
                        ok=True,
                        answers=[ItemAnswer(item_id=i, passed=True, reason="ok") for i in items],
                        seconds=0.4,
                        input_tokens=80,
                        output_tokens=20,
                        total_tokens=100,
                        duration_ms=400,
                        provider="groq",
                    )
                    on_verdict(cp_name, v)
                    verdicts.append(v)
                out[cp_name] = verdicts
            return out

    events = []
    rubric = load_rubric().model_copy(deep=True)
    rubric.max_regenerations = 0
    rubric.jurors = [
        JurorSpec(model="j1", family="fam1", provider="groq"),
        JurorSpec(model="j2", family="fam2", provider="groq"),
        JurorSpec(model="j3", family="fam3", provider="groq"),
    ]
    rubric.spares = []

    run = JuryRun(client=StubClient(), panel=StubPanel(), emit=events.append, rubric=rubric, job_id="test-jury")
    _, _, _, _, trace = run.run("raw text", lambda _fb: srs, project_name="TelemetryTest")

    assert trace.verdict == "PASS"
    assert trace.telemetry is not None
    # 2 generator LLM calls (150+60=210, 90+30=120) -> no jury spans recorded by StubPanel so generator=330 tokens
    assert trace.telemetry["total_input_tokens"] == 240
    assert trace.telemetry["total_output_tokens"] == 90
    assert any(ev.get("type") == "trace" and "langsmith" in ev for ev in events)
    assert any(ev.get("type") == "trace" and ev.get("agent_id") == "nodes" and (ev.get("tokens") or {}).get("total_tokens") == 210 for ev in events)

    # Plain mode job test with StubClient + auto-persist blueprint_id
    with patch("app.router.get_llm_client", return_value=StubClient()), \
         patch("app.router.WORKSPACE_ROOT", tmp_path / "ws"):
        job = _start_job(GenerateArchitectureRequest(srs_text=srs.model_dump_json(), jury=False))
        # Wait briefly for daemon thread to finish
        import time as _t
        deadline = _t.monotonic() + 5.0
        while _t.monotonic() < deadline:
            snap = list(job.events)
            if any(e.get("type") == "complete" for e in snap):
                break
            _t.sleep(0.05)

    comp = [e for e in job.events if e.get("type") == "complete"]
    assert len(comp) == 1
    assert "telemetry" in comp[0]["result"]
    assert comp[0]["result"]["telemetry"]["total_input_tokens"] > 0
    assert comp[0]["result"].get("blueprint_id") == "arcgen_telemetrytest_architecture"
    assert (tmp_path / "ws" / "architecture" / "telemetrytest_architecture.json").is_file()
    assert any(e.get("type") == "trace" and e.get("hook") == "phase_b.generate_nodes" for e in job.events)


def test_examples_endpoint_includes_ecommerce_srs():
    from fastapi.testclient import TestClient
    from app.main import app

    res = TestClient(app).get("/api/arcgen/examples")
    assert res.status_code == 200
    body = res.json()
    srs_examples = body.get("srs_examples") or []
    ecom = next((x for x in srs_examples if x["id"] == "ecommerce_platform_srs"), None)
    assert ecom is not None
    assert ecom["target_codebase"] == "test_codebases/ecommerce_platform"
    assert "FR-001" in ecom["content"] and "ASR-001" in ecom["content"]


def test_groq_retry_ms_parsing_and_reasoning_effort_options():
    from app.llm import _apply_groq_model_options, _parse_retry_after_seconds

    resp = MagicMock()
    resp.headers = {}
    resp.json.return_value = {
        "error": {
            "message": "Rate limit reached for model `openai/gpt-oss-20b`. Please try again in 667.5ms."
        }
    }
    wait_s = _parse_retry_after_seconds(resp, default=15.0)
    assert 1.0 < wait_s < 2.0

    p_gpt = {"model": "openai/gpt-oss-120b"}
    _apply_groq_model_options(p_gpt)
    assert p_gpt["reasoning_effort"] == "low"

    p_other = {"model": "qwen/qwen3.8-27b", "reasoning_effort": "low"}
    _apply_groq_model_options(p_other)
    assert "reasoning_effort" not in p_other
