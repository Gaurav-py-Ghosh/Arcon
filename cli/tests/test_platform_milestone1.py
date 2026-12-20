"""Offline tests for Milestone 1: unified ~/.archon config, local/cloud gateway, `archon models`, and single-port UI app."""
from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from click.testing import CliRunner

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class TestPlatformConfigAndGateway(unittest.TestCase):
    def test_toml_merge_secrets_and_workspace_session(self):
        import tempfile

        from conformance.platform_config import (
            LocalEndpointConfig,
            PlatformConfig,
            SecretStore,
            WorkspaceSession,
            load_platform_config,
            load_workspace_session,
            save_platform_config,
            save_workspace_session,
        )

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "archon_home"
            ws = root / "my_app"
            ws.mkdir()

            with patch.dict(os.environ, {"ARCHON_HOME": str(home), "ARCHON_AUTH_REQUIRED": "0"}, clear=False):
                cfg = PlatformConfig(active_model="vllm:qwen2.5-coder:7b")
                cfg.roles["architect"] = "gpt-4.1"
                cfg.local_endpoints["vllm"] = LocalEndpointConfig(
                    name="vllm",
                    kind="openai_compat",
                    base_url="http://127.0.0.1:8080/v1",
                    default_model="qwen2.5-coder:7b",
                )
                saved = save_platform_config(cfg)
                self.assertEqual(saved, home / "config.toml")

                proj_cfg = PlatformConfig(active_model="ollama:gemma3:4b")
                save_platform_config(proj_cfg, project_workspace=ws)

                merged = load_platform_config(workspace=ws)
                self.assertEqual(merged.active_model, "ollama:gemma3:4b")
                self.assertIn("vllm", merged.local_endpoints)

                sec = SecretStore()
                sec.set_key("openai", "sk-test-1234567890")
                key, src = sec.get_key("openai")
                self.assertEqual(key, "sk-test-1234567890")
                self.assertEqual(src, "credentials")
                if os.name == "posix":
                    mode = stat.S_IMODE(sec.credentials_file.stat().st_mode)
                    self.assertEqual(mode, 0o600)
                sec.clear_key("openai")
                self.assertEqual(sec.get_key("openai")[0], "")

                sess = WorkspaceSession(
                    workspace_path=str(ws),
                    blueprint="clean",
                    active_model="vllm:qwen2.5-coder:7b",
                    chat_history=[{"role": "user", "content": "build login"}],
                )
                save_workspace_session(ws, sess)
                loaded_sess = load_workspace_session(ws)
                self.assertEqual(loaded_sess.active_model, "vllm:qwen2.5-coder:7b")
                self.assertEqual(loaded_sess.chat_history[0]["content"], "build login")

    def test_local_endpoint_discovery_and_stream_without_api_key(self):
        import tempfile

        from conformance.llm_gateway import discover_models, resolve_model_spec, stream_chat
        from conformance.platform_config import (
            LocalEndpointConfig,
            PlatformConfig,
            save_platform_config,
        )

        seen_auth_headers = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen_auth_headers.append(request.headers.get("Authorization"))
            url = str(request.url)
            if url.endswith("/api/tags"):
                return httpx.Response(200, json={"models": [{"name": "gemma3:4b"}]})
            if url.endswith("/v1/models"):
                return httpx.Response(200, json={"data": [{"id": "qwen-local"}]})
            if url.endswith("/v1/chat/completions"):
                body = (
                    'data: {"choices":[{"delta":{"content":"hello "}}]}\n\n'
                    'data: {"choices":[{"delta":{"content":"world"}}]}\n\n'
                    "data: [DONE]\n\n"
                ).encode("utf-8")
                return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})
            return httpx.Response(404)

        transport = httpx.MockTransport(handler)

        with tempfile.TemporaryDirectory() as td:
            home = Path(td) / "home"
            with patch.dict(os.environ, {"ARCHON_HOME": str(home), "ARCHON_AUTH_REQUIRED": "0"}, clear=False):
                cfg = PlatformConfig()
                cfg.local_endpoints["llamacpp"] = LocalEndpointConfig(
                    name="llamacpp",
                    kind="openai_compat",
                    base_url="http://127.0.0.1:8088/v1",
                )
                save_platform_config(cfg)

                snap = discover_models(probe_live=True, transport=transport)
                self.assertIn("gemma3:4b", snap["models"])
                self.assertIn("llamacpp:qwen-local", snap["models"])

                spec = resolve_model_spec("llamacpp:qwen-local")
                self.assertFalse(spec["requires_key"])
                self.assertEqual(spec["kind"], "openai_compat")

                async def collect():
                    out = []
                    async for ev in stream_chat(
                        messages=[{"role": "user", "content": "hi"}],
                        model_spec="llamacpp:qwen-local",
                        transport=transport,
                    ):
                        out.append(ev)
                    return out

                events = asyncio.run(collect())
                tokens = "".join(ev["token"] for ev in events if "token" in ev)
                self.assertEqual(tokens, "hello world")
                self.assertTrue(any(ev.get("done") for ev in events))
                self.assertTrue(all(h is None for h in seen_auth_headers))


