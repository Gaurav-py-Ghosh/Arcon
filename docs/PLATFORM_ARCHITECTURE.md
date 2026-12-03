# Archon Platform Architecture & Implementation Roadmap

Archon is designed to install like `claude` or `agy` (`uv tool install archon-cli` / `pipx install .`), launch instantaneously inside **any project folder** (`cd my-app && archon`), and scale cleanly between a **standalone terminal agent CLI** and a **single-port native Web Studio & Editor** (`archon ui`) without requiring Docker for local development.

---

## 1. Locked-In Design Decisions

1. **Global CLI Install in Any Directory**
   - Installing `archon-cli` provides the global `archon` executable runnable from any directory (`mkdir my-app && cd my-app && archon`).
   - Workspace paths are always resolved relative to the launched project directory (`pwd` / `WORKSPACE_ROOT`), never hardcoded to the Archon source checkout.

2. **Native Zero-Docker Default (`archon ui`)**
   - `archon ui` starts a **single localhost HTTP + WebSocket server** (`127.0.0.1:8420` by default) serving:
     - Prebuilt static Next.js UI bundle (`/ide/`, `/architect/`, `/conformance/`, optional `/ask/` & `/evaluation/`)
     - Orchestrator Gateway routes (`/api/files`, `/api/agent/*`, `/api/github/*`, `/api/cloud/*`, `/api/platform/*`)
     - In-process Conformance Studio (`/api/conformance/*`) and SCIP AST + BM25 search fallback
     - In-process ArcGen architecture synthesizer (`/api/arcgen/*`, gracefully falling back to standard synthesis if optional `google-adk` / `litellm` extras are absent)
     - Native local runner endpoints (`/status`, `/pty` WebSocket real shell, `/github/token`, `/proxy/*`) on the same origin—eliminating CORS issues and Node.js runtime requirements for end users.
   - `archon ui --dev` supports live Next.js hot-reload alongside the native Python backend; Dockerfiles & Compose stacks remain intact for Azure/cloud hosting and optional heavy services (ChromaDB/Cross-Encoder RAG & Evaluation).

3. **Default Entrypoint: Direct Terminal CLI**
   - Running `archon` opens the **standalone interactive terminal CLI** straight onto the `❯` prompt—no Docker Compose or Orchestrator container required for chat, AST conformance checks, or local self-healing.
   - Users switch seamlessly to the Web Editor anytime with `archon ui` or `/ui` inside the TUI.

4. **Unified Configuration, Secrets & Model Roles (`~/.archon/`)**
   - **Global config:** `~/.archon/config.toml` (`$ARCHON_HOME/config.toml`)
   - **Optional project override:** `<workspace>/.archon/config.toml`
   - **Credentials (`SecretStore`):** OS keychain via `keyring` (`service="archon"`), falling back to owner-only (`0o600`) `~/.archon/credentials.json` + legacy `~/.archon_api_keys.json` + environment variables.
   - **One default + role overrides:** Single `active_model` shared across CLI chat, Web Editor, Architect, and Conformance/Heal, with optional per-role overrides (`coder`, `architect`, `classifier`).

5. **First-Class Local Models (No Key Required)**
   - Built-in probing & streaming for **Ollama** (`http://127.0.0.1:11434`), **LM Studio** (`http://127.0.0.1:1234/v1`), and custom **OpenAI-compatible** servers (`vLLM`, `llama.cpp`, SSH tunnels) without forcing fake API keys.
   - Cloud providers (`openai`, `anthropic`, `gemini`, `groq`, `openrouter`, `omnikey`, `freellmapi`) use the same gateway and `archon models` CLI.

6. **Product-First UI Navigation**
   - Landing page redirects to `/ide` rooted on the active project directory.
   - Default header surfaces **`Editor`**, **`Architect`**, and **`Conformance`**, keeping **`Ask`** and **`Evaluation`** tucked behind `archon ui --eval` (`?eval=1`) or the Command Palette.

