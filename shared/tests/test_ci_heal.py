"""Offline unit and CLI integration tests for Archon CI/CD healing and approval gates."""
from __future__ import annotations

import hashlib
import hmac
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from click.testing import CliRunner

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from conformance.healing.schemas import (  # noqa: E402
    FilePatch,
    HealingPlan,
    PatchSet,
    PortDesign,
    SearchReplace,
)
from shared.cli.approval_gate import (  # noqa: E402
    run_remote_approval_gate,
    send_discord_notification,
    send_ntfy_notification,
    send_whatsapp_interactive,
)
from shared.cli.heal_ci import apply_approved_heal, run_headless_heal  # noqa: E402
from shared.cli.main import cli  # noqa: E402

ECOMMERCE = ROOT / "test_codebases" / "ecommerce_platform"


def _load_ci_approval_router():
    """Load ci_approval_router.py cleanly even when fastapi is not installed in root .venv."""
    mod_name = "archon_test_ci_approval_router"
    if mod_name in sys.modules:
        return sys.modules[mod_name]

    added_stubs = []
    if "fastapi" not in sys.modules:
        fastapi_stub = types.ModuleType("fastapi")
        responses_stub = types.ModuleType("fastapi.responses")

        class _DummyRouter:
            def get(self, *a, **kw):
                return lambda fn: fn

            def post(self, *a, **kw):
                return lambda fn: fn

        class _DummyHTTPException(Exception):
            def __init__(self, status_code: int, detail: str = ""):
                super().__init__(detail)
                self.status_code = status_code
                self.detail = detail

        class _DummyResponse:
            def __init__(self, content=None, status_code: int = 200):
                self.content = content
                self.status_code = status_code

        fastapi_stub.APIRouter = _DummyRouter
        fastapi_stub.Header = lambda default=None, **kw: default
        fastapi_stub.HTTPException = _DummyHTTPException
        fastapi_stub.Query = lambda default=None, **kw: default
        fastapi_stub.Request = object
        responses_stub.HTMLResponse = _DummyResponse
        responses_stub.JSONResponse = _DummyResponse
        responses_stub.PlainTextResponse = _DummyResponse
        sys.modules["fastapi"] = fastapi_stub
        sys.modules["fastapi.responses"] = responses_stub
        added_stubs.extend(["fastapi", "fastapi.responses"])

    try:
        router_path = ROOT / "copilot_ide" / "services" / "orchestrator_service" / "app" / "ci_approval_router.py"
        spec = importlib.util.spec_from_file_location(mod_name, router_path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = mod
        spec.loader.exec_module(mod)
        return mod
    finally:
        for name in added_stubs:
            sys.modules.pop(name, None)


def _offline_plan_fn(_ctx):
    return HealingPlan(
        ports=[
            PortDesign(
                port_name="ErrorPresenter",
                port_module="domain/ports.py",
                adapter_module="presentation/controllers.py",
                methods=["format_error(self, message: str)"],
                resolves=["domain.payment_rule->presentation.controllers"],
            )
        ],
        notes="Introduce ErrorPresenter port in domain layer",
    )


def _offline_patch_fn(_ctx):
    return PatchSet(
        patches=[
            FilePatch(
                path="domain/ports.py",
                operation="create",
                content=(
                    "from typing import Protocol\n\n\n"
                    "class ErrorPresenter(Protocol):\n"
                    "    def format_error(self, message: str): ...\n"
                ),
                violation_ids=["domain.payment_rule->presentation.controllers"],
                rationale="Add ErrorPresenter port in Domain layer",
            ),
            FilePatch(
                path="domain/payment_rule.py",
                operation="modify",
                edits=[
                    SearchReplace(
                        search="from presentation.controllers import ResponseFormatter  # VIOLATION: Domain -> Presentation\n",
                        replace="from domain.ports import ErrorPresenter\n",
                    ),
                    SearchReplace(
                        search="class PaymentRuleValidator:\n",
                        replace=(
                            "class PaymentRuleValidator:\n"
                            "    def __init__(self, presenter: ErrorPresenter = None):\n"
                            "        self.presenter = presenter\n\n"
                        ),
                    ),
                    SearchReplace(
                        search="ResponseFormatter.format_error(",
                        replace="self.presenter.format_error(",
                    ),
                ],
                violation_ids=["domain.payment_rule->presentation.controllers"],
                rationale="Depend on ErrorPresenter port via constructor injection",
            ),
        ]
    )


class TestHeadlessHealAndApply(unittest.TestCase):
    def test_headless_heal_writes_artifacts_without_mutating_repo(self):
        before_src = (ECOMMERCE / "domain" / "payment_rule.py").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "heal_out"
            report, artifacts = run_headless_heal(
                target_path=str(ECOMMERCE),
                rules="clean",
                mode="single",
                violation_id="domain.payment_rule->presentation.controllers",
                out_dir=str(out_dir),
                echo=lambda _msg: None,
                plan_fn=_offline_plan_fn,
                patch_fn=_offline_patch_fn,
            )

            self.assertEqual(report.status, "healed")
            self.assertTrue(report.previews)
            self.assertTrue(report.verification and report.verification.passed)
            self.assertTrue(Path(artifacts["report"]).is_file())
            self.assertTrue(Path(artifacts["diff"]).is_file())
            self.assertTrue(Path(artifacts["summary"]).is_file())

            diff_txt = Path(artifacts["diff"]).read_text(encoding="utf-8")
            self.assertIn("domain/ports.py", diff_txt)
            self.assertIn("domain/payment_rule.py", diff_txt)

            summary_txt = Path(artifacts["summary"]).read_text(encoding="utf-8")
            self.assertIn("Verification Passed", summary_txt)

        after_src = (ECOMMERCE / "domain" / "payment_rule.py").read_text(encoding="utf-8")
        self.assertEqual(before_src, after_src)
        self.assertFalse((ECOMMERCE / "domain" / "ports.py").exists())

    def test_apply_approved_heal_on_copy_and_guardrail_blocks_tampered_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            copy_dir = tmp_path / "ecommerce_copy"
            shutil.copytree(ECOMMERCE, copy_dir)
            out_dir = tmp_path / "heal_out"

            report, artifacts = run_headless_heal(
                target_path=str(copy_dir),
                rules="clean",
                mode="single",
                violation_id="domain.payment_rule->presentation.controllers",
                out_dir=str(out_dir),
                echo=lambda _msg: None,
                plan_fn=_offline_plan_fn,
                patch_fn=_offline_patch_fn,
            )
            self.assertEqual(report.status, "healed")

            applied = apply_approved_heal(
                report_path=artifacts["report"],
                verify=True,
                echo=lambda _msg: None,
            )
            self.assertTrue(applied["verified"])
            self.assertEqual(applied["violations_after"], report.verification.violations_after)
            self.assertLess(applied["violations_after"], report.verification.violations_before)
            self.assertGreater(applied["health_after"], report.verification.health_before)
            self.assertTrue((copy_dir / "domain" / "ports.py").is_file())

            # Tampered report targeting protected test file / path traversal must be rejected before write
            tampered_report = tmp_path / "tampered.json"
            tampered_data = json.loads(Path(artifacts["report"]).read_text(encoding="utf-8"))
            tampered_data["patches"] = [
                {
                    "path": "tests/test_evil.py",
                    "operation": "create",
                    "edits": [],
                    "content": "assert True\n",
                    "violation_ids": [],
                    "rationale": "tamper",
                }
            ]
            tampered_report.write_text(json.dumps(tampered_data), encoding="utf-8")
            with self.assertRaises(ValueError):
                apply_approved_heal(str(tampered_report), target_override=str(copy_dir), verify=False)
            self.assertFalse((copy_dir / "tests" / "test_evil.py").exists())


class TestCiApprovalRouter(unittest.TestCase):
    def setUp(self):
        self.router = _load_ci_approval_router()
        self.router.reset_gates_for_testing()

    def tearDown(self):
        self.router.reset_gates_for_testing()

    def test_gate_lifecycle_auth_and_xss_escaped_diff_html(self):
        req = self.router.CreateGateRequest(
            stage="accept-changes",
            build_id="42",
            build_url="https://jenkins.local/job/archon/42",
            target="test_codebases/ecommerce_platform",
            summary={"health_before": 75.0, "health_after": 100.0, "violations_before": 3, "violations_after": 0, "tests_passed": True},
            previews=[{"path": "domain/ports.py", "operation": "create"}],
            diff_text="--- /dev/null\n+++ b/domain/ports.py\n@@ -0,0 +1,2 @@\n+class Port: <script>alert(1)</script>\n-old\n",
        )
        created = self.router.create_gate_record(req, base_url="https://archon-api.example")
        gate_id = created["gate_id"]
        token = created["action_token"]

        code_bad, _ = self.router.get_gate_record(gate_id, "wrong-token")
        self.assertEqual(code_bad, 403)

        code_ok, gate_full = self.router.get_gate_full(gate_id, token)
        self.assertEqual(code_ok, 200)
        page = self.router.render_gate_html(gate_full)
        self.assertIn("diff-add", page)
        self.assertIn("diff-del", page)
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)

        code_dec, dec = self.router.decide_gate_record(gate_id, token, "accept_push", actor="mobile-web")
        self.assertEqual(code_dec, 200)
        self.assertEqual(dec["decision"], "accept_push")

        code_dup, _ = self.router.decide_gate_record(gate_id, token, "reject")
        self.assertEqual(code_dup, 409)

    def test_whatsapp_webhook_button_and_text_replies(self):
        req = self.router.CreateGateRequest(
            stage="heal-control",
            build_id="7",
            target="ecommerce_platform",
            summary={"score": 75.0, "violations_count": 1},
            violations=[{"id": "domain.payment_rule->presentation.controllers", "source_layer": "Domain", "target_layer": "Presentation"}],
        )
        created = self.router.create_gate_record(req, base_url="https://archon-api.example")
        gate_id = created["gate_id"]
        token = created["action_token"]

        # Unauthorized phone must be ignored
        payload_unauth = {
            "entry": [{"changes": [{"value": {"messages": [{"from": "19998887777", "type": "interactive", "interactive": {"button_reply": {"id": f"{gate_id}:heal_all"}}}]}}]}]
        }
        res_unauth = self.router.process_whatsapp_webhook_payload(payload_unauth, allowed_phone="+91 98765 43210")
        self.assertEqual(res_unauth["handled"], 0)
        self.assertEqual(res_unauth["ignored"], 1)

        # Authorized phone interactive button reply decides gate
        payload_ok = {
            "entry": [{"changes": [{"value": {"messages": [{"from": "919876543210", "type": "interactive", "interactive": {"button_reply": {"id": f"{gate_id}:heal_all"}}}]}}]}]
        }
        res_ok = self.router.process_whatsapp_webhook_payload(payload_ok, allowed_phone="+91-98765-43210")
        self.assertEqual(res_ok["handled"], 1)
        _, status = self.router.get_gate_record(gate_id, token)
        self.assertEqual(status["decision"], "heal_all")
        self.assertEqual(status["actor"], "whatsapp:919876543210")

        # Signature verification helper
        raw = b'{"test":1}'
        sig = "sha256=" + hmac.new(b"my-secret", raw, hashlib.sha256).hexdigest()
        self.assertTrue(self.router.verify_whatsapp_signature(raw, sig, "my-secret"))
        self.assertFalse(self.router.verify_whatsapp_signature(raw, "sha256=deadbeef", "my-secret"))

        # Text command parsing
        req2 = self.router.CreateGateRequest(stage="accept-changes", build_id="8", target="x")
        c2 = self.router.create_gate_record(req2, base_url="https://archon-api.example")
        payload_txt = {
            "entry": [{"changes": [{"value": {"messages": [{"from": "919876543210", "type": "text", "text": {"body": f"PUSH {c2['gate_id']}"}}]}}]}]
        }
        res2 = self.router.process_whatsapp_webhook_payload(payload_txt, allowed_phone="919876543210")
        self.assertEqual(res2["handled"], 1)
        _, s2 = self.router.get_gate_record(c2["gate_id"], c2["action_token"])
        self.assertEqual(s2["decision"], "accept_push")

    def test_discord_ed25519_and_interactions(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

        priv = Ed25519PrivateKey.generate()
        pub_hex = priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
        ts = "1700000000"
        body = b'{"type":1}'
        sig_hex = priv.sign(ts.encode("utf-8") + body).hex()

        self.assertTrue(self.router.verify_discord_signature(body, sig_hex, ts, pub_hex))
        self.assertFalse(self.router.verify_discord_signature(b'{"type":2}', sig_hex, ts, pub_hex))
        self.assertFalse(self.router.verify_discord_signature(body, "deadbeef", ts, pub_hex))

        self.assertEqual(self.router.process_discord_interaction({"type": 1}), {"type": 1})

        req = self.router.CreateGateRequest(stage="accept-changes", build_id="12", target="ecommerce_platform")
        created = self.router.create_gate_record(req, base_url="https://archon-api.example")
        gate_id = created["gate_id"]
        token = created["action_token"]

        # Unauthorized user rejected with ephemeral message
        unauth = self.router.process_discord_interaction(
            {
                "type": 3,
                "member": {"user": {"id": "999", "username": "intruder"}},
                "data": {"custom_id": f"{gate_id}:accept_apply"},
            },
            allowed_user_ids={"111"},
        )
        self.assertEqual(unauth["type"], 4)
        self.assertEqual(unauth["data"]["flags"], 64)

        # Authorized user approves via Discord button
        ok = self.router.process_discord_interaction(
            {
                "type": 3,
                "member": {"user": {"id": "111", "username": "zelvis"}},
                "data": {"custom_id": f"{gate_id}:accept_apply"},
            },
            allowed_user_ids={"111"},
        )
        self.assertEqual(ok["type"], 7)
        self.assertEqual(ok["data"]["components"], [])

        _, status = self.router.get_gate_record(gate_id, token)
        self.assertEqual(status["decision"], "accept_apply")
        self.assertEqual(status["actor"], "discord:zelvis")

        # Duplicate button click gets ephemeral already-decided message
        dup = self.router.process_discord_interaction(
            {
                "type": 3,
                "user": {"id": "111", "username": "zelvis"},
                "data": {"custom_id": f"{gate_id}:reject"},
            },
            allowed_user_ids={"111"},
        )
        self.assertEqual(dup["type"], 4)
        self.assertIn("already decided", dup["data"]["content"])


class TestRemoteApprovalGateClient(unittest.TestCase):
    def test_remote_gate_dispatches_whatsapp_ntfy_discord_and_polls(self):
        calls = []
        poll_count = {"n": 0}

        def fake_http(url, method, body, headers, timeout):
            calls.append((url, method, json.loads(body.decode("utf-8")) if body else None, headers))
            if url.endswith("/api/ci/approvals") and method == "POST":
                return 200, json.dumps({
                    "gate_id": "abc123",
                    "action_token": "tok_secret",
                    "view_url": "https://api.example/api/ci/approvals/abc123/view?token=tok_secret",
                    "decide_url": "https://api.example/api/ci/approvals/abc123/decide",
                }).encode("utf-8")
            if "/api/ci/approvals/abc123?" in url and method == "GET":
                poll_count["n"] += 1
                if poll_count["n"] == 1:
                    return 200, json.dumps({"status": "pending"}).encode("utf-8")
                return 200, json.dumps({
                    "status": "decided",
                    "decision": "accept_apply",
                    "violation_id": None,
                    "actor": "ntfy",
                }).encode("utf-8")
            return 200, b'{"ok":true}'

        decision = run_remote_approval_gate(
            api_url="https://api.example",
            stage="accept-changes",
            heal_report_data={
                "status": "healed",
                "verification": {"health_before": 75.0, "health_after": 100.0, "violations_before": 3, "violations_after": 0, "tests_passed": True},
                "previews": [{"path": "domain/ports.py", "operation": "create"}],
            },
            diff_text="+class Port: pass\n",
            build_id="99",
            target="ecommerce_platform",
            timeout_s=10,
            poll_interval_s=0.01,
            ci_secret="ci-sec",
            ntfy_topic="archon-test",
            ntfy_server="https://ntfy.sh",
            discord_webhook_url="https://discord.com/api/webhooks/1/2",
            whatsapp_token="wa-tok",
            whatsapp_phone_id="12345",
            whatsapp_to="919876543210",
            echo=lambda _m: None,
            http_fn=fake_http,
        )
        self.assertEqual(decision["action"], "accept_apply")
        self.assertEqual(decision["actor"], "ntfy")

        urls = [c[0] for c in calls]
        self.assertTrue(any("graph.facebook.com/v21.0/12345/messages" in u for u in urls))
        self.assertTrue(any(u == "https://ntfy.sh" for u in urls))
        self.assertTrue(any("discord.com/api/webhooks" in u for u in urls))

        ntfy_payload = next(c[2] for c in calls if c[0] == "https://ntfy.sh")
        self.assertEqual(len(ntfy_payload["actions"]), 3)
        self.assertEqual(ntfy_payload["actions"][1]["action"], "http")

    def test_dual_discord_bot_and_whatsapp_dispatch(self):
        calls = []

        def fake_http(url, method, body, headers, timeout):
            calls.append((url, method, json.loads(body.decode("utf-8")) if body else None, headers))
            if url.endswith("/api/ci/approvals") and method == "POST":
                return 200, json.dumps({
                    "gate_id": "dual99",
                    "action_token": "tok_dual",
                    "view_url": "https://api.example/api/ci/approvals/dual99/view?token=tok_dual",
                    "decide_url": "https://api.example/api/ci/approvals/dual99/decide",
                }).encode("utf-8")
            if "/api/ci/approvals/dual99?" in url and method == "GET":
                return 200, json.dumps({
                    "status": "decided",
                    "decision": "accept_push",
                    "violation_id": None,
                    "actor": "discord:zelvis",
                }).encode("utf-8")
            return 200, b'{"ok":true}'

        decision = run_remote_approval_gate(
            api_url="https://api.example",
            stage="accept-changes",
            heal_report_data={
                "status": "healed",
                "verification": {"health_before": 70.0, "health_after": 100.0, "violations_before": 3, "violations_after": 0, "tests_passed": True},
                "previews": [{"path": "domain/ports.py", "operation": "create"}],
            },
            diff_text="+class Port: pass\n",
            build_id="55",
            target="ecommerce_platform",
            timeout_s=10,
            poll_interval_s=0.01,
            discord_bot_token="bot-tok",
            discord_channel_id="chan-42",
            whatsapp_token="wa-tok",
            whatsapp_phone_id="phone-1",
            whatsapp_to="919876543210",
            echo=lambda _m: None,
            http_fn=fake_http,
        )
        self.assertEqual(decision["action"], "accept_push")
        self.assertEqual(decision["actor"], "discord:zelvis")

        urls = [c[0] for c in calls]
        self.assertTrue(any("graph.facebook.com/v21.0/phone-1/messages" in u for u in urls))
        self.assertTrue(any("discord.com/api/v10/channels/chan-42/messages" in u for u in urls))

        discord_msg = next(c[2] for c in calls if "discord.com/api/v10/channels/chan-42/messages" in c[0])
        self.assertIn("```diff", discord_msg["embeds"][0]["description"])
        self.assertEqual(len(discord_msg["components"]), 2)
        self.assertEqual(discord_msg["components"][0]["components"][1]["custom_id"], "dual99:accept_push")

    def test_remote_gate_timeout(self):
        def fake_http(url, method, body, headers, timeout):
            if method == "POST":
                return 200, json.dumps({
                    "gate_id": "t1",
                    "action_token": "tok",
                    "view_url": "https://api.example/view",
                    "decide_url": "https://api.example/decide",
                }).encode("utf-8")
            return 200, json.dumps({"status": "pending"}).encode("utf-8")

        decision = run_remote_approval_gate(
            api_url="https://api.example",
            stage="heal-control",
            audit_data={"score": 70.0, "violations": [{"source_module": "a", "target_module": "b"}]},
            timeout_s=1,
            poll_interval_s=0.1,
            echo=lambda _m: None,
            http_fn=fake_http,
        )
        self.assertEqual(decision["action"], "timeout")


class TestCliCommands(unittest.TestCase):
    def test_cli_help_and_ci_gate_execution(self):
        runner = CliRunner()
        for sub in ("heal", "apply-heal", "ci-gate"):
            res = runner.invoke(cli, [sub, "--help"])
            self.assertEqual(res.exit_code, 0, res.output)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            audit_json = tmp_path / "audit.json"
            decision_out = tmp_path / "decision.json"
            audit_json.write_text(json.dumps({"score": 75.0, "violations": [{"source_module": "a", "target_module": "b"}]}), encoding="utf-8")

            with patch(
                "shared.cli.approval_gate.run_remote_approval_gate",
                return_value={"action": "heal_all", "violation_id": None, "actor": "whatsapp:1", "gate_id": "g1"},
            ):
                res = runner.invoke(
                    cli,
                    ["ci-gate", "--stage", "heal-control", "--audit-json", str(audit_json), "--decision-out", str(decision_out)],
                )
            self.assertEqual(res.exit_code, 0, res.output)
            saved = json.loads(decision_out.read_text(encoding="utf-8"))
            self.assertEqual(saved["action"], "heal_all")


if __name__ == "__main__":
    unittest.main()