class TestModelsCliAndUnifiedUiServer(unittest.TestCase):
    def test_models_cli_workflow(self):
        import tempfile

        from cli.main import cli
        from conformance.platform_config import SecretStore, load_platform_config

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "archon_home"
            ws = root / "proj"
            ws.mkdir()
            runner = CliRunner()
            with patch.dict(os.environ, {"ARCHON_HOME": str(home), "ARCHON_AUTH_REQUIRED": "0"}, clear=False):
                old_cwd = os.getcwd()
                os.chdir(ws)
                try:
                    r1 = runner.invoke(
                        cli,
                        ["models", "add-local", "vllm", "http://127.0.0.1:8099/v1", "--model", "coder-7b", "--use"],
                    )
                    self.assertEqual(r1.exit_code, 0, r1.output)

                    cfg = load_platform_config()
                    self.assertIn("vllm", cfg.local_endpoints)
                    self.assertEqual(cfg.active_model, "vllm:coder-7b")

                    r2 = runner.invoke(cli, ["models", "use", "openai/gpt-oss-120b", "--role", "architect"])
                    self.assertEqual(r2.exit_code, 0, r2.output)
                    self.assertEqual(load_platform_config().roles["architect"], "openai/gpt-oss-120b")

                    r3 = runner.invoke(cli, ["models", "set-key", "openai", "sk-cli-secret-1234"])
                    self.assertEqual(r3.exit_code, 0, r3.output)
                    self.assertEqual(SecretStore().get_key("openai")[0], "sk-cli-secret-1234")

                    r4 = runner.invoke(cli, ["models", "list", "--no-probe"])
                    self.assertEqual(r4.exit_code, 0, r4.output)
                    self.assertIn("vllm:coder-7b", r4.output)

                    r5 = runner.invoke(cli, ["models", "remove-local", "vllm"])
                    self.assertEqual(r5.exit_code, 0, r5.output)
                    self.assertNotIn("vllm", load_platform_config().local_endpoints)
                finally:
                    os.chdir(old_cwd)

    def test_unified_ui_server_single_port_app(self):
        import tempfile

        from fastapi.testclient import TestClient

        from cli.ui_server import build_unified_app, find_ui_dist

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "archon_home"
            ws = root / "user_app"
            ws.mkdir()
            (ws / "main.py").write_text("print('hello archon')\n", encoding="utf-8")

            ui_dist = find_ui_dist()
            if ui_dist is None:
                ui_dist = root / "ui_dist"
                (ui_dist / "ide").mkdir(parents=True)
                (ui_dist / "index.html").write_text("<html>root</html>", encoding="utf-8")
                (ui_dist / "ide" / "index.html").write_text("<html>Archon IDE</html>", encoding="utf-8")

            with patch.dict(os.environ, {"ARCHON_HOME": str(home), "ARCHON_AUTH_REQUIRED": "0"}, clear=False):
                app = build_unified_app(workspace=ws, eval_mode=False, ui_dist=ui_dist)
                with TestClient(app) as client:
                    r_health = client.get("/health")
                    self.assertEqual(r_health.status_code, 200)
                    h_data = r_health.json()
                    self.assertEqual(h_data["mode"], "native")
                    self.assertTrue(h_data["services"]["rag_service"])
                    self.assertTrue(h_data["services"]["ingestion_service"])

                    r_status = client.get("/status")
                    self.assertEqual(r_status.status_code, 200)
                    st = r_status.json()
                    self.assertEqual(st["runner"], "archon")
                    self.assertEqual(Path(st["cwd"]).resolve(), ws.resolve())
                    self.assertFalse(st["eval_mode"])

                    r_models = client.get("/api/models")
                    self.assertEqual(r_models.status_code, 200)
                    self.assertIn("models", r_models.json())

                    r_local = client.post(
                        "/api/platform/local-endpoints",
                        json={
                            "name": "llamacpp",
                            "kind": "openai_compat",
                            "base_url": "http://127.0.0.1:8088/v1",
                            "default_model": "local-coder",
                            "activate": True,
                        },
                    )
                    self.assertEqual(r_local.status_code, 200)
                    self.assertEqual(r_local.json()["active_model"], "llamacpp:local-coder")

                    r_sess_put = client.put(
                        "/api/platform/session",
                        json={"active_model": "llamacpp:local-coder", "chat_history": [{"role": "user", "content": "hi"}]},
                    )
                    self.assertEqual(r_sess_put.status_code, 200)
                    r_sess_get = client.get("/api/platform/session")
                    self.assertEqual(r_sess_get.status_code, 200)
                    self.assertEqual(r_sess_get.json()["session"]["chat_history"][0]["content"], "hi")
                    self.assertTrue((ws / ".archon" / "session.json").is_file())

                    r_bp = client.get("/api/conformance/blueprints")
                    self.assertEqual(r_bp.status_code, 200)

                    r_arc = client.get("/api/arcgen/patterns")
                    self.assertEqual(r_arc.status_code, 200)

                    r_root = client.get("/", follow_redirects=False)
                    self.assertEqual(r_root.status_code, 200)
                    self.assertIn("html", r_root.text.lower())

                    r_ide = client.get("/ide/")
                    self.assertEqual(r_ide.status_code, 200)
                    self.assertIn("html", r_ide.text.lower())

    def test_arcgen_llm_clients_implement_generate_json(self):
        from cli.ui_server import _ensure_import_paths

        _ensure_import_paths()
        from services.arcgen_service.app.llm import (
            BaseLLMClient,
            GroqClient,
            OllamaClient,
            OmniKeyClient,
            OpenAICompatibleClient,
            ResilientLLMClient,
        )

        g = GroqClient(api_key="gsk_test_key", model="llama-3.1-8b-instant")
        oc = OpenAICompatibleClient("http://127.0.0.1:1234/v1", "local-m")
        ok = OmniKeyClient(api_key="ok_test_key")
        ol = OllamaClient(model="qwen2.5-coder:7b")
        res = ResilientLLMClient([g, ol])

        for c in (g, oc, ok, ol, res):
            self.assertIsNot(type(c).generate_json, BaseLLMClient.generate_json)
            self.assertIsNot(type(c).is_available, BaseLLMClient.is_available)

        self.assertTrue(g.supports_tools())
        self.assertTrue(oc.supports_tools())
        self.assertIsNone(oc._next_fallback_model("local-m"))
        self.assertIsNotNone(g._next_fallback_model("nonexistent-model"))

    def test_native_jury_runs_end_to_end_without_docker(self):
        import json
        from unittest.mock import patch

        from cli.ui_server import _ensure_import_paths

        _ensure_import_paths()
        from services.arcgen_service.app.jury.case import normalization_case
        from services.arcgen_service.app.jury.models import JurorSpec, load_rubric
        from services.arcgen_service.app.jury.panel import AdkJuryPanel
        from services.arcgen_service.app.schemas.requirements import (
            NormalizedRequirement,
            RequirementType,
            SRSDocument,
        )

        raw = "Users place orders.\nHandle 200 rps."
        srs = SRSDocument(
            project_name="Orders",
            functional_requirements=[NormalizedRequirement(req_id="FR-001", raw_text="Place orders", req_type=RequirementType.FUNCTIONAL)],
            asrs=[NormalizedRequirement(req_id="ASR-001", raw_text="200 rps", req_type=RequirementType.ARCHITECTURALLY_SIGNIFICANT)],
        )
        rubric = load_rubric()
        cp = rubric.checkpoints["normalization"]
        case = normalization_case(raw, srs, cp, seed=1)
        seats = [
            ("Juror 1", JurorSpec(model="openai/gpt-oss-20b", family="openai", provider="groq", fmt="json"), case),
            ("Juror 2", JurorSpec(model="llama-3.3-70b-versatile", family="llama", provider="groq", fmt="json"), case),
        ]
        panel = AdkJuryPanel(rubric=rubric, is_cloud=True, api_keys={"groq": "gsk_test"})

        class _Resp:
            status_code = 200
            text = ""

            def json(self):
                return {
                    "choices": [{
                        "message": {
                            "content": json.dumps({
                                "answers": [
                                    {"item": "N1", "verdict": "yes", "cite": [], "reason": "ok"},
                                    {"item": "N2", "verdict": "yes", "cite": [], "reason": "ok"},
                                    {"item": "N3", "verdict": "yes", "cite": [], "reason": "ok"},
                                ]
                            })
                        }
                    }]
                }

        emitted = []
        with patch("services.arcgen_service.app.jury.panel.HAS_GOOGLE_ADK", False), \
             patch("services.arcgen_service.app.jury.panel.InMemoryRunner", None), \
             patch("services.arcgen_service.app.jury.panel.requests.post", return_value=_Resp()):
            verdicts = panel.judge("normalization", seats, lambda v: emitted.append(v))

        self.assertEqual(len(verdicts), 2)
        self.assertTrue(all(v.ok for v in verdicts))
        self.assertEqual(len(emitted), 2)


if __name__ == "__main__":
    unittest.main()
