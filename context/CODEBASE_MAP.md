# Archon Codebase Map

File-by-file navigation index for Archon on branch `main`. Update this file when adding, moving, or deleting modules or routes.

---

## 1. Conformance Engine & CLI (`conformance/`, `cli/`, `docs/`)

### `conformance/` — Deterministic Architecture & Conformance Engine
- [conformance/__init__.py](file:///home/zelvis/Projects/Archon/conformance/__init__.py) — Package exports for schemas, extraction, graph/cycles, checker, and visualization.
- [conformance/schemas.py](file:///home/zelvis/Projects/Archon/conformance/schemas.py) — Pydantic ruleset & conformance contracts (`LayerRule`, `ArchitectureContract`, `ModuleClassification`, `Violation`, `ConformanceReport`).
- [conformance/extraction.py](file:///home/zelvis/Projects/Archon/conformance/extraction.py) — Polyglot Python AST + TypeScript/JavaScript import/re-export extractor with `tsconfig.json`/`jsconfig.json` path resolution and composition-root detection (`scan_project_ast()`, `extract_project_dependencies()`, `iter_project_files()`).
- [conformance/graph.py](file:///home/zelvis/Projects/Archon/conformance/graph.py) — NetworkX DiGraph builder and Tarjan SCC fast-path `find_cycles(max_cycles=100)`.
- [conformance/checker.py](file:///home/zelvis/Projects/Archon/conformance/checker.py) — Deterministic contract validation, layer boundary checks, and health score calculation.
- [conformance/layer_matching.py](file:///home/zelvis/Projects/Archon/conformance/layer_matching.py) — Pre-compiled pattern matchers (`compile_layer_matchers`, `match_layer_by_patterns`, `heuristic_layer_classify`, `resolve_layer_mapping`).
- [conformance/classifier_agent.py](file:///home/zelvis/Projects/Archon/conformance/classifier_agent.py) — LLM-assisted semantic layer classifier (Groq/NVIDIA/Gemini/OpenAI/Qwen).
- [conformance/assessor_agent.py](file:///home/zelvis/Projects/Archon/conformance/assessor_agent.py) — AI violation assessment & remediation explanation generator.
- [conformance/kev_classifier.py](file:///home/zelvis/Projects/Archon/conformance/kev_classifier.py) — Kev-9B classifier client raising `KevUnavailableError` and accepting `fallback_fn` to avoid import cycles.
- [conformance/jenkins.py](file:///home/zelvis/Projects/Archon/conformance/jenkins.py) — Shared Jenkins auto-trigger helper (`should_auto_trigger_jenkins`, `trigger_jenkins_build`, `auto_trigger_jenkins_after_audit`, `auto_trigger_jenkins_async`).
- [conformance/platform_config.py](file:///home/zelvis/Projects/Archon/conformance/platform_config.py) — Unified `~/.archon/config.toml` + per-project `.archon/config.toml` loader/saver, `SecretStore` (OS keyring + `0o600` credentials), `LocalEndpointConfig`, `DiscordIntegrationConfig`, and `WorkspaceSession` (`<workspace>/.archon/session.json`).
- [conformance/discord_bridge.py](file:///home/zelvis/Projects/Archon/conformance/discord_bridge.py) — Self-serve Discord OAuth2 bot invite builder, guild/channel discovery, `/ask`/`/audit`/`/change` slash registration, and outbound `DiscordGatewayBridge` (works on localhost without a tunnel).
- [conformance/llm_gateway.py](file:///home/zelvis/Projects/Archon/conformance/llm_gateway.py) — Unified Cloud + Local (Ollama, LM Studio, OpenAI-compatible) model discovery, dual native-tool/XML `complete_agent_step()`, and streaming chat gateway.
- [conformance/agent_harness.py](file:///home/zelvis/Projects/Archon/conformance/agent_harness.py) — Shared coding agent harness (`list_files`, `read_file`, `write_file`, `edit_file`, `search_symbols`, `run_command`, `check_architecture`), 3-tier `SEARCH/REPLACE` + XML parser, live AST conformance guard, and undo checkpoints.
- [conformance/guardrails.py](file:///home/zelvis/Projects/Archon/conformance/guardrails.py) — Prompt-injection inspection/delimiter sanitization (`inspect_prompt`) and destructive shell-command guardrails (`check_shell_command`).
- [conformance/mcp_tools.py](file:///home/zelvis/Projects/Archon/conformance/mcp_tools.py) — MCP tool schema definitions exposing Archon's 8 workspace, conformance, and guarded `apply_changes` tools.
- [conformance/mcp_server.py](file:///home/zelvis/Projects/Archon/conformance/mcp_server.py) — MCP server (SSE + stdio transports, MCP v1/v2 compatible) with LangSmith tracing and shell/conformance guardrails.
- [conformance/observability.py](file:///home/zelvis/Projects/Archon/conformance/observability.py) — LangSmith RunTree tracing wrapper with parent-child `contextvars` nesting and token/usage metadata.
- [conformance/scaffolder.py](file:///home/zelvis/Projects/Archon/conformance/scaffolder.py) — Workspace initializer & polyglot scaffolder (`build_project_ruleset()`, `build_starter_files()`, `init_workspace()`, `init_workspace_async()`) for `.archon/ruleset.json` + Python/TS/Fullstack projects.
- [conformance/visualize.py](file:///home/zelvis/Projects/Archon/conformance/visualize.py) — Interactive vis-network HTML audit report renderer.
- [conformance/fixtures/](file:///home/zelvis/Projects/Archon/conformance/fixtures) — Canonical ruleset JSON contracts: `archon_architecture.json`, `clean_architecture.json`, `layered_architecture.json`, `mvc_architecture.json`.

### `conformance/studio/` — Studio Service & Blueprint Pipeline
- [conformance/studio/__init__.py](file:///home/zelvis/Projects/Archon/conformance/studio/__init__.py) — Studio package init.
- [conformance/studio/api.py](file:///home/zelvis/Projects/Archon/conformance/studio/api.py) — Studio FastAPI router / endpoints used by orchestrator-service (including `POST /arcgen-blueprints`).
- [conformance/studio/service.py](file:///home/zelvis/Projects/Archon/conformance/studio/service.py) — Core scan/analyze/classify orchestration using `scan_project_ast()` and `compile_layer_matchers()`.
- [conformance/studio/session.py](file:///home/zelvis/Projects/Archon/conformance/studio/session.py) — Session state & workspace persistence for interactive conformance sessions.
- [conformance/studio/blueprints.py](file:///home/zelvis/Projects/Archon/conformance/studio/blueprints.py) — Built-in & fixture ruleset blueprint loader.
- [conformance/studio/arcgen_adapter.py](file:///home/zelvis/Projects/Archon/conformance/studio/arcgen_adapter.py) — Converts ArcGen architecture graphs into conformance contracts.
- [conformance/studio/github_import.py](file:///home/zelvis/Projects/Archon/conformance/studio/github_import.py) — Clones/imports remote GitHub repositories for conformance scanning.

### `conformance/healing/` — Guarded Auto-Healing
- [conformance/healing/__init__.py](file:///home/zelvis/Projects/Archon/conformance/healing/__init__.py) — Healing package init.
- [conformance/healing/schemas.py](file:///home/zelvis/Projects/Archon/conformance/healing/schemas.py) — Pydantic healing job/patch schemas.
- [conformance/healing/sandbox.py](file:///home/zelvis/Projects/Archon/conformance/healing/sandbox.py) — Isolated sandbox verification before accepting structural patches.
- [conformance/healing/guardrails.py](file:///home/zelvis/Projects/Archon/conformance/healing/guardrails.py) — Anti-gaming & score-improvement guardrails.
- [conformance/healing/agent.py](file:///home/zelvis/Projects/Archon/conformance/healing/agent.py) — Automated patch generation agent for architectural violations.
- [conformance/healing/jobs.py](file:///home/zelvis/Projects/Archon/conformance/healing/jobs.py) — Async healing job registry & runner.

### `conformance/tests/`
- [conformance/tests/test_rulesets.py](file:///home/zelvis/Projects/Archon/conformance/tests/test_rulesets.py) — Ruleset fixture validation & violation detection tests.
- [conformance/tests/test_healing.py](file:///home/zelvis/Projects/Archon/conformance/tests/test_healing.py) — Sandbox, guardrails, and healing workflow tests.
- [conformance/tests/test_self_architecture.py](file:///home/zelvis/Projects/Archon/conformance/tests/test_self_architecture.py) — Regression tests for self-architecture ruleset and non-circular module boundaries.

### `cli/` — Archon CLI & Local Runner
- [cli/main.py](file:///home/zelvis/Projects/Archon/cli/main.py) — Click CLI entrypoint (`archon` -> `cli.main:cli`): `check`, `self-check`, `ui`, `models`, `cli`, `runner`, `tui`, CI commands.
- [cli/tui.py](file:///home/zelvis/Projects/Archon/cli/tui.py) — Standalone interactive terminal agent streaming directly via `llm_gateway` with `.archon/session.json` sync.
- [cli/ui_server.py](file:///home/zelvis/Projects/Archon/cli/ui_server.py) — Single-port native Web UI + Orchestrator + Conformance + ArcGen + `/pty` shell server (`archon ui`).
- [cli/models_cmd.py](file:///home/zelvis/Projects/Archon/cli/models_cmd.py) — `archon models` CLI and TUI menu for cloud keys, local servers, active model, and roles.
- [cli/discord_cmd.py](file:///home/zelvis/Projects/Archon/cli/discord_cmd.py) — `archon discord` CLI and `/discord` TUI setup menu for inviting a bot, picking a channel, syncing slash commands, and starting the Gateway bridge.
- [cli/mcp_cmd.py](file:///home/zelvis/Projects/Archon/cli/mcp_cmd.py) — `archon mcp serve|tools` CLI for exposing Archon's tools over SSE or stdio.
- [cli/approval_gate.py](file:///home/zelvis/Projects/Archon/cli/approval_gate.py) — Jenkins/CI human approval polling gate.
- [cli/heal_ci.py](file:///home/zelvis/Projects/Archon/cli/heal_ci.py) — CI violation healing helper.
- [cli/runner/server.py](file:///home/zelvis/Projects/Archon/cli/runner/server.py) — Local aiohttp WebSocket PTY & GitHub token bridge (`127.0.0.1:7337`).
- [cli/runner/pty_session.py](file:///home/zelvis/Projects/Archon/cli/runner/pty_session.py) — PTY child shell lifecycle manager.
- [cli/runner/token_store.py](file:///home/zelvis/Projects/Archon/cli/runner/token_store.py) — Keyring / `~/.archon` token persistence.
- [cli/tests/](file:///home/zelvis/Projects/Archon/cli/tests) — Tests: `test_ci_heal.py`, `test_discord_setup.py`, `test_platform_milestone1.py`, `test_platform_milestone2.py`, `test_platform_milestone3.py`, `test_platform_milestone4.py`, `test_runner.py`, `test_tui.py`.

### `docs/`
- [docs/PLATFORM_ARCHITECTURE.md](file:///home/zelvis/Projects/Archon/docs/PLATFORM_ARCHITECTURE.md) — Target local-first platform design decisions and 4-milestone roadmap.
- [docs/cli_commands.md](file:///home/zelvis/Projects/Archon/docs/cli_commands.md) — CLI flag & subcommand reference.

---

## 2. Archon Copilot IDE (`copilot_ide/`)

### Compose, Proxy & Deployment
- [copilot_ide/docker-compose.yml](file:///home/zelvis/Projects/Archon/copilot_ide/docker-compose.yml) — Local development Compose stack; mounts `../conformance:/app/conformance:ro` and `../cli:/app/cli:ro` into `orchestrator-service`; `evaluation-service` gated by `profiles: ["eval"]`.
- [copilot_ide/docker-compose.prod.yml](file:///home/zelvis/Projects/Archon/copilot_ide/docker-compose.prod.yml) — Production Compose stack matching live `conformance` / `cli` mounts and `eval` profile.
- [copilot_ide/Caddyfile](file:///home/zelvis/Projects/Archon/copilot_ide/Caddyfile) — Reverse proxy configuration.

### `copilot_ide/services/orchestrator_service/app/` — Central Gateway (:8000)
- [copilot_ide/services/orchestrator_service/app/main.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/orchestrator_service/app/main.py) — Slim FastAPI app assembly, middleware, startup/shutdown hooks, and router registration.
- [copilot_ide/services/orchestrator_service/app/config.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/orchestrator_service/app/config.py) — Service URLs, model settings, `WORKSPACE_ROOT`, and timeout settings.
- `routers/` — Route modules:
  - [health_rag.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/orchestrator_service/app/routers/health_rag.py) (`/health`, `/api/database`, `/api/search`, `/api/ingest`, `/api/ingest-workspace` with in-process SCIP fallback when `ingestion-service` is unreachable)
  - [workspace.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/orchestrator_service/app/routers/workspace.py) (`/api/files`, `/api/file`, `/api/workspaces`, `/api/workspace/upload-folder`, `/api/workspace/search`, `/api/flow-trace`, `/api/knowledge-graph`, `/api/suggest-context`)
  - [terminal.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/orchestrator_service/app/routers/terminal.py) (`/api/terminal/exec`)
  - [github.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/orchestrator_service/app/routers/github.py) (`/api/github/*`)
  - [agent.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/orchestrator_service/app/routers/agent.py) (`/api/generate`, `/api/models`)
  - [auth.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/orchestrator_service/app/routers/auth.py) (`/api/auth/*`: register, login, logout, me, status, profile)
  - [memory.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/orchestrator_service/app/routers/memory.py) (`/api/memory/*`: per-user persistent state, recent repos/tabs, chat threads, studio snapshots)
  - [cloud_models.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/orchestrator_service/app/routers/cloud_models.py) (`/api/cloud/models`)
  - [conformance.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/orchestrator_service/app/routers/conformance.py) (`/api/conformance/*`, mounted cleanly via `conformance.studio.api`)
- `services/` — Business helpers & hosted SCIP fallback:
  - [memory_db.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/orchestrator_service/app/services/memory_db.py) — Embedded SQLite store (`users`, `sessions`, `user_memory`, `recent_projects`, `chat_threads`, `studio_snapshots`) with `scrypt` password hashing and hashed session tokens.
  - [auth_deps.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/orchestrator_service/app/services/auth_deps.py) — Pure ASGI `AuthGuardMiddleware` (SSE-safe, CORS-safe) + `require_user` dependency (`ARCHON_AUTH_REQUIRED=0` local bypass).
  - [workspace_paths.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/orchestrator_service/app/services/workspace_paths.py) — Workspace path normalization & containment validation.
  - [llm_providers.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/orchestrator_service/app/services/llm_providers.py) — OpenAI, Anthropic, Gemini, and Ollama SSE streaming/listing helpers.
  - [knowledge_graph.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/orchestrator_service/app/services/knowledge_graph.py) — Hosted SCIP extractor & lexical BM25-style fallback (`extract_scip_with_fallback`, `local_fallback_search`, `build_graph_payload`).
  - [context_suggester.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/orchestrator_service/app/services/context_suggester.py) — Graph-based context file suggestions.
  - [flow_tracer.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/orchestrator_service/app/services/flow_tracer.py) — Cross-file execution flow tracer.
  - [github_workspace.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/orchestrator_service/app/services/github_workspace.py) — GitHub repo cloning & workspace session management.
- `ci_approvals/` — CI/Jenkins approval workflows:
  - `models.py`, `store.py`, `views.py`, `whatsapp.py`, `discord_bot.py`, `prompted_changes.py`, `worker.py`, `router.py` (`/api/ci/approvals/*`).

### `copilot_ide/services/arcgen_service/app/` — Architecture Generator (:8004)
- [main.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/arcgen_service/app/main.py), [router.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/arcgen_service/app/router.py), [generator.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/arcgen_service/app/generator.py), [jobs.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/arcgen_service/app/jobs.py), [observability.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/arcgen_service/app/observability.py)
- [llm.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/arcgen_service/app/llm.py), [llm_router.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/arcgen_service/app/llm_router.py), [llm_settings.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/arcgen_service/app/llm_settings.py)
- `phase_a/` (`elicitation_agent.py`, `asr_tracker.py`, `interactive_cli.py`)
- `phase_b/` (`pattern_matcher.py`, `node_generator.py`, `edge_generator.py`, `edge_validator.py`, `normalizer.py`)
- `jury/` (`pipeline.py`, `panel.py`, `aggregate.py`, `case.py`, `models.py`, `roster.py`, `rubric.json`)
- `knowledge_base/` (`loader.py`, 20 JSON architecture patterns), `examples/` (`srs/` formal Markdown SRS documents + sample graphs), `schemas/`, `tools/`.

### Other Copilot Microservices
- `services/rag_service/app/` (:8001) — `main.py`, `config.py`, `search_engine.py` (BM25 + ChromaDB + MS-Marco Cross-Encoder).
- `services/ingestion_service/app/` (:8002) — `main.py`, `config.py`, `chunker.py`, `scip_extractor.py` (also bundled into orchestrator Azure image).
- `services/evaluation_service/app/` (:8003, `eval` profile) — `main.py`, `config.py`, `evaluator.py`, `judge.py`, `metrics.py`, `questions.py`, `codebase_questions.py`, `corpus_loader.py`, `ablation_runner.py`, `storage.py`, `R2ABENCH/`.

### `copilot_ide/frontend/src/app/(studios)/` — Studio Routes
- `page.tsx`, `ArchonHome.tsx` — Sanctuary Home (`/`) with interactive ASCII David canvas, minimal prompt bar, and slash routing (`/gen`, `/conf`, `/edit`, `/discord`).
- `StudioHeader.tsx`, `AuthContext.tsx`, `SoundProvider.tsx`, `ServiceStatus.tsx`, `CommandPalette.tsx`, `ModelsContext.tsx`, `layout.tsx` — Shared top navigation shell (3 core studios + Discord status pill + account menu with persistent memory summary/clear/sign-out + subtle sound mute toggle via `src/lib/soundEngine.ts` + compact `Ctrl+K` palette + minimal service health dot; hidden on `/` and `/login`).
- `login/page.tsx` — Dedicated Sign In / Create Account gate backed by `/api/auth/*`.
- `src/lib/auth.ts` — Bearer token storage, idempotent `window.fetch` interceptor, per-user cache clearing, and auth API client.
- `src/lib/memory.ts` — Per-user persistent memory types, pure helpers, and `/api/memory/*` client.
- `src/lib/slashCommands.ts` — Pure slash-command router (`resolveSlashInput`, `applySlashSideEffects`, `SLASH_HINTS`).
- `src/lib/evalPref.ts` — Browser preference helper toggling Evaluation & Ask studio tabs (`readEvalPref`, `writeEvalPref`).
- `ide/` — Code Editor studio (`page.tsx`, `Sidebar.tsx`, `EditorPane.tsx`, `editorPrefs.ts`, `AgentChat.tsx`, `IdeDialogs.tsx`, `TerminalPanel.tsx`, `ConformancePanel.tsx`, `useIdeStore.ts`).
- `architect/` — Architecture design studio (`page.tsx`).
- `conformance/` — Conformance audit & graph studio (`page.tsx`).
- `discord/` — Dedicated self-serve Discord Bot & Channel Integration portal (`page.tsx`, `DiscordPortal.tsx`).
- `evaluation/` — Evaluation studio (surfaced when `?eval=1` or eval mode is enabled).

### `copilot_ide/frontend/src/app/components/` — Organized UI Modules
- `architect/` — `ArcGenStudio.tsx`, `ArcGenLlmSettings.tsx`, `AgentObservabilityPanel.tsx`, `ArchitectureDiagramViewer.tsx`, `ArchitectureGraph.tsx`, `AtamTradeoffMatrixView.tsx`, `JuryPanel.tsx`, `LlmSetupModal.tsx`, `QualitativeAnalysisView.tsx`.
- `conformance/` — `ConformanceStudio.tsx`, `ConformanceCanvas.tsx`, `BlueprintVsActual.tsx`, `ViolationInsight.tsx`, `RulesetImport.tsx`, `GpuControl.tsx`, `forceLayout.ts`, `forceLayout.worker.ts`, `types.ts`, `archonAuditSnapshot.json`.
- `evaluation/` — `EvaluationDashboard.tsx`, `ExecutiveOverview.tsx`, `Exercise1Models.tsx`–`Exercise6MultiHop.tsx`, `AblationTab.tsx`, `ArchonGuardTab.tsx`, `ClassifierBenchmarkTab.tsx`, `ConformanceEngineTab.tsx`, `HallucinationExplainer.tsx`, `JuryEvaluationTab.tsx`, `JsonDataModal.tsx`, JSON/TS datasets.
- `workspace/` — `CodeKnowledgeGraph.tsx`, `ContextFileChips.tsx`, `AutoForkPromptModal.tsx`, `DiscordSetupModal.tsx`, `GitHubOpenModal.tsx`, `SourcegraphIndexDrawer.tsx`, `commandsContext.ts`, `useRunner.ts`.
- `ui/` — `Dialog.tsx`, `Feedback.tsx`, `Icons.tsx`, `ResizeHandle.tsx`, `RouteDial.tsx`, `StateViews.tsx`, `markdown/{CodeBlock.tsx,FormattedMarkdown.tsx}`.

### `copilot_ide/{docs,benchmarks,scripts}/`
- `docs/` — `LAB4_REPORT.md` and `plans/` (`dataset_augmentation_plan.md`, `evaluation_frontend_plan.md`, `evaluation_service_plan.md`).
- `benchmarks/` — `ablation_report_scip.json`, `evaluation_report.json`, `evaluation_report_llm_judge.json`, `example_api.yaml`.
- `scripts/azure/` — `deploy_azure.sh`, `deploy_azure.ps1`, `update_azure.sh`, `update_frontend.sh`, `find_allowed_regions.sh`, `check_azure_regions.sh`, `check_azure_status.sh`, `install_azure_cli.sh`, `wake_azure.sh`, `sleep_azure.sh`, `acr_probe.json`.
- `scripts/ops/` — `start_prod.sh`, `stop_prod.sh`, `start_all.sh`, `run.sh`, `setup_cloud_vm.sh`, `config_ollama.sh`, `install_ollama.sh`, `ollama_bridge.sh`.
- `scripts/eval/` — `b2b_dataset_generator.py`, `dataset_generator.py`, `run_evaluation.py`, `run_rag_evaluation.py`, `seed_ablation_report.py`, `test_omnikey.py`, `verify_api.py`, `verify_dataset_chunks.py`, `verify_live_pipeline.py`, `verify_microservices.py`.
- `scripts/generate_presentation.js` — Slide generation script.

---

## 3. Experiments, CI/CD, & Runtime Modules

- `experiments/classifier_eval/` — Classifier evaluation harness (`score.py`, `features.py`, `mine.py`, `export_benchmark.py`, `predict_llm.py`, `predict_simple.py`, `vocab.py`, `data/`, `preds/`, `gpu/`).
- `jenkins/` & `Jenkinsfile` — Jenkins JCasC setup and multi-stage CI pipeline (`archon self-check`, pytest suite, audit & Azure rollout).
- `.github/workflows/` — GitHub Actions workflows (`conformance.yml`, `deploy_azure.yml`).
- `kube-pred/` — Standalone Kubernetes/Prometheus runtime anomaly detection package (`collector.py`, `detectors.py`, `exporter.py`, `runner.py`, `tests/`).
- `test_codebases/ecommerce_platform/` — Demo Python codebase with seeded Clean Architecture violations.
