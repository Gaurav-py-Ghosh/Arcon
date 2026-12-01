"""Offline unit and LangGraph workflow tests for Phase 4 healing (no LLM key needed)."""
import asyncio
import json
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from conformance.healing.agent import build_healing_graph  # noqa: E402
from conformance.healing.guardrails import check_patch_file, resolve_safe_subpath  # noqa: E402
from conformance.healing.jobs import follow_heal_job, resolve_heal_job, start_heal_job  # noqa: E402
from conformance.healing.sandbox import filter_eligible_violations, verify_in_sandbox  # noqa: E402
from conformance.healing.schemas import (  # noqa: E402
    FilePatch,
    HealingPlan,
    HealJobRequest,
    PatchSet,
    PortDesign,
    SearchReplace,
)
from conformance.studio.service import ConformanceService, resolve_scan_dir  # noqa: E402

ECOMMERCE = resolve_scan_dir("ecommerce_platform", ROOT, fetch=False)


def _clean_dip_patches() -> PatchSet:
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


class TestHealingCore(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.baseline = ConformanceService(str(ROOT)).run_audit(
            target_path=str(ECOMMERCE),
            blueprint_id="clean_architecture",
            persist_session=False,
        )

    def test_guardrails_block_protected_and_traversal(self):
        self.assertTrue(check_patch_file("tests/test_x.py", "x = 1\n", "x = 2\n"))
        self.assertTrue(check_patch_file("rules.json", None, "{}\n"))
        self.assertTrue(check_patch_file("../escape.py", None, "x = 1\n"))
        with self.assertRaises(ValueError):
            resolve_safe_subpath(ECOMMERCE, "../../.env")

    def test_deleting_import_without_dip_is_rejected(self):
        cheating = FilePatch(
            path="domain/payment_rule.py",
            edits=[
                SearchReplace(
                    search="from presentation.controllers import ResponseFormatter  # VIOLATION: Domain -> Presentation\n",
                    replace="",
                )
            ],
        )
        ver = verify_in_sandbox(
            ECOMMERCE,
            "clean_architecture",
            [cheating],
            self.baseline,
            target_violation_ids=["domain.payment_rule->presentation.controllers"],
        )
        self.assertFalse(ver.passed)
        self.assertTrue(ver.guardrail_rejections)

    def test_valid_dip_fix_passes_sandbox_without_mutating_real_repo(self):
        original = (ECOMMERCE / "domain" / "payment_rule.py").read_text(encoding="utf-8")
        patches = _clean_dip_patches().patches
        ver = verify_in_sandbox(
            ECOMMERCE,
            "clean_architecture",
            patches,
            self.baseline,
            target_violation_ids=["domain.payment_rule->presentation.controllers"],
        )
        self.assertTrue(ver.passed, (ver.guardrail_rejections, ver.syntax_errors, ver.new_violation_ids, ver.test_output))
        self.assertIn("domain.payment_rule->presentation.controllers", ver.resolved_violation_ids)
        self.assertGreater(ver.health_after, ver.health_before)
        self.assertEqual((ECOMMERCE / "domain" / "payment_rule.py").read_text(encoding="utf-8"), original)
        self.assertFalse((ECOMMERCE / "domain" / "ports.py").exists())

    def test_langgraph_retries_then_pauses_before_finalize(self):
        attempts_seen = []

        def fake_plan(_state):
            return HealingPlan(
                ports=[
                    PortDesign(
                        port_name="ErrorPresenter",
                        port_module="domain/ports.py",
                        adapter_module="presentation/controllers.py",
                        methods=["format_error"],
                        resolves=["domain.payment_rule->presentation.controllers"],
                    )
                ],
                notes="Invert dependency via ErrorPresenter protocol",
            )

        def fake_patch(state):
            att = state["attempt"]
            attempts_seen.append(att)
            if att == 1:
                # Bad attempt (import deletion) triggers deterministic retry with feedback.
                return PatchSet(
                    patches=[
                        FilePatch(
                            path="domain/payment_rule.py",
                            edits=[
                                SearchReplace(
                                    search="from presentation.controllers import ResponseFormatter  # VIOLATION: Domain -> Presentation\n",
                                    replace="",
                                )
                            ],
                        )
                    ]
                )
            self.assertIn("Guardrail rejections", state["feedback"])
            return _clean_dip_patches()

        eligible, _ = filter_eligible_violations(
            ECOMMERCE, self.baseline, mode="single", target_violation_id="domain.payment_rule->presentation.controllers"
        )
        graph = build_healing_graph(plan_fn=fake_plan, patch_fn=fake_patch)
        config = {"configurable": {"thread_id": "test_retry_pause"}}
        init = {
            "codebase_dir": str(ECOMMERCE),
            "blueprint_id": "clean_architecture",
            "blueprint_name": "Standard Clean Architecture",
            "ruleset": {},
            "baseline_audit": self.baseline,
            "target_violations": eligible,
            "skipped_violations": [],
            "attempt": 0,
            "max_attempts": 3,
            "started_at": time.monotonic(),
            "time_budget_s": 60.0,
        }
        for _ in graph.stream(init, config, stream_mode="updates"):
            pass

        paused = graph.get_state(config)
        # Graph must pause right before `finalize` without touching ecommerce_platform on disk.
        self.assertEqual(paused.next, ("finalize",))
        self.assertEqual(attempts_seen, [1, 2])
        self.assertEqual(paused.values["status"], "healed")
        self.assertEqual(len(paused.values["previews"]), 2)
        self.assertFalse((ECOMMERCE / "domain" / "ports.py").exists())

        graph.update_state(config, {"decision": "rejected"})
        done = graph.invoke(None, config)
        self.assertEqual(done["decision"], "rejected")

    def test_heal_job_streams_sse_and_resolves(self):
        job = start_heal_job(
            HealJobRequest(
                codebase_path=str(ECOMMERCE),
                blueprint_id="clean_architecture",
                mode="single",
                violation_id="domain.payment_rule->presentation.controllers",
            ),
            plan_fn=lambda _s: HealingPlan(ports=[], notes="DIP"),
            patch_fn=lambda _s: _clean_dip_patches(),
        )

        async def collect():
            out = []
            async for chunk in follow_heal_job(job, start=0):
                out.append(json.loads(chunk.removeprefix("data: ").strip()))
            return out

        events = asyncio.run(collect())
        types = [e["type"] for e in events]
        self.assertIn("awaiting_approval", types)
        self.assertEqual(events[-1]["type"], "complete")
        self.assertEqual(job.status, "awaiting_approval")

        res = resolve_heal_job(job.id, approved=True, applied_files=["domain/ports.py", "domain/payment_rule.py"])
        self.assertEqual(res["decision"], "approved")
        self.assertEqual(job.status, "approved")

    def test_partial_fallback_when_budget_exhausted(self):
        eligible, _ = filter_eligible_violations(
            ECOMMERCE, self.baseline, mode="single", target_violation_id="domain.payment_rule->presentation.controllers"
        )
        # Require healing both payment_rule and fraud_checker; attempt 1 only heals payment_rule cleanly, attempt 2 fails syntax.
        targets = eligible + [
            v for v in self.baseline["violations"]
            if v["source_module"] == "domain.fraud_checker"
        ]
        targets = [{**v, "id": f"{v['source_module']}->{v['target_module']}"} for v in targets]

        def fake_patch(state):
            if state["attempt"] == 1:
                return _clean_dip_patches()
            return PatchSet(patches=[FilePatch(path="domain/fraud_checker.py", edits=[SearchReplace(search="import requests\n", replace="def broken(:\n")])])

        graph = build_healing_graph(plan_fn=lambda _s: HealingPlan(ports=[], notes="DIP"), patch_fn=fake_patch)
        config = {"configurable": {"thread_id": "test_partial_fallback"}}
        init = {
            "codebase_dir": str(ECOMMERCE),
            "blueprint_id": "clean_architecture",
            "blueprint_name": "Standard Clean Architecture",
            "ruleset": {},
            "baseline_audit": self.baseline,
            "target_violations": targets,
            "skipped_violations": [],
            "attempt": 0,
            "max_attempts": 2,
            "started_at": time.monotonic(),
            "time_budget_s": 60.0,
        }
        for _ in graph.stream(init, config, stream_mode="updates"):
            pass

        paused = graph.get_state(config)
        self.assertEqual(paused.values["status"], "partial")
        self.assertEqual(len(paused.values["previews"]), 2)
        self.assertIn("domain.payment_rule->presentation.controllers", paused.values["verification"]["resolved_violation_ids"])

    def test_eligibility_skips_external_targets(self):
        fake_audit = {
            "nodes": [
                {"id": "app.svc", "nodeType": "internal", "mappedBy": "pattern"},
                {"id": "requests", "nodeType": "external"},
            ],
            "edges": [],
            "violations": [
                {
                    "source_module": "app.svc",
                    "target_module": "requests",
                    "source_layer": "Domain",
                    "target_layer": "External",
                    "reason": "No rule",
                }
            ],
        }
        eligible, skipped = filter_eligible_violations(ECOMMERCE, fake_audit, mode="all")
        self.assertEqual(eligible, [])
        self.assertEqual(skipped[0]["reason"], "target is external (not internal codebase)")

    def test_freellmapi_url_normalization(self):
        from conformance.classifier_agent import normalize_freellmapi_url

        remote = normalize_freellmapi_url("https://my-gateway.example/v1/chat/completions")
        self.assertEqual(remote, "https://my-gateway.example/v1")
        bare = normalize_freellmapi_url("https://my-gateway.example")
        self.assertEqual(bare, "https://my-gateway.example/v1")

    def test_healing_graph_fails_over_past_auth_error(self):
        from unittest.mock import patch

        class DeadAuthModel:
            def with_structured_output(self, _schema):
                raise RuntimeError("Error code: 401 - {'error': {'code': 'invalid_api_key'}}")

        class GoodModel:
            def __init__(self, target_fn):
                self._target_fn = target_fn

            def with_structured_output(self, schema):
                class _Runner:
                    def __init__(self, s, fn):
                        self.s = s
                        self.fn = fn

                    def invoke(self, _msgs):
                        if self.s is HealingPlan:
                            return HealingPlan(ports=[], notes="DIP via failover")
                        return self.fn()

                return _Runner(schema, self._target_fn)

        eligible, _ = filter_eligible_violations(
            ECOMMERCE, self.baseline, mode="single", target_violation_id="domain.payment_rule->presentation.controllers"
        )
        events = []
        with patch(
            "conformance.healing.agent.resolve_candidate_models",
            return_value=[("groq", DeadAuthModel()), ("freellmapi:auto", GoodModel(_clean_dip_patches))],
        ):
            graph = build_healing_graph(emit_fn=lambda k, m, d=None: events.append((k, m)))
            config = {"configurable": {"thread_id": "test_failover"}}
            init = {
                "codebase_dir": str(ECOMMERCE),
                "blueprint_id": "clean_architecture",
                "blueprint_name": "Standard Clean Architecture",
                "ruleset": {},
                "baseline_audit": self.baseline,
                "target_violations": eligible,
                "skipped_violations": [],
                "attempt": 0,
                "max_attempts": 1,
                "started_at": time.monotonic(),
                "time_budget_s": 60.0,
            }
            for _ in graph.stream(init, config, stream_mode="updates"):
                pass

        paused = graph.get_state(config)
        self.assertEqual(paused.values["status"], "healed")
        self.assertTrue(any("falling back to 'freellmapi:auto'" in msg for _, msg in events))

    def test_model_override_prioritizes_picker_choice_and_emits_trace_metadata(self):
        from unittest.mock import patch
        from conformance.healing.agent import resolve_candidate_models

        with patch("conformance.healing.agent.load_ide_keys", return_value={"freellmapi": "freellmapi-test"}), \
             patch("conformance.healing.agent._probe_ollama_model", return_value=None):
            cands = resolve_candidate_models(model_override="freellmapi:auto:fast")
        self.assertTrue(cands[0][0] == "freellmapi:auto:fast", cands)

    def test_composition_root_main_is_exempted_and_skipped(self):
        vids = {f"{v['source_module']}->{v['target_module']}" for v in self.baseline["violations"]}
        self.assertNotIn("main->presentation.api", vids)
        self.assertNotIn("main->infrastructure.database", vids)
        main_node = next(n for n in self.baseline["nodes"] if n["id"] == "main")
        self.assertEqual(main_node["layer"], "CompositionRoot")

        synthetic = {
            **self.baseline,
            "violations": [
                {
                    "source_module": "main",
                    "target_module": "presentation.api",
                    "source_layer": "Application",
                    "target_layer": "Presentation",
                    "source_file": "main.py",
                    "reason": "Synthetic test",
                }
            ],
        }
        eligible, skipped = filter_eligible_violations(
            ECOMMERCE,
            synthetic,
            mode="single",
            target_violation_id="main->presentation.api",
        )
        self.assertEqual(eligible, [])
        self.assertEqual(len(skipped), 1)
        self.assertIn("composition root", skipped[0]["reason"])

    def test_410_eol_model_fails_over_and_freellmapi_has_backup_tier(self):
        from unittest.mock import patch
        from conformance.healing.agent import _is_provider_failure, _build_candidate_model, resolve_candidate_models

        eol_err = RuntimeError("Error code: 410 - {'detail': \"The model 'meta/llama-3.3-70b-instruct' has reached its end of life\"}")
        self.assertTrue(_is_provider_failure(eol_err))

        built = _build_candidate_model("nvidia", "dummy-key")
        self.assertIsNotNone(built)
        self.assertNotIn("llama-3.3-70b-instruct", built[0])

        with patch("conformance.healing.agent.load_ide_keys", return_value={"freellmapi": "freellmapi-test"}), \
             patch("conformance.healing.agent._probe_ollama_model", return_value=None):
            cands = resolve_candidate_models(model_override="freellmapi:auto")
        names = [name for name, _ in cands]
        self.assertEqual(names[:2], ["freellmapi:auto", "freellmapi:auto:fast"])

    def test_gather_sources_includes_existing_ports_and_sibling_importers(self):
        import tempfile
        from conformance.healing.agent import _gather_sources

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "domain").mkdir()
            (root / "infrastructure").mkdir()
            (root / "domain" / "ports.py").write_text("class ExistingPort:\n    pass\n", encoding="utf-8")
            (root / "domain" / "payment_rule.py").write_text("from .ports import ExistingPort\n", encoding="utf-8")
            (root / "domain" / "fraud_checker.py").write_text("from infrastructure.db import DB\n", encoding="utf-8")
            (root / "infrastructure" / "db.py").write_text("class DB:\n    pass\n", encoding="utf-8")

            gathered = _gather_sources(
                root,
                [{"source_module": "domain.fraud_checker", "target_module": "infrastructure.db", "source_file": "domain/fraud_checker.py"}],
            )
            self.assertIn("### domain/ports.py", gathered)
            self.assertIn("### domain/payment_rule.py", gathered)

    def test_all_mode_eligibility_resolves_blueprint_with_active_assessor(self):
        from unittest.mock import patch
        from conformance.assessor_agent import ViolationAssessment

        fix_verdict = ViolationAssessment(
            summary="Needs DIP port",
            hazard="Couples domain to presentation",
            advantages=["Keeps domain pure"],
            verdict="fix",
            recommendation="Introduce Protocol port",
        )
        with patch("conformance.assessor_agent.assess_violation", return_value=fix_verdict) as mock_assess:
            eligible, skipped = filter_eligible_violations(
                ECOMMERCE,
                self.baseline,
                mode="all",
                provider="freellmapi",
            )
        self.assertTrue(eligible)
        self.assertEqual(mock_assess.call_count, len(eligible))
        self.assertFalse(any("assessor skipped check" in s["reason"] for s in skipped))

    def test_nested_subfolder_prefix_and_external_dep_pytest_fallback(self):
        import tempfile
        from conformance.healing.agent import _collect_source_paths, _detect_project_prefix
        from conformance.healing.sandbox import apply_patches

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Atempt2" / "domain").mkdir(parents=True)
            (root / "Atempt2" / "infrastructure").mkdir(parents=True)
            (root / "Atempt2" / "tests").mkdir(parents=True)
            (root / "Atempt2" / "__init__.py").write_text("", encoding="utf-8")
            (root / "Atempt2" / "domain" / "__init__.py").write_text("", encoding="utf-8")
            (root / "Atempt2" / "infrastructure" / "__init__.py").write_text("", encoding="utf-8")
            (root / "Atempt2" / "infrastructure" / "store.py").write_text(
                "class Store:\n    def get(self): return 1\n", encoding="utf-8"
            )
            (root / "Atempt2" / "domain" / "evaluate_models.py").write_text(
                "from Atempt2.infrastructure.store import Store\n\ndef run(store=None):\n    return (store or Store()).get()\n",
                encoding="utf-8",
            )
            (root / "Atempt2" / "tests" / "test_dataset.py").write_text(
                "import nonexistent_ml_pkg_xyz\n\ndef test_dummy():\n    assert True\n",
                encoding="utf-8",
            )

            violations = [{
                "source_module": "Atempt2.domain.evaluate_models",
                "target_module": "Atempt2.infrastructure.store",
                "source_file": "Atempt2/domain/evaluate_models.py",
            }]
            paths = _collect_source_paths(root, violations)
            self.assertEqual(_detect_project_prefix(paths, violations), "Atempt2/")

            _, errs = apply_patches(root, [FilePatch(path="evaluate_models.py", edits=[SearchReplace(search="x", replace="y")])])
            self.assertTrue(errs and "Atempt2/domain/evaluate_models.py" in errs[0], errs)

            audit = ConformanceService(str(root)).run_audit(target_path=str(root), blueprint_id="clean_architecture", persist_session=False)
            good = [
                FilePatch(
                    path="Atempt2/domain/ports.py",
                    operation="create",
                    content="from typing import Protocol\n\nclass StorePort(Protocol):\n    def get(self): ...\n",
                ),
                FilePatch(
                    path="Atempt2/infrastructure/store_adapter.py",
                    operation="create",
                    content="from domain.ports import StorePort\n\nclass StoreAdapter(StorePort):\n    def get(self): return 1\n",
                ),
                FilePatch(
                    path="Atempt2/domain/evaluate_models.py",
                    edits=[SearchReplace(
                        search="from Atempt2.infrastructure.store import Store\n\ndef run(store=None):\n    return (store or Store()).get()",
                        replace="from Atempt2.domain.ports import StorePort\n\ndef run(store: StorePort = None):\n    return store.get() if store else 1",
                    )],
                ),
            ]
            ver = verify_in_sandbox(root, "clean_architecture", good, audit, target_violation_ids=["Atempt2.domain.evaluate_models->Atempt2.infrastructure.store"])
            self.assertTrue(ver.passed, (ver.guardrail_rejections, ver.syntax_errors, ver.new_violation_ids, ver.test_output))

            bad_internal = [
                FilePatch(
                    path="Atempt2/domain/evaluate_models.py",
                    edits=[SearchReplace(
                        search="from Atempt2.infrastructure.store import Store",
                        replace="from Atempt2.domain.missing_module import Ghost",
                    )],
                ),
            ]
            ver_bad = verify_in_sandbox(root, "clean_architecture", bad_internal, audit)
            self.assertFalse(ver_bad.passed)
            self.assertFalse(ver_bad.tests_passed)

    def test_413_treated_as_provider_failure_and_compact_sources_capped(self):
        import tempfile
        from conformance.healing.agent import _format_compact_sources, _is_provider_failure

        self.assertTrue(_is_provider_failure(RuntimeError("Error code: 413 - Request too large")))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rel_files = []
            violations = []
            for idx in range(6):
                rel = f"mod_{idx}.py"
                rel_files.append(rel)
                lines = [f"import os  # top {idx}"]
                for line_no in range(2, 402):
                    if line_no == 120:
                        lines.append(f"from infra.db_{idx} import Repo_{idx}  # VIOLATION_{idx}")
                    else:
                        lines.append(f"x_{line_no} = 'padding_value_{idx}_{line_no}_abcdefghij'")
                (root / rel).write_text("\n".join(lines) + "\n", encoding="utf-8")
                violations.append(
                    {
                        "source_module": f"mod_{idx}",
                        "target_module": f"infra.db_{idx}",
                        "source_file": rel,
                        "line_number": 120,
                    }
                )

            compact = _format_compact_sources(root, rel_files, violations, max_chars=11000)
            self.assertLessEqual(len(compact), 11000)
            self.assertIn("from infra.db_0 import Repo_0  # VIOLATION_0", compact)
            self.assertIn(" 120| ", compact)

    def test_sandbox_skips_venv_variants_and_broken_symlinks(self):
        import os
        import tempfile
        from conformance.healing.sandbox import _iter_repo_py_files

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "domain").mkdir()
            (root / "presentation").mkdir()
            (root / "domain" / "__init__.py").write_text("", encoding="utf-8")
            (root / "presentation" / "__init__.py").write_text("", encoding="utf-8")
            (root / "presentation" / "controllers.py").write_text(
                "class ResponseFormatter:\n    @staticmethod\n    def format_error(msg: str) -> str:\n        return f'ERR: {msg}'\n",
                encoding="utf-8",
            )
            (root / "domain" / "payment_rule.py").write_text(
                "from presentation.controllers import ResponseFormatter  # VIOLATION: Domain -> Presentation\n\n\n"
                "class PaymentRuleValidator:\n"
                "    def validate(self, amount: float) -> str:\n"
                "        return ResponseFormatter.format_error('bad') if amount <= 0 else 'ok'\n",
                encoding="utf-8",
            )

            # Virtualenvs (.venv-linux and custom pyvenv.cfg env) with broken symlinks and python files
            venv_linux_bin = root / ".venv-linux" / "bin"
            venv_linux_bin.mkdir(parents=True)
            (root / ".venv-linux" / "pyvenv.cfg").write_text("home = /nonexistent\n", encoding="utf-8")
            (root / ".venv-linux" / "lib").mkdir(parents=True)
            (root / ".venv-linux" / "lib" / "fake.py").write_text("x = 1\n", encoding="utf-8")

            custom_bin = root / "custom_env" / "bin"
            custom_bin.mkdir(parents=True)
            (root / "custom_env" / "pyvenv.cfg").write_text("home = /nonexistent\n", encoding="utf-8")
            (root / "custom_env" / "lib").mkdir(parents=True)
            (root / "custom_env" / "lib" / "fake.py").write_text("x = 1\n", encoding="utf-8")

            try:
                os.symlink("/nonexistent/host/python3.12", venv_linux_bin / "python")
                os.symlink("python", venv_linux_bin / "python3")
                os.symlink("python", venv_linux_bin / "python3.12")
                os.symlink("/nonexistent/python", custom_bin / "python")
                os.symlink("/nonexistent/target.py", root / "dangling_link.py")
            except OSError:
                self.skipTest("Symlink creation unsupported in this environment")

            discovered = {p.relative_to(root).as_posix() for p in _iter_repo_py_files(root)}
            self.assertEqual(
                discovered,
                {
                    "domain/__init__.py",
                    "domain/payment_rule.py",
                    "presentation/__init__.py",
                    "presentation/controllers.py",
                },
            )

            audit = ConformanceService(str(root)).run_audit(
                target_path=str(root),
                blueprint_id="clean_architecture",
                persist_session=False,
            )
            ver = verify_in_sandbox(
                root,
                "clean_architecture",
                _clean_dip_patches().patches,
                audit,
                target_violation_ids=["domain.payment_rule->presentation.controllers"],
            )
            self.assertTrue(ver.passed, (ver.guardrail_rejections, ver.syntax_errors, ver.new_violation_ids, ver.test_output))

    def test_tool_use_failed_falls_back_to_json_without_crashing(self):
        from conformance.healing.agent import _invoke_structured_traced, _is_provider_failure

        err = RuntimeError(
            "Error code: 400 - {'error': {'message': 'Tool choice is required, but model did not call a tool', 'code': 'tool_use_failed'}}"
        )
        self.assertTrue(_is_provider_failure(err))

        class _FakeStructured:
            def invoke(self, _msgs):
                raise err

        class _FakeLLM:
            def with_structured_output(self, _schema):
                return _FakeStructured()

            def invoke(self, _msgs):
                return type(
                    "Resp",
                    (),
                    {
                        "content": json.dumps({"ports": [], "notes": "fallback json ok"}),
                        "response_metadata": {},
                    },
                )()

        parsed, meta = _invoke_structured_traced(
            _FakeLLM(),
            "sys",
            "usr",
            HealingPlan,
            prefer_json=False,
        )
        self.assertEqual(parsed.notes, "fallback json ok")
        self.assertEqual(meta["mode"], "json_fallback")

    def test_omnikey_discovery_and_default_candidate_priority(self):
        import io
        import os
        from unittest.mock import patch
        from conformance.classifier_agent import _OMNIKEY_MODELS_CACHE, discover_omnikey_free_models
        from conformance.healing.agent import resolve_candidate_models

        class _FakeResp:
            def __init__(self, payload: dict):
                self._buf = io.BytesIO(json.dumps(payload).encode("utf-8"))

            def read(self):
                return self._buf.read()

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        _OMNIKEY_MODELS_CACHE.clear()
        models_payload = {
            "models": [
                {"name": "models/imagen-3.0-generate-002"},
                {"name": "models/flux-2-klein-9b"},
                {"name": "models/gemini-2.5-flash"},
                {"name": "models/minimax/minimax-m2.5:free"},
                {"name": "models/qwen/qwen3-coder:free"},
                {"name": "models/auto"},
            ]
        }
        with patch("conformance.classifier_agent.urllib.request.urlopen", return_value=_FakeResp(models_payload)):
            discovered = discover_omnikey_free_models("omnikey-test-123", max_models=6)

        self.assertEqual(discovered[0], "gemini-2.5-flash")
        self.assertIn("qwen/qwen3-coder:free", discovered)
        self.assertIn("minimax/minimax-m2.5:free", discovered)
        self.assertIn("auto", discovered)
        self.assertLess(discovered.index("gemini-2.5-flash"), discovered.index("auto"))
        self.assertLess(discovered.index("qwen/qwen3-coder:free"), discovered.index("auto"))
        self.assertNotIn("imagen-3.0-generate-002", discovered)
        self.assertNotIn("flux-2-klein-9b", discovered)

        _OMNIKEY_MODELS_CACHE.clear()
        with patch("conformance.healing.agent.load_ide_keys", return_value={}), \
             patch("conformance.healing.agent._load_arcgen_keys", return_value={}), \
             patch(
                 "conformance.healing.agent.load_omnikey_config",
                 return_value=("omnikey-test-123", "https://omnikey.example/v1beta", "gemini-2.5-flash", True),
             ), \
             patch(
                 "conformance.healing.agent.discover_omnikey_free_models",
                 return_value=["gemini-2.5-flash", "qwen/qwen3-coder:free", "auto"],
             ), \
             patch("conformance.healing.agent._probe_ollama_model", return_value="gemma3:4b"):
            with patch.dict(
                os.environ,
                {
                    "GROQ_API_KEY": "",
                    "GROQ_API_KEY_2": "",
                    "FREELLMAPI_API_KEY": "",
                    "OPENAI_API_KEY": "",
                    "GOOGLE_API_KEY": "",
                    "NVIDIA_API_KEY": "",
                },
                clear=False,
            ):
                omni_prov = [name for name, _ in resolve_candidate_models(provider="omnikey")]
                self.assertEqual(omni_prov, ["omnikey:gemini-2.5-flash", "omnikey:qwen/qwen3-coder:free", "omnikey:auto"])
                omni_only = [name for name, _ in resolve_candidate_models()]
                self.assertEqual(omni_only, ["omnikey:gemini-2.5-flash", "omnikey:qwen/qwen3-coder:free", "omnikey:auto"])
                # Bare default Ollama name (e.g. 'gemma3:4b') must NOT hijack cloud healing
                bare_ollama_override = [name for name, _ in resolve_candidate_models(model_override="gemma3:4b")]
                self.assertEqual(bare_ollama_override[0], "omnikey:gemini-2.5-flash")
                self.assertFalse(any(n.startswith("ollama:") for n in bare_ollama_override), bare_ollama_override)

            with patch.dict(
                os.environ,
                {
                    "GROQ_API_KEY": "gsk_test_dummy",
                    "GROQ_API_KEY_2": "",
                    "FREELLMAPI_API_KEY": "",
                    "OPENAI_API_KEY": "",
                    "GOOGLE_API_KEY": "",
                    "NVIDIA_API_KEY": "",
                },
                clear=False,
            ):
                cands = [name for name, _ in resolve_candidate_models()]
                self.assertEqual(cands[0], "omnikey:gemini-2.5-flash", cands)
                self.assertIn("omnikey:qwen/qwen3-coder:free", cands)
                self.assertIn("omnikey:auto", cands)
                self.assertTrue(any(n.startswith("groq:") for n in cands), cands)
                self.assertFalse(any(n.startswith("ollama:") for n in cands), cands)
                first_groq = min(i for i, n in enumerate(cands) if n.startswith("groq:"))
                self.assertLess(cands.index("omnikey:auto"), first_groq)

                override_cands = [name for name, _ in resolve_candidate_models(model_override="omnikey:auto")]
                self.assertEqual(override_cands[:3], ["omnikey:auto", "omnikey:gemini-2.5-flash", "omnikey:qwen/qwen3-coder:free"])

    def test_omnikey_chat_model_invoke_and_json_fallback(self):
        import io
        import urllib.error
        from unittest.mock import patch
        from langchain_core.messages import HumanMessage, SystemMessage
        from conformance.classifier_agent import OmniKeyChatModel

        class _FakeResp:
            def __init__(self, payload: dict):
                self._raw = json.dumps(payload).encode("utf-8")

            def read(self):
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        llm = OmniKeyChatModel(api_key="omnikey-test-123", model="auto", json_mode=True)
        ok_body = {
            "candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}],
            "modelVersion": "omnikey-promo",
            "_routed_via": {"model": "qwen/qwen3-coder:free"},
            "usageMetadata": {"totalTokenCount": 42},
        }
        calls = []

        def fake_urlopen_retry(req, timeout=60):
            body = json.loads(req.data.decode("utf-8"))
            calls.append(body)
            if len(calls) == 1:
                raise urllib.error.HTTPError(
                    req.full_url,
                    400,
                    "Bad Request",
                    {},
                    io.BytesIO(b'{"error":"responseMimeType unsupported"}'),
                )
            return _FakeResp(ok_body)

        with patch("conformance.classifier_agent.urllib.request.urlopen", side_effect=fake_urlopen_retry):
            msg = llm.invoke([SystemMessage(content="sys"), HumanMessage(content="usr")])

        self.assertEqual(msg.content, '{"ok": true}')
        self.assertEqual(msg.response_metadata["model_name"], "qwen/qwen3-coder:free")
        self.assertEqual(len(calls), 2)
        self.assertIn("responseMimeType", calls[0]["generationConfig"])
        self.assertNotIn("responseMimeType", calls[1]["generationConfig"])

        def fake_urlopen_429(req, timeout=60):
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(b"rate limited"))

        with patch("conformance.classifier_agent.urllib.request.urlopen", side_effect=fake_urlopen_429):
            with self.assertRaises(RuntimeError) as ctx:
                llm.invoke([HumanMessage(content="hi")])
            self.assertEqual(getattr(ctx.exception, "status_code", None), 429)


if __name__ == "__main__":
    unittest.main(verbosity=2)
