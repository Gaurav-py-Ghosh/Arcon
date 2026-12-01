"""Offline unit tests for Archon interactive Claude Code-style CLI (`shared/cli/tui.py`)."""
from __future__ import annotations

import json
import sys
import unittest
from io import StringIO
from pathlib import Path
from urllib.parse import parse_qs

from rich.console import Console

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shared.cli.tui import (  # noqa: E402
    REPO_ROOT,
    SLASH_COMMANDS,
    ArchonTuiSession,
    fetch_available_models,
    parse_sse_token_line,
    probe_local_services,
    run_audit_action,
    trigger_jenkins_build,
)


class TestArchonTui(unittest.TestCase):
    def test_session_defaults_and_slash_commands(self):
        root_session = ArchonTuiSession.create_default(str(REPO_ROOT))
        self.assertEqual(root_session.blueprint, "archon")

        other_session = ArchonTuiSession.create_default("/tmp")
        self.assertEqual(other_session.blueprint, "clean")

        home_session = ArchonTuiSession.create_default(str(Path.home()))
        self.assertEqual(Path(home_session.target_path).resolve(), REPO_ROOT.resolve())
        self.assertEqual(home_session.blueprint, "archon")

        for cmd in ("/menu", "/audit", "/heal", "/diff", "/target", "/blueprint", "/model", "/jenkins", "/status", "/ide", "/exit"):
            self.assertIn(cmd, SLASH_COMMANDS)

    def test_parse_sse_token_line(self):
        self.assertEqual(parse_sse_token_line('data: {"token": "hello"}'), ("hello", None, False))
        self.assertEqual(parse_sse_token_line('data: {"error": "boom"}'), (None, "boom", False))
        self.assertEqual(parse_sse_token_line('data: {"done": true}'), (None, None, True))
        self.assertEqual(parse_sse_token_line(""), (None, None, False))
        self.assertEqual(parse_sse_token_line("data: not-json"), (None, None, False))

    def test_probe_local_services_and_models(self):
        def fake_probe(url: str, _timeout: float):
            if ":8000/health" in url or ":8088/api/json" in url:
                return True, 200, "{}"
            if ":8000/api/models" in url:
                return True, 200, json.dumps({"models": ["openai/gpt-oss-120b", "gemma3:4b"]})
            return False, None, ""

        services = probe_local_services(probe_fn=fake_probe)
        by_name = {s["name"]: s for s in services}
        self.assertTrue(by_name["Orchestrator"]["up"])
        self.assertTrue(by_name["Jenkins CI"]["up"])
        self.assertFalse(by_name["ArcGen"]["up"])

        models = fetch_available_models("http://127.0.0.1:8000", probe_fn=fake_probe)
        self.assertEqual(models[0], "openai/gpt-oss-120b")

        fallback = fetch_available_models("http://127.0.0.1:8000", probe_fn=lambda _u, _t: (False, None, ""))
        self.assertEqual(fallback, ["gemma3:4b"])

    def test_trigger_jenkins_build_payload(self):
        captured = {}

        def fake_post(url: str, body: bytes, headers: dict):
            captured["url"] = url
            captured["params"] = parse_qs(body.decode("utf-8"))
            captured["headers"] = headers
            return 201, "Queued"

        ok, msg = trigger_jenkins_build(
            jenkins_url="http://127.0.0.1:8088",
            target_path=str(REPO_ROOT / "test_codebases" / "ecommerce_platform"),
            ruleset="clean",
            http_post=fake_post,
        )
        self.assertTrue(ok)
        self.assertEqual(msg, "Queued")
        self.assertEqual(captured["url"], "http://127.0.0.1:8088/job/archon-audit-heal/buildWithParameters")
        self.assertEqual(captured["params"]["TARGET_PATH"], ["test_codebases/ecommerce_platform"])
        self.assertEqual(captured["params"]["RULESET"], ["clean"])
        self.assertEqual(captured["params"]["APPROVAL_CHANNEL"], ["auto"])

    def test_run_audit_action_on_ecommerce_and_archon_self(self):
        buf = StringIO()
        console = Console(file=buf, force_terminal=False, width=100)

        demo = ArchonTuiSession(
            target_path=str(REPO_ROOT / "test_codebases" / "ecommerce_platform"),
            blueprint="clean",
        )
        res_demo = run_audit_action(demo, console)
        self.assertEqual(res_demo["status"], "success")
        self.assertEqual(len(res_demo["violations"]), 4)

        self_sess = ArchonTuiSession.create_default(str(REPO_ROOT))
        res_self = run_audit_action(self_sess, console)
        self.assertEqual(res_self["status"], "success")
        self.assertEqual(len(res_self["violations"]), 0)
        self.assertEqual(float(res_self["metrics"]["healthScore"]), 100.0)

    def test_should_auto_trigger_jenkins_guards(self):
        import os
        import sys
        from unittest.mock import patch
        from shared.cli.tui import should_auto_trigger_jenkins

        # Inside unittest/pytest it must be suppressed
        self.assertFalse(should_auto_trigger_jenkins())

        clean_env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("ARCHON_SKIP_JENKINS_TRIGGER", "ARCHON_AUTO_JENKINS", "BUILD_NUMBER", "JENKINS_HOME", "JENKINS_URL", "PYTEST_CURRENT_TEST")
        }
        with patch.dict(os.environ, clean_env, clear=True):
            with patch.dict(sys.modules, {k: v for k, v in sys.modules.items() if k != "unittest"}, clear=True):
                self.assertTrue(should_auto_trigger_jenkins())
            with patch.dict(os.environ, {"ARCHON_SKIP_JENKINS_TRIGGER": "1"}, clear=False):
                self.assertFalse(should_auto_trigger_jenkins())
            with patch.dict(os.environ, {"BUILD_NUMBER": "7"}, clear=False):
                self.assertFalse(should_auto_trigger_jenkins())


if __name__ == "__main__":
    unittest.main()
