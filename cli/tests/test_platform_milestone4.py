"""Offline unit & integration tests for Milestone 4: Workspace Init, Prompt/ArcGen Scaffolder, Undo & Auto-Contract Audit."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from click.testing import CliRunner

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class TestWorkspaceScaffolderAndCli(unittest.TestCase):
    def test_init_workspace_stacks_undo_and_cli_check(self):
        from cli.main import cli
        from conformance.agent_harness import undo_last_turn
        from conformance.scaffolder import init_workspace
        from conformance.studio.blueprints import validate_ruleset

        runner = CliRunner()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            with patch.dict(os.environ, {"ARCHON_HOME": str(home), "ARCHON_AUTH_REQUIRED": "0"}, clear=False):
                # 1. Python + Clean via CLI
                py_ws = root / "py_clean_app"
                cli_res = runner.invoke(cli, ["init", str(py_ws), "-b", "clean", "-s", "python", "-n", "BillingService"])
                self.assertEqual(cli_res.exit_code, 0, cli_res.output)
                self.assertTrue((py_ws / ".archon" / "ruleset.json").is_file())
                rs_py = json.loads((py_ws / ".archon" / "ruleset.json").read_text(encoding="utf-8"))
                self.assertEqual(validate_ruleset(rs_py), [])
                self.assertTrue((py_ws / "domain" / "entities.py").is_file())
                self.assertTrue((py_ws / "presentation" / "api.py").is_file())

                check_res = runner.invoke(cli, ["check", str(py_ws)])
                self.assertEqual(check_res.exit_code, 0, check_res.output)
                self.assertIn("100.0%", check_res.output)

                # Undo reverts starter files while keeping contract
                reverted = undo_last_turn(py_ws)
                self.assertIsNotNone(reverted)
                self.assertFalse((py_ws / "domain" / "entities.py").exists())
                self.assertTrue((py_ws / ".archon" / "ruleset.json").is_file())

                # 2. TypeScript + MVC
                ts_ws = root / "ts_mvc_app"
                res_ts = init_workspace(ts_ws, project_name="ShopUI", blueprint="mvc", stack="ts")
                self.assertEqual(res_ts.conformance["score"], 100.0)
                self.assertGreater(res_ts.conformance["checked_edges"], 0)
                self.assertEqual(res_ts.conformance["violations"], [])
                self.assertTrue((ts_ws / "tsconfig.json").is_file())
                self.assertTrue((ts_ws / "src" / "controllers" / "itemController.ts").is_file())

                check_ts = runner.invoke(cli, ["check", str(ts_ws)])
                self.assertEqual(check_ts.exit_code, 0, check_ts.output)

                # 3. Fullstack + Clean
                fs_ws = root / "fullstack_app"
                res_fs = init_workspace(fs_ws, project_name="Portal", blueprint="clean", stack="fullstack")
                self.assertEqual(res_fs.conformance["score"], 100.0)
                self.assertGreater(res_fs.conformance["checked_edges"], 0)
                self.assertEqual(res_fs.conformance["violations"], [])
                self.assertTrue((fs_ws / "backend" / "domain" / "entities.py").is_file())
                self.assertTrue((fs_ws / "frontend" / "src" / "presentation" / "AppView.tsx").is_file())

                # 4. Contract-only (none) + Layered
                none_ws = root / "contract_only"
                res_none = init_workspace(none_ws, project_name="BareApp", blueprint="layered", stack="none")
                self.assertEqual(res_none.created_files, [])
                rs_none = json.loads((none_ws / ".archon" / "ruleset.json").read_text(encoding="utf-8"))
                self.assertEqual(validate_ruleset(rs_none), [])
                self.assertEqual([l["name"] for l in rs_none["layers"]], ["Presentation", "Business", "DataAccess"])

    def test_prompt_scaffold_validation_and_violation_fallback(self):
        from conformance.scaffolder import init_workspace_async

        async def compliant_runner(**_kwargs):
            return {
                "content": json.dumps({
                    "project_name": "LedgerApp",
                    "files": {
                        "domain/ledger.py": "class LedgerEntry:\n    pass\n",
                        "application/ledger_service.py": "from domain.ledger import LedgerEntry\n\ndef record():\n    return LedgerEntry()\n",
                    },
                })
            }

        async def violating_runner(**_kwargs):
            return {
                "content": json.dumps({
                    "project_name": "BadApp",
                    "files": {
                        "infrastructure/db.py": "class DB:\n    pass\n",
                        "domain/ledger.py": "from infrastructure.db import DB\n\nclass LedgerEntry:\n    db = DB()\n",
                    },
                })
            }

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            with patch.dict(os.environ, {"ARCHON_HOME": str(home), "ARCHON_AUTH_REQUIRED": "0"}, clear=False):
                ws_ok = root / "ok_ws"
                res_ok = asyncio.run(
                    init_workspace_async(
                        ws_ok,
                        blueprint="clean",
                        stack="python",
                        prompt="Build a Ledger microservice",
                        step_runner=compliant_runner,
                        home=home,
                    )
                )
                self.assertTrue(res_ok.used_llm)
                self.assertEqual(res_ok.project_name, "LedgerApp")
                self.assertEqual(res_ok.conformance["score"], 100.0)
                self.assertEqual(res_ok.conformance["violations"], [])

                ws_bad = root / "fallback_ws"
                res_fb = asyncio.run(
                    init_workspace_async(
                        ws_bad,
                        project_name="SafeFallback",
                        blueprint="clean",
                        stack="python",
                        prompt="Build a Ledger microservice",
                        step_runner=violating_runner,
                        home=home,
                    )
                )
                self.assertFalse(res_fb.used_llm)
                self.assertEqual(res_fb.conformance["score"], 100.0)
                self.assertGreater(res_fb.conformance["checked_edges"], 0)
                self.assertEqual(res_fb.conformance["violations"], [])
                self.assertTrue((ws_bad / "domain" / "entities.py").is_file())


class TestPlatformInitEndpointAndArcGenSync(unittest.TestCase):
    def test_platform_init_route_with_arcgen_graph_and_audit(self):
        from fastapi.testclient import TestClient
        from cli.ui_server import build_unified_app

        arcgen_graph = {
            "project_name": "InvoiceFlow",
            "style": "Clean Architecture",
            "nodes": [
                {"node_id": "N1", "name": "InvoiceAPI", "node_type": "service", "layer": "Presentation", "description": "HTTP handlers"},
                {"node_id": "N2", "name": "CreateInvoice", "node_type": "service", "layer": "Application", "description": "Invoice workflow"},
                {"node_id": "N3", "name": "Invoice", "node_type": "module", "layer": "Domain", "description": "Core entity"},
                {"node_id": "N4", "name": "InvoiceRepo", "node_type": "module", "layer": "Infrastructure", "description": "Postgres storage"},
            ],
            "edges": [
                {"edge_id": "E1", "source": "N1", "target": "N2", "justification": "API delegates to use cases"},
                {"edge_id": "E2", "source": "N2", "target": "N3", "justification": "Use case creates entity"},
                {"edge_id": "E3", "source": "N4", "target": "N3", "justification": "Repository maps domain entity"},
            ],
        }

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            ws = root / "invoice_ws"
            ws.mkdir()

            with patch.dict(os.environ, {"ARCHON_HOME": str(home), "ARCHON_AUTH_REQUIRED": "0"}, clear=False):
                app = build_unified_app(workspace=ws)
                with TestClient(app) as client:
                    r_init = client.post(
                        "/api/platform/init",
                        json={
                            "target_path": str(ws),
                            "project_name": "InvoiceFlow",
                            "arcgen_graph": arcgen_graph,
                            "stack": "fullstack",
                        },
                    )
                    self.assertEqual(r_init.status_code, 200, r_init.text)
                    init_data = r_init.json()
                    self.assertEqual(init_data["blueprint_id"], "workspace")
                    self.assertEqual(init_data["conformance"]["score"], 100.0)
                    self.assertEqual(init_data["conformance"]["violations"], [])
                    self.assertTrue((ws / ".archon" / "ruleset.json").is_file())
                    self.assertTrue((ws / "backend" / "domain" / "entities.py").is_file())
                    self.assertTrue((ws / "frontend" / "src" / "presentation" / "AppView.tsx").is_file())

                    r_audit = client.post("/api/conformance/audit", json={"target_path": str(ws)})
                    self.assertEqual(r_audit.status_code, 200, r_audit.text)
                    audit_data = r_audit.json()
                    self.assertEqual(audit_data["blueprint"]["id"], "workspace")
                    self.assertEqual(audit_data["metrics"]["healthScore"], 100.0)
                    self.assertEqual(audit_data["metrics"]["totalViolations"], 0)
                    bp_ids = [b["id"] for b in audit_data["availableBlueprints"]]
                    self.assertEqual(bp_ids[0], "workspace")


if __name__ == "__main__":
    unittest.main()
