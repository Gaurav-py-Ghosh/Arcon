"""Offline unit & integration tests for Milestone 2: Coding Agent Harness, Fallback Parser, Conformance Guard, Undo & Unified Routes."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class TestDiffEngineAndTextParser(unittest.TestCase):
    def test_three_tier_search_replace_matching(self):
        from conformance.agent_harness import apply_diff_blocks, parse_diff_blocks

        src = (
            "class Calc:\n"
            "    def add(self, a, b):\n"
            "        # legacy\n"
            "        return a + b\n"
        )
        # Tier 2 indentation-tolerant match (0 leading indent in SEARCH block)
        diff = (
            "<<<<<<< SEARCH\n"
            "def add(self, a, b):\n"
            "    # legacy\n"
            "    return a + b\n"
            "=======\n"
            "def add(self, a, b):\n"
            "    return int(a) + int(b)\n"
            ">>>>>>> REPLACE"
        )
        self.assertEqual(len(parse_diff_blocks(diff)), 1)
        ok, updated, count, errs = apply_diff_blocks(src, diff)
        self.assertTrue(ok, errs)
        self.assertEqual(count, 1)
        self.assertIn("    def add(self, a, b):\n        return int(a) + int(b)", updated)

    def test_xml_and_bare_diff_action_parsing(self):
        from conformance.agent_harness import parse_text_actions, strip_action_blocks

        reply = (
            "Let me inspect and update the helper.\n"
            '<read_file path="app.py" start_line="1" end_line="50" />\n'
            '<write_file path="utils/math.py">def double(x):\n    return x * 2\n</write_file>\n'
            "<run_command reason=\"Run unit tests\">pytest -q</run_command>"
        )
        actions = parse_text_actions(reply)
        self.assertEqual([a["name"] for a in actions], ["read_file", "write_file", "run_command"])
        self.assertEqual(actions[1]["arguments"]["path"], "utils/math.py")
        self.assertIn("def double(x):", actions[1]["arguments"]["content"])
        self.assertEqual(actions[2]["arguments"]["command"], "pytest -q")
        self.assertEqual(strip_action_blocks(reply), "Let me inspect and update the helper.")


class TestHarnessModesConformanceAndUndo(unittest.TestCase):
    def test_native_tool_loop_approval_apply_and_undo(self):
        from conformance.agent_harness import apply_patches_with_undo, run_agent_turn, undo_last_turn

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            target = ws / "hello.py"
            target.write_text("GREETING = 'hi'\n", encoding="utf-8")

            step_counter = {"n": 0}

            async def fake_step(**_kwargs):
                step_counter["n"] += 1
                if step_counter["n"] == 1:
                    return {
                        "content": "",
                        "used_native_tools": True,
                        "tool_calls": [
                            {"id": "c1", "name": "read_file", "arguments": {"path": "hello.py"}},
                        ],
                    }
                if step_counter["n"] == 2:
                    return {
                        "content": "",
                        "used_native_tools": True,
                        "tool_calls": [
                            {
                                "id": "c2",
                                "name": "edit_file",
                                "arguments": {
                                    "path": "hello.py",
                                    "diff_or_content": "<<<<<<< SEARCH\nGREETING = 'hi'\n=======\nGREETING = 'hello'\n>>>>>>> REPLACE",
                                },
                            },
                            {
                                "id": "c3",
                                "name": "write_file",
                                "arguments": {"path": "notes.txt", "content": "created note\n"},
                            },
                        ],
                    }
                return {"content": "Updated hello.py and added notes.txt.", "tool_calls": [], "used_native_tools": True}

            res = asyncio.run(
                run_agent_turn(
                    workspace=ws,
                    messages=[{"role": "user", "content": "Update greeting and add notes.txt"}],
                    permission_mode="approval",
                    step_runner=fake_step,
                )
            )
            self.assertFalse(res.applied)
            self.assertEqual(len(res.patches), 2)
            # Disk unchanged in approval mode
            self.assertEqual(target.read_text(encoding="utf-8"), "GREETING = 'hi'\n")
            self.assertFalse((ws / "notes.txt").exists())

            cp = apply_patches_with_undo(ws, res.patches, summary="Accept changes")
            self.assertIsNotNone(cp)
            self.assertEqual(target.read_text(encoding="utf-8"), "GREETING = 'hello'\n")
            self.assertTrue((ws / "notes.txt").is_file())

            reverted = undo_last_turn(ws, checkpoint_id=cp.id if cp else None)
            self.assertIsNotNone(reverted)
            self.assertEqual(target.read_text(encoding="utf-8"), "GREETING = 'hi'\n")
            self.assertFalse((ws / "notes.txt").exists())

    def test_local_http400_native_tools_fallback_and_xml_edit(self):
        from conformance.agent_harness import run_agent_turn

        calls_seen = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8"))
            calls_seen.append("tools" in body)
            if "tools" in body:
                return httpx.Response(400, json={"error": {"message": "registry.ollama.ai/tiny:4b does not support tools"}})
            return httpx.Response(
                200,
                json={
                    "message": {
                        "role": "assistant",
                        "content": (
                            "Updated app.py cleanly.\n"
                            '<write_file path="app.py">VALUE = 42\n</write_file>'
                        ),
                    }
                },
            )

        transport = httpx.MockTransport(handler)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            ws = root / "ws"
            ws.mkdir()
            (ws / "app.py").write_text("VALUE = 1\n", encoding="utf-8")

            with patch.dict(os.environ, {"ARCHON_HOME": str(home), "ARCHON_AUTH_REQUIRED": "0"}, clear=False):
                res = asyncio.run(
                    run_agent_turn(
                        workspace=ws,
                        messages=[{"role": "user", "content": "Set VALUE to 42"}],
                        model_spec="tiny:4b",
                        permission_mode="auto_edit",
                        transport=transport,
                        home=home,
                    )
                )
            self.assertEqual(calls_seen, [True, False])
            self.assertTrue(res.applied)
            self.assertEqual((ws / "app.py").read_text(encoding="utf-8"), "VALUE = 42\n")

    def test_live_conformance_guard_triggers_self_repair(self):
        from conformance.agent_harness import run_agent_turn

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / "domain").mkdir()
            (ws / "presentation").mkdir()
            (ws / "domain" / "order.py").write_text("class Order:\n    pass\n", encoding="utf-8")
            (ws / "presentation" / "views.py").write_text("def render():\n    return 'ok'\n", encoding="utf-8")

            turn_idx = {"n": 0}

            async def self_repair_step(messages, **_kwargs):
                turn_idx["n"] += 1
                if turn_idx["n"] == 1:
                    # Introduces forbidden Domain -> Presentation import
                    return {
                        "content": (
                            "Added rendering helper.\n"
                            '<write_file path="domain/order.py">from presentation.views import render\n\nclass Order:\n    pass\n</write_file>'
                        ),
                        "tool_calls": [],
                        "used_native_tools": False,
                    }
                # Check that conformance guard alert reached the model
                last_user = messages[-1]["content"]
                self.assertIn("CONFORMANCE GUARD ALERT", last_user)
                return {
                    "content": (
                        "Refactored domain/order.py to stay pure Domain.\n"
                        '<write_file path="domain/order.py">class Order:\n    def summary(self):\n        return "ok"\n</write_file>'
                    ),
                    "tool_calls": [],
                    "used_native_tools": False,
                }

            res = asyncio.run(
                run_agent_turn(
                    workspace=ws,
                    messages=[{"role": "user", "content": "Add order summary"}],
                    permission_mode="auto_edit",
                    blueprint="clean",
                    step_runner=self_repair_step,
                )
            )
            self.assertEqual(turn_idx["n"], 2)
            self.assertTrue(res.applied)
            self.assertIsNotNone(res.conformance)
            self.assertEqual(res.conformance["score"], 100.0)
            self.assertEqual(res.conformance["violations"], [])


class TestOrchestratorHarnessAndUndoRoutes(unittest.TestCase):
    def test_apply_batch_undo_and_tui_mode_cycle(self):
        from fastapi.testclient import TestClient

        from cli.tui import ArchonTuiSession, cycle_permission_mode
        from cli.ui_server import build_unified_app

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            ws = root / "app_ws"
            ws.mkdir()
            (ws / "main.py").write_text("x = 1\n", encoding="utf-8")

            with patch.dict(os.environ, {"ARCHON_HOME": str(home), "ARCHON_AUTH_REQUIRED": "0"}, clear=False):
                sess = ArchonTuiSession(target_path=str(ws), blueprint="clean")
                self.assertEqual(sess.permission_mode, "approval")
                self.assertEqual(cycle_permission_mode(sess), "auto_edit")
                self.assertEqual(cycle_permission_mode(sess), "full_auto")
                self.assertEqual(cycle_permission_mode(sess), "approval")

                app = build_unified_app(workspace=ws)
                with TestClient(app) as client:
                    r_batch = client.post(
                        "/api/agent/apply-batch",
                        json={
                            "summary": "Batch edit",
                            "patches": [
                                {"path": "main.py", "before": "x = 1\n", "after": "x = 99\n", "operation": "modify"},
                                {"path": "sub/new.py", "before": "", "after": "y = 2\n", "operation": "create"},
                            ],
                        },
                    )
                    self.assertEqual(r_batch.status_code, 200)
                    undo_id = r_batch.json()["undo_id"]
                    self.assertTrue(undo_id)
                    self.assertEqual((ws / "main.py").read_text(encoding="utf-8"), "x = 99\n")
                    self.assertTrue((ws / "sub" / "new.py").is_file())

                    r_undo = client.post("/api/agent/undo", json={"undo_id": undo_id})
                    self.assertEqual(r_undo.status_code, 200)
                    self.assertEqual((ws / "main.py").read_text(encoding="utf-8"), "x = 1\n")
                    self.assertFalse((ws / "sub" / "new.py").exists())


if __name__ == "__main__":
    unittest.main()
