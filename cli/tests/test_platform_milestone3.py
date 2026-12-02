"""Offline unit & integration tests for Milestone 3: Polyglot Python + TypeScript/JavaScript Extraction & Conformance Guard."""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class TestPolyglotExtractionAndGraph(unittest.TestCase):
    def test_ts_tsconfig_aliases_barrels_comments_and_violation(self):
        from conformance.checker import check_architecture
        from conformance.extraction import scan_project_ast
        from conformance.graph import build_dependency_graph
        from conformance.layer_matching import resolve_layer_mapping

        ruleset_path = ROOT / "conformance" / "fixtures" / "clean_architecture.json"
        ruleset = json.loads(ruleset_path.read_text(encoding="utf-8"))

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / "tsconfig.json").write_text(
                (
                    "// TypeScript JSONC config with trailing commas\n"
                    "{\n"
                    '  "compilerOptions": {\n'
                    '    "baseUrl": ".",\n'
                    '    "paths": {\n'
                    '      "@/*": ["./src/*"],\n'
                    "    },\n"
                    "  },\n"
                    "}\n"
                ),
                encoding="utf-8",
            )
            (ws / "src" / "domain").mkdir(parents=True)
            (ws / "src" / "presentation").mkdir(parents=True)
            (ws / "src" / "application").mkdir(parents=True)

            (ws / "src" / "domain" / "index.ts").write_text(
                "export { Order } from './order';\n",
                encoding="utf-8",
            )
            (ws / "src" / "domain" / "order.ts").write_text(
                (
                    "// import { Ghost } from '../presentation/OrderPage';\n"
                    "/*\n"
                    " * import { AlsoIgnored } from '@/presentation/OrderPage';\n"
                    " */\n"
                    "import type { OrderViewProps } from '@/presentation/OrderPage';\n"
                    "import fs from 'node:fs/promises';\n"
                    "\n"
                    "export interface Order {\n"
                    "  id: string;\n"
                    "}\n"
                    "\n"
                    "export function buildOrder(): Order {\n"
                    "  return { id: 'o-1' };\n"
                    "}\n"
                ),
                encoding="utf-8",
            )
            (ws / "src" / "presentation" / "OrderPage.tsx").write_text(
                (
                    "import { useQuery } from '@tanstack/react-query';\n"
                    "import { io } from 'socket.io-client';\n"
                    "import { runUseCase } from '../application/orderService';\n"
                    "import './styles.css';\n"
                    "\n"
                    "export interface OrderViewProps { title: string; }\n"
                    "export function OrderPage() { return runUseCase(); }\n"
                ),
                encoding="utf-8",
            )
            (ws / "src" / "application" / "orderService.js").write_text(
                (
                    "const { buildOrder } = require('../domain');\n"
                    "export function runUseCase() { return buildOrder(); }\n"
                ),
                encoding="utf-8",
            )

            deps, module_to_file, _comp_roots = scan_project_ast(str(ws))
            self.assertEqual(module_to_file["src.domain"], "src/domain/index.ts")
            self.assertEqual(module_to_file["src.domain.order"], "src/domain/order.ts")
            self.assertEqual(module_to_file["src.presentation.OrderPage"], "src/presentation/OrderPage.tsx")
            self.assertEqual(module_to_file["src.application.orderService"], "src/application/orderService.js")

            # Commented-out imports must not appear; CSS assets must not appear; barrel export must resolve
            order_imports = deps["src.domain.order"]
            self.assertIn("src.presentation.OrderPage", order_imports)
            self.assertEqual(order_imports["src.presentation.OrderPage"]["line_number"], 5)
            self.assertIn("fs", order_imports)
            self.assertEqual(deps["src.domain"], {"src.domain.order": deps["src.domain"]["src.domain.order"]})
            self.assertEqual(set(deps["src.application.orderService"].keys()), {"src.domain"})

            G = build_dependency_graph(deps)
            self.assertEqual(G.nodes["fs"]["node_type"], "stdlib")
            self.assertEqual(G.nodes["socket.io-client"]["node_type"], "external")
            self.assertEqual(G.nodes["@tanstack/react-query"]["node_type"], "external")

            internal = [n for n, d in G.nodes(data=True) if d.get("node_type") == "internal"]
            mapping = resolve_layer_mapping(internal, ruleset, str(ruleset_path), provider="none", root_dir=str(ws))
            self.assertEqual(mapping["src.domain.order"], "Domain")
            self.assertEqual(mapping["src.presentation.OrderPage"], "Presentation")
            self.assertEqual(mapping["src.application.orderService"], "Application")

            report = check_architecture(G=G, mapping=mapping, ruleset=ruleset)
            for v in report.violations:
                v.source_file = module_to_file.get(v.source_module)
            self.assertEqual(len(report.violations), 1)
            viol = report.violations[0]
            self.assertEqual(viol.source_module, "src.domain.order")
            self.assertEqual(viol.target_module, "src.presentation.OrderPage")
            self.assertEqual(viol.source_layer, "Domain")
            self.assertEqual(viol.target_layer, "Presentation")
            self.assertEqual(viol.line_number, 5)
            self.assertEqual(viol.source_file, "src/domain/order.ts")

    def test_fullstack_python_and_ts_studio_audit_with_cycles(self):
        from conformance.studio.service import ConformanceService

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            # Python backend
            (ws / "backend" / "domain").mkdir(parents=True)
            (ws / "backend" / "api").mkdir(parents=True)
            (ws / "backend" / "domain" / "user.py").write_text("class User:\n    pass\n", encoding="utf-8")
            (ws / "backend" / "api" / "users.py").write_text(
                "from backend.domain.user import User\n",
                encoding="utf-8",
            )
            # TypeScript frontend with mutual circular dependency between components
            (ws / "frontend" / "src" / "components").mkdir(parents=True)
            (ws / "frontend" / "src" / "main.tsx").write_text(
                "import { A } from './components/A';\ncreateRoot(document.body).render(A());\n",
                encoding="utf-8",
            )
            (ws / "frontend" / "src" / "components" / "A.tsx").write_text(
                "import { B } from './B';\nexport const A = () => B();\n",
                encoding="utf-8",
            )
            (ws / "frontend" / "src" / "components" / "B.tsx").write_text(
                "import { A } from './A';\nexport const B = () => A();\n",
                encoding="utf-8",
            )

            res = ConformanceService(str(ws)).run_audit(
                target_path=str(ws),
                blueprint_id="clean_architecture",
                include_external=False,
                persist_session=False,
            )
            self.assertEqual(res["status"], "success")
            node_ids = {n["id"] for n in res["nodes"]}
            self.assertIn("backend.domain.user", node_ids)
            self.assertIn("frontend.src.components.A", node_ids)
            self.assertIn("frontend.src.components.B", node_ids)
            nodes_by_id = {n["id"]: n for n in res["nodes"]}
            self.assertEqual(nodes_by_id["frontend.src.main"]["layer"], "CompositionRoot")
            edge_files = {e["source"]: e.get("sourceFile") for e in res["edges"]}
            self.assertEqual(edge_files["backend.api.users"], "backend/api/users.py")
            self.assertEqual(edge_files["frontend.src.components.A"], "frontend/src/components/A.tsx")
            self.assertGreaterEqual(res["metrics"]["cyclesCount"], 1)