7. **Cross-Surface Workspace Sync (`<workspace>/.archon/session.json`)**
   - Persists `workspace_path`, `blueprint`, `active_model`, `permission_mode`, and `chat_history` so hopping between `archon` (CLI) and `archon ui` (Web Editor) keeps context synchronized.

8. **Planned Coding Agent & Guard Capabilities (Milestones 2–4)**
   - Unified tool-calling loop (`list_files`, `read_file`, `write_file`, `edit_file`, `search_symbols`, `run_command`, `check_architecture`) with native JSON tool-calls + XML/`SEARCH-REPLACE` fallback for small 4B–8B local models.
   - 3-mode permission toggle (`Ask Approval`, `Auto-Edit Files`, `Full Auto`) switchable via `Shift+Tab` in CLI and a header/panel toggle in Web IDE, backed by 1-click file Undo/Revert.
   - Polyglot Python + TypeScript/JavaScript AST import graphs for full-stack FastAPI + React/Next.js live conformance checking.
   - Flexible `archon init` / "New App" flow generating `.archon/ruleset.json` + project skeleton from a prompt, paired with continuous sub-second AST checking on agent edits.

---

## 2. Implementation Roadmap

| Milestone | Scope | Key Modules |
|---|---|---|
| **Milestone 1** *(Complete)* | Unified `~/.archon` config + `SecretStore` + Cloud/Local `llm_gateway`, `archon models` CLI, standalone `archon` TUI streaming, single-port native `archon ui` server, `.archon/session.json` sync, static UI export | [conformance/platform_config.py](file:///home/zelvis/Projects/Archon/conformance/platform_config.py), [conformance/llm_gateway.py](file:///home/zelvis/Projects/Archon/conformance/llm_gateway.py), [cli/models_cmd.py](file:///home/zelvis/Projects/Archon/cli/models_cmd.py), [cli/ui_server.py](file:///home/zelvis/Projects/Archon/cli/ui_server.py) |
| **Milestone 2** *(Complete)* | Shared agentic coding harness (`list_files`, `read_file`, `write_file`, `edit_file`, `search_symbols`, `run_command`, `check_architecture`) with native + `<edit>`/`SEARCH-REPLACE` fallback, live AST conformance guard, CLI inline diffs, IDE multi-file review, `Shift+Tab` 3-mode approval toggle + Undo | [conformance/agent_harness.py](file:///home/zelvis/Projects/Archon/conformance/agent_harness.py), [cli/tui.py](file:///home/zelvis/Projects/Archon/cli/tui.py), [agent.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/orchestrator_service/app/routers/agent.py), [useAgentChat.ts](file:///home/zelvis/Projects/Archon/copilot_ide/frontend/src/app/(studios)/ide/useAgentChat.ts) |
| **Milestone 3** *(Complete)* | Polyglot Python + TypeScript/JavaScript static import extraction (`tsconfig.json`/`jsconfig.json` path aliases, barrel exports, Node stdlib & npm package classification) for full-stack architecture checking and live TS/JS agent guard | [conformance/extraction.py](file:///home/zelvis/Projects/Archon/conformance/extraction.py), [conformance/graph.py](file:///home/zelvis/Projects/Archon/conformance/graph.py), [conformance/layer_matching.py](file:///home/zelvis/Projects/Archon/conformance/layer_matching.py), [conformance/agent_harness.py](file:///home/zelvis/Projects/Archon/conformance/agent_harness.py) |
| **Milestone 4** *(Complete)* | End-to-end `archon init` / `/init` / `POST /api/platform/init` prompt-and-ArcGen scaffolder, `.archon/ruleset.json` workspace contract auto-detection, IDE Scaffold Wizard & continuous background AST conformance guard | [scaffolder.py](file:///home/zelvis/Projects/Archon/conformance/scaffolder.py), [main.py](file:///home/zelvis/Projects/Archon/cli/main.py), [cloud_models.py](file:///home/zelvis/Projects/Archon/copilot_ide/services/orchestrator_service/app/routers/cloud_models.py), [IDE.tsx](file:///home/zelvis/Projects/Archon/copilot_ide/frontend/src/app/(studios)/ide/IDE.tsx) |
