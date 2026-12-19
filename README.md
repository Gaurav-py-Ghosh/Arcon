# Archon

**Architecture Generation, Structural Conformance & Guarded Coding Platform**

Archon generates software architectures from requirements, deterministically audits Python and TypeScript/JavaScript codebases against architecture contracts (layer boundaries, circular dependencies, drift), self-heals violations in an isolated sandbox, and provides a unified CLI, TUI, Web Studio, and Discord bot.

> **Core philosophy:** Dependency graphs always come from static AST analysis (never LLM guesses). Rules live in portable JSON contracts (`.archon/ruleset.json`). LLMs are used only for semantic layer classification, architecture synthesis, and guarded code edits.

---

## Live Deployment (Azure Container Apps)

- **Web Studio (UI):** https://archon-ui.gentlemushroom-d7227a19.uaenorth.azurecontainerapps.io
  - Quick routes: [`/conformance`](https://archon-ui.gentlemushroom-d7227a19.uaenorth.azurecontainerapps.io/conformance) · [`/ide`](https://archon-ui.gentlemushroom-d7227a19.uaenorth.azurecontainerapps.io/ide) · [`/architect`](https://archon-ui.gentlemushroom-d7227a19.uaenorth.azurecontainerapps.io/architect)
- **Orchestrator API Health:** https://archon-api.gentlemushroom-d7227a19.uaenorth.azurecontainerapps.io/health
- **ArcGen Service Health:** https://archon-arcgen.gentlemushroom-d7227a19.uaenorth.azurecontainerapps.io/health

---

## Choose How to Run Archon

| Mode | Best For | Requirements | Starts At |
|---|---|---|---|
| **CLI & Interactive TUI** | Audits, scaffolding, terminal coding agent, CI gates | Python 3.10+ | Terminal (`archon`) |
| **Native Single-Port Web Studio** | Full local IDE + Architect + 5-Model Bias Jury + Conformance + Discord UI (zero Docker) | Python 3.10+ & Node 20+ | `http://127.0.0.1:8420/` |
| **Full Docker Compose Stack** | All microservices including hybrid RAG search & dedicated ArcGen container | Docker Compose | `http://localhost:3000/` |

> **Offline audits work out of the box** — no API key or LLM is needed for `archon check`, `archon self-check`, or `archon init`.

---

## 1. Quick Start — Native CLI & TUI (Zero Docker)

### Install

**Linux / macOS:**
```bash
git clone https://github.com/Gaurav-py-Ghosh/Arcon.git
cd Arcon
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -e ".[runner]"
```

**Windows (PowerShell):**
```powershell
git clone https://github.com/Gaurav-py-Ghosh/Arcon.git
cd Arcon
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install -e ".[runner]"
```

### Verify Installation

```bash
archon self-check
archon check test_codebases/ecommerce_platform -o audit_report.html
```

### Configure a Model (Local or Cloud)

Run the interactive model setup once — settings and keys are saved securely under `~/.archon/` and shared across the CLI, TUI, Web Studio, and Discord bot (no manual `.env` editing required):

```bash
archon models
```

Supported providers:
- **Local servers (no API key needed):** Ollama, LM Studio, vLLM, llama.cpp (any OpenAI-compatible endpoint)
- **Cloud providers:** OpenAI, Anthropic, Google Gemini, Groq, FreeLLMAPI

### Launch the Interactive Terminal Agent (TUI)

```bash
archon
```

Inside the TUI:
- Press **`Shift+Tab`** to cycle edit permissions: `Ask Approval` → `Auto-Edit` → `Full Auto`.
- Slash commands: `/init`, `/audit`, `/heal`, `/models`, `/discord`, `/ui`, `/help`.

---

## 2. Running the Web Studio

### Option A — Single-Port Native Server (Zero Docker, Recommended for Local Dev)

After completing Section 1 (`pip install -r requirements.txt && pip install -e ".[runner]"`), launch the single-port studio directly from any project directory:

```bash
archon ui
```

- Opens **`http://127.0.0.1:8420/`** with everything running in-process on one port: **Home slash router**, **IDE**, **Architect + 5-seat Bias Jury** (works natively on Groq, OmniKey/Gemini, or local Ollama with zero extra containers), **Conformance**, **sandboxed auto-healing**, **Discord Gateway bridge**, and **PTY terminal**.
- On the first run, if `copilot_ide/frontend/out/` has not been built yet and Node 20+ is installed, `archon ui` automatically builds the static frontend bundle for you (you can also prebuild or rebuild anytime with `cd copilot_ide/frontend && npm ci && npm run build:static`).
- From the Home (`/`) prompt bar, type `/gen [requirements]` (Architect + Bias Jury), `/conf [path]` (Conformance), `/edit [file]` (Editor), `/discord` (Discord portal), or any coding prompt.
- Add `--no-open` to skip opening a browser tab, `--port <PORT>` to change the port, or `archon ui --dev` for live Next.js hot reload on `:3000`.

---

### Option B — Full Docker Compose Stack

Starts the complete microservice suite (**UI**, **Orchestrator**, **Hybrid RAG**, **SCIP Ingestion**, and **ArcGen**):

```bash
cd copilot_ide
docker compose up -d --build
```

Optional profiles:
```bash
# Include Evaluation Dashboard (:8003)
docker compose --profile eval up -d

# Include remote Kev-9B GPU tunnel agent (requires CLF_HOST & KEV_SSH_DIR in copilot_ide/.env)
docker compose --profile gpu up -d
```

Optional native host terminal inside the browser IDE (runs on `127.0.0.1:7337`):
```bash
archon runner --no-browser
```

---

### Web Studio Routes & Service Ports

| Surface / Service | Native `archon ui` | Docker Compose | Purpose |
|---|---|---|---|
| **Home & Slash Router** | `http://127.0.0.1:8420/` | `http://localhost:3000/` | Interactive ASCII David sanctuary & `/gen`, `/conf`, `/edit`, `/discord` prompt bar |
| **Code Editor (IDE)** | `http://127.0.0.1:8420/ide/` | `http://localhost:3000/ide` | File tree, CodeMirror editor, live agent, conformance sidebar, terminal (`Ctrl+\``) |
| **Architect Studio** | `http://127.0.0.1:8420/architect/` | `http://localhost:3000/architect` | Guided design, spec-to-architecture synthesis, patterns, ATAM tradeoffs |
| **Conformance Studio** | `http://127.0.0.1:8420/conformance/` | `http://localhost:3000/conformance` | Interactive dependency graph, layer drift, sandboxed auto-healing |
| **Discord Portal** | `http://127.0.0.1:8420/discord/` | `http://localhost:3000/discord` | Bot token setup, 1-click OAuth2 invite, server/channel picker, Gateway bridge |
| **Orchestrator API** | Built into `:8420` | `http://localhost:8000` | Central FastAPI gateway + conformance + platform config |
| **RAG Service** | Lexical fallback built in | `http://localhost:8001` | Hybrid BM25 + ChromaDB + Cross-Encoder search |
| **Ingestion Service** | SCIP fallback built in | `http://localhost:8002` | OpenAPI / Markdown / SCIP indexing |
| **ArcGen Service** | Built into `:8420` (incl. 5-seat Bias Jury) | `http://localhost:8004` | Dedicated SRS-to-architecture + multi-model Bias Jury service |
| **Local PTY Runner** | Built into `:8420` | `http://127.0.0.1:7337` | Native host shell + OS keychain GitHub token bridge (`archon runner`) |

> **IDE shortcuts:** `Ctrl+K` / `⌘K` Command Palette · `Ctrl+P` Quick Open File · `Ctrl+\`` Toggle Terminal · `Ctrl+S` Save · `Shift+Tab` Cycle Agent Permission Mode.

---

## 3. Common Day-to-Day Workflows

### Initialize or Scaffold a Project

Create a `.archon/ruleset.json` contract (and optional starter code) for Python, TypeScript/React, or Fullstack:

```bash
# Add a Clean Architecture contract to an existing folder
archon init . -b clean -s none

# Scaffold a brand-new Python or TypeScript workspace
archon init my-service -b clean -s python
archon init my-web-app -b clean -s ts
archon init my-app -b clean -s fullstack
```

### Audit & Export Reports

```bash
# Audit current project (auto-detects .archon/ruleset.json if present)
archon check .

# Audit with a built-in blueprint preset (clean, mvc, 3tier, archon)
archon check ./path/to/repo -b clean

# Export visual HTML, JSON, or PR-ready Markdown report
archon check ./path/to/repo -o audit_report.html
archon check ./path/to/repo -o audit_report.json
archon check ./path/to/repo -o audit_report.md

# Enforce a minimum health threshold in CI (exits non-zero on failure)
archon check ./path/to/repo -t 90.0
```

### Sandboxed Self-Healing

```bash
# Generate verified architectural fixes in an isolated sandbox
archon heal test_codebases/ecommerce_platform -b clean -o archon_heal_out

# Apply approved patches and re-verify conformance
archon apply-heal archon_heal_out/heal_report.json --verify
```

### MCP Server (Claude Code / Cursor / External Agents)

```bash
# Inspect exposed MCP tools
archon mcp tools

# Start SSE MCP server (exposes 8 tools incl. check_architecture & gated apply_changes)
archon mcp serve --workspace test_codebases/ecommerce_platform --port 8421

# Or run over stdio (clean stderr banners for MCP JSON-RPC frames)
archon mcp serve --transport stdio --workspace test_codebases/ecommerce_platform
```

Full CLI reference: [docs/cli_commands.md](docs/cli_commands.md).

---

## 4. Connecting Discord (Self-Serve, No Public Tunnel Needed)

Anyone running Archon locally can invite their own Discord bot to any channel and run `/ask`, `/audit`, and `/change` from Discord — with **zero ngrok/cloudflared tunnel required** via the built-in outbound Local Gateway Bridge.

### Via the Web Portal (Easiest)

1. Open **`/discord`** (`http://127.0.0.1:8420/discord/` or `http://localhost:3000/discord`), or click **Discord** in the top header.
2. **Step 1 — Bot Token:** Create an app in the [Discord Developer Portal](https://discord.com/developers/applications) → **Bot** tab → copy **Token** and save it (Application ID is auto-detected).
3. **Step 2 — Invite & Channel:** Click **Invite Bot to Discord Server ↗**, then click **Load Servers & Channels** to pick your server and default `#channel`.
4. **Step 3 — Activate:** Click **Start Bridge** and **Sync Slash Commands**, then click **Send Test Card**.

*(Prefer outbound notifications only? Switch to **Quick Channel Webhook** on the `/discord` page and paste any Discord channel webhook URL.)*

### Via the CLI

```bash
archon discord setup --bot-token "<BOT_TOKEN>" --bridge
archon discord invite --open
archon discord sync-commands
archon discord test
archon discord bridge
```

---

## 5. Stopping Everything Cleanly

- **Native `archon ui` or `archon runner`:** press `Ctrl+C` in the terminal running it.
- **Docker Compose stack:**
  ```bash
  cd copilot_ide
  docker compose down
  ```
- **Verify no containers remain:**
  ```bash
  docker ps
  ```

---

## 6. Running Tests & Verification

```bash
# Architecture self-conformance check
archon self-check

# Python backend, CLI & ArcGen test suites (works natively without Docker)
pytest -q
(cd copilot_ide/services/arcgen_service && pytest -q)

# Frontend unit tests, typecheck & static export verification
cd copilot_ide/frontend
node --test src/lib/*.test.mjs
npx tsc --noEmit
npm run build:static
```

---

## 7. Repository Layout

```text
Archon/
├── conformance/                  # Polyglot AST extractor, NetworkX/Tarjan graph engine, ruleset checker,
│                                 # platform config, LLM gateway, coding agent harness, scaffolder,
│                                 # Discord bridge, studio API, and sandboxed auto-healing
├── cli/                          # `archon` CLI (`check`, `self-check`, `init`, `ui`, `tui`, `models`,
│                                 # `discord`, `heal`, `runner`, CI approval gates)
├── copilot_ide/
│   ├── frontend/                 # Next.js Web Studio (/ide, /architect, /conformance, /discord)
│   ├── services/                 # FastAPI microservices (orchestrator, rag, ingestion, arcgen, evaluation)
│   └── docker-compose.yml        # Full local microservice stack
├── context/CODEBASE_MAP.md       # File-by-file module & route index
├── docs/
│   ├── cli_commands.md           # Full CLI cheat sheet
│   └── PLATFORM_ARCHITECTURE.md  # Local-first platform architecture notes
├── jenkins/ & Jenkinsfile        # Optional Jenkins CI container & pipeline
├── kube-pred/                    # Standalone Kubernetes/Prometheus runtime anomaly detection
├── experiments/classifier_eval/  # Layer classifier evaluation harness
└── test_codebases/               # Sample codebases with seeded violations (e.g. ecommerce_platform)
```

---

## 8. Architecture, Technical Decisions & Trade-offs

| Component | Design Choice | Alternative Considered | Rationale & Trade-off |
|---|---|---|---|
| **Dependency Graph Extraction** | Deterministic static AST (`conformance/extraction.py` -> `conformance/graph.py`, NetworkX DiGraph + Tarjan SCC cycles) | LLM-parsed dependency graph | Dependency graphs must be 100% reproducible; LLMs hallucinate imports while `ast.parse` is exact, at the cost of not tracing runtime `importlib` dynamics. |
| **Ruleset Contract** | Portable Pydantic JSON (`.archon/ruleset.json`, `conformance/schemas.py`) | Hardcoded layer rules in Python | Allows any generated ArcGen architecture or custom repo contract to be versioned and audited identically without code edits. |
| **Self-Healing Orchestration** | LangGraph sandbox loop (`conformance/healing/agent.py`) + Human-in-the-Loop `SEARCH`/`REPLACE` diff approval (`EditorPane.tsx`, `ConformancePanel.tsx`) | Single-shot unguarded LLM file rewrite | Sandboxed re-checking catches regressions before touching the real tree, and explicit Accept/Reject diff gates prevent unreviewed writes; slightly slower than blind auto-apply. |
| **Architecture Evaluation** | Deterministic ATAM pattern scoring (`phase_b`) + blind multi-model Bias Jury (`arcgen_service/app/jury/`) | Single-model self-critique | Isolating jurors with `include_contents="none"` and blind judging avoids self-confirmation bias, trading extra API latency/tokens (toggleable via **Bias jury** switch). |
| **Tool Exposure & Tracing** | MCP Server (`archon mcp serve`, `conformance/mcp_server.py`) + LangSmith RunTree/usage spans (`conformance/observability.py`, `arcgen_service/app/observability.py`) | Custom closed REST calls + plain print logs | External clients (Claude Code, Cursor) can inspect/heal repositories via standard MCP tools, and every step/LLM call/token/latency is observable in both UI and LangSmith. |
| **Input & Command Guardrails** | Deterministic prompt-injection & delimiter sanitization + shell-command blocklist (`conformance/guardrails.py`) + AST anti-gaming checks (`conformance/healing/guardrails.py`) | Relying solely on system prompt instructions | Blocks instruction overrides, secret exfiltration, and destructive shell commands before LLM/tool execution; regex-based screening is fast and deterministic, though novel obfuscated attacks still need HITL review. |

---

## 9. Known Limitations

- **Cloud Rate Limits:** Free-tier Groq models (`openai/gpt-oss-20b` / `openai/gpt-oss-120b`) enforce an **8,000 TPM** limit; rapid consecutive multi-juror Bias Jury runs can trigger short HTTP 429 cooldowns (toggle **Bias jury** off or allow ~20–30s between full jury runs).
- **Dynamic Imports:** Static AST parsing cannot resolve runtime reflection or computed `importlib.import_module(...)` targets.
- **Stateless Cloud Demo Persistence:** On hosted Azure Container Apps, uploaded/cloned target repos and ephemeral workspace state reset across container cold starts (local `archon ui` or Docker volume mounts persist on disk).

---

## 10. AI-Assisted Development Notes

AI coding tools accelerated UI, MCP, and pipeline scaffolding; every generated integration was verified against tests and real execution, including fixes where AI-generated code fell short:

1. **Missing Base Method (`NotImplementedError`):** An AI-updated `ResilientLLMClient` inherited `BaseLLMClient` without overriding `generate_json()`, crashing ArcGen SRS normalization until implemented cleanly across failover tiers.
2. **Groq 429 Regex Unit Mismatch & Token Burn:** Early retry handling matched `...s` but ignored millisecond retry windows (`try again in 667.5ms`), triggering unnecessary 15s-threshold model swaps while default hidden reasoning burned through Groq's 8k TPM bucket — fixed via `_parse_retry_after_seconds` (parsing both `ms` and `s`) and `_apply_groq_model_options` (`reasoning_effort="low"` on `gpt-oss` models).
3. **Workspace Blueprint Path Drift:** Generated ArcGen architectures initially saved to `<WORKSPACE_ROOT>/architecture` while Conformance's `blueprints.py` scanned only `copilot_ide/architecture`; fixed by unifying multi-directory discovery (`scan_blueprints()`) and live `no-store` blueprint refreshes across Studio and IDE panels.