class TestPolyglotAgentHarnessSelfRepair(unittest.TestCase):
    def test_ts_violation_triggers_live_guard_self_repair(self):
        from conformance.agent_harness import run_agent_turn

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / "src" / "domain").mkdir(parents=True)
            (ws / "src" / "infrastructure").mkdir(parents=True)
            (ws / "src" / "domain" / "pricing.ts").write_text(
                "export function price(x: number) { return x; }\n",
                encoding="utf-8",
            )
            (ws / "src" / "infrastructure" / "stripeClient.ts").write_text(
                "export function charge(cents: number) { return cents > 0; }\n",
                encoding="utf-8",
            )

            turn_idx = {"n": 0}

            async def ts_repair_step(messages, **_kwargs):
                turn_idx["n"] += 1
                if turn_idx["n"] == 1:
                    return {
                        "content": (
                            "Wired Stripe into domain pricing.\n"
                            '<write_file path="src/domain/pricing.ts">'
                            "import { charge } from '../infrastructure/stripeClient';\n"
                            "export function price(x: number) { return charge(x) ? x : 0; }\n"
                            "</write_file>"
                        ),
                        "tool_calls": [],
                        "used_native_tools": False,
                    }
                last_user = messages[-1]["content"]
                self.assertIn("CONFORMANCE GUARD ALERT", last_user)
                self.assertIn("Domain", last_user)
                self.assertIn("Infrastructure", last_user)
                return {
                    "content": (
                        "Removed Stripe dependency from domain/pricing.ts.\n"
                        '<write_file path="src/domain/pricing.ts">'
                        "export function price(x: number) { return Math.max(0, x); }\n"
                        "</write_file>"
                    ),
                    "tool_calls": [],
                    "used_native_tools": False,
                }

            res = asyncio.run(
                run_agent_turn(
                    workspace=ws,
                    messages=[{"role": "user", "content": "Update pricing logic"}],
                    permission_mode="auto_edit",
                    blueprint="clean",
                    step_runner=ts_repair_step,
                )
            )
            self.assertEqual(turn_idx["n"], 2)
            self.assertTrue(res.applied)
            self.assertIsNotNone(res.conformance)
            self.assertEqual(res.conformance["score"], 100.0)
            self.assertEqual(res.conformance["violations"], [])


if __name__ == "__main__":
    unittest.main()
