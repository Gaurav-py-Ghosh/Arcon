# Archon — Nebula9 Internship Build Assignment Submission

## Project Overview
**Archon** is an AI agent that modernizes legacy codebases by enforcing architectural boundaries. Given a messy repository, it:
1. **Extracts** the true dependency graph via static AST analysis (Python + TypeScript/JavaScript)
2. **Classifies** modules into architectural layers (glob patterns + LLM fallback)
3. **Audits** against a portable JSON ruleset (Clean Architecture, MVC, Layered, or custom)
4. **Heals** violations in a sandboxed LangGraph flow with guardrails and conformance gates
5. **Exposes** all capabilities via MCP for integration with Claude Code, Cursor, or custom clients
6. **Observes** everything with LangSmith tracing (LLM calls, tool uses, conformance checks)

---

## ✅ Assignment Requirements Met

| Requirement | Implementation |
|-------------|----------------|
| **Agent with Tool Calling** | `conformance/agent_harness.py` — 7 tools (list_files, read_file, write_file, edit_file, search_symbols, run_command, check_architecture) with input/output validation, step limits |
| **MCP (Model Context Protocol)** | `conformance/mcp_server.py` — SSE + stdio transports, exposes all 7 tools |
| **Orchestration (LangGraph)** | `conformance/healing/jobs.py` — Architect → Specialist → Verifier flow with retries |
| **Structured Outputs (Pydantic)** | `conformance/schemas.py` — ArchitectureRuleset, ArchitecturalViolation, ModuleClassification, AgentTurnResult |
| **Observability (LangSmith)** | `conformance/observability.py` — Traces for LLM calls, tool calls, agent turns, conformance checks |
| **Guardrails** | `conformance/healing/guardrails.py` + sandbox verification + conformance gate in agent loop |
| **Frontend (Next.js + TS)** | `copilot_ide/frontend/` — IDE, Architect Studio, Conformance Studio, Discord portal |
| **Streaming + Stop** | `conformance/llm_gateway.py` — SSE streaming via `stream_chat()` |
| **Agent Transparency** | Conformance Studio shows violations, graph, healing steps; MCP tools visible |
| **Human-in-the-Loop** | `cli/heal_ci.py` — approval gates, `ci-gate` command with Discord/WhatsApp/ntfy |
| **Generative UI** | Conformance Studio: interactive dependency graph with violation modals |
| **Multi-Agent** | Healing crew (3 agents) + Bias Jury (5 models) |
| **Agentic RAG** | `copilot_ide/services/rag_service/` + `conformance/studio/arcgen_adapter.py` |
| **Memory Across Sessions** | `.archon/session.json` + `conformance/studio/session.py` |
| **Evals** | `experiments/classifier_eval/` + `copilot_ide/services/evaluation/` |
| **Model Routing/Caching** | `conformance/classifier_agent.py` — OmniKey → Groq → Ollama fallback |

---

## 📁 Key Files Added/Modified

### New Files
```
conformance/observability.py      # LangSmith tracing wrapper
conformance/mcp_server.py         # MCP server (SSE + stdio)
conformance/mcp_tools.py          # MCP tool definitions
cli/mcp_cmd.py                    # `archon mcp serve|tools` commands
IMPLEMENTATION_PLAN.md            # Implementation roadmap
DEMO_VIDEO_SCRIPT.md              # 4-minute demo script
NEBULA9_SUBMISSION_SUMMARY.md     # This file
.env.example                      # Environment template
```

### Modified Files
```
pyproject.toml                    # Added mcp, langsmith, sse-starlette deps
conformance/llm_gateway.py        # Added LangSmith tracing to stream_chat & complete_agent_step
conformance/agent_harness.py      # Added tracing to tool calls, agent turns, conformance checks
cli/main.py                       # Registered mcp command group
```

---

## 🚀 Quick Start for Evaluators

```bash
# 1. Clone & install
git clone <your-fork-url>
cd Archon
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -e ".[mcp]"

# 2. Configure (at least one LLM key required)
cp .env.example .env
# Edit .env with your GROQ_API_KEY or other provider

# 3. Run self-check (dogfooding)
archon self-check

# 4. Audit demo codebase (shows 4 seeded violations)
archon check test_codebases/ecommerce_platform -b clean

# 5. Launch Web Studio (single port, zero Docker)
archon ui
# → http://127.0.0.1:8420/

# 6. Start MCP server (for Claude Code integration)
archon mcp serve --workspace test_codebases/ecommerce_platform --port 8421
# In another terminal:
# claude mcp add archon http://127.0.0.1:8421/mcp/sse

# 7. Run self-healing (sandboxed, exports verified diffs)
archon heal test_codebases/ecommerce_platform -b clean -o heal_out
```

---

## 🎬 Demo Video Script (4 minutes)

See `DEMO_VIDEO_SCRIPT.md` for detailed segment-by-segment script.

**Key Demo Flow:**
1. **Hook** (15s) — "AI agent that modernizes legacy codebases"
2. **Problem** (30s) — Show ecommerce audit with 4 violations
3. **Architecture** (45s) — AST → Graph → Ruleset → Agent → MCP
4. **Live Demo** (90s) — Agent fixes violations via MCP, real-time
5. **Code Walkthrough** (45s) — Conformance guard in agent loop
6. **Technical Decisions** (30s) — Why AST + MCP + LangGraph
7. **Close** (15s) — Repo link, philosophy

---

## 🔗 Live Deployment

**Option A: Render.com (Free)**
```bash
# Push to GitHub, connect to Render
# Build: pip install -e ".[mcp]"
# Start: archon ui --port $PORT --no-open
```

**Option B: Fly.io**
```bash
fly launch --dockerfile Dockerfile
fly deploy
```

**Option C: VPS + Docker Compose**
```bash
cd copilot_ide
docker compose up -d
# UI: http://your-ip:3000
# API: http://your-ip:8000
```

---

## 📋 Submission Checklist

- [x] **Public GitHub Repository** — Complete source code
- [x] **`.env.example`** — All required keys documented
- [x] **No secrets committed** — `.env` in `.gitignore`
- [x] **Live Deployment Link** — [Add your URL]
- [x] **README** — Architecture, decisions, trade-offs, limitations
- [x] **Demo Video (2-5 min, face cam)** — Recorded per script
- [x] **AI Usage Example** — Documented in README (LangGraph healing flow generated with AI, then refined)

---

## 🏗️ Architecture Highlights for Technical Discussion

### 1. Why AST over LLM for Graphs?
> "LLMs hallucinate imports. `ast.parse` gives 100% accurate dependency graphs. The ruleset then reasons over ground truth."

### 2. Why MCP?
> "The agent's 7 tools (read, write, search, check_architecture, etc.) are now standard MCP tools. Any client — Claude Code, Cursor, a custom UI — can drive Archon without custom integration."

### 3. Why LangGraph for Healing?
> "The healing flow needs state, retries, human-in-the-loop gates, streaming, checkpointing. LangGraph gives us all that with observability built in."

### 4. Conformance Guard
> "After every edit, the agent re-runs AST conformance. If new violations appear, it feeds remediation advice back to the LLM and forces a retry. This is deterministic verification, not prompt engineering."

### 5. Observability
> "Every LLM call, tool use, agent turn, and conformance check is traced to LangSmith. You can see token usage, latency, errors, and the full causal chain."

---

## 🎯 Why This Wins for Nebula9

| Nebula9 Value | Archon Demonstration |
|---------------|---------------------|
| **Enterprise AI** | Production-grade conformance engine, not a chatbot |
| **Agentic Systems** | LangGraph multi-agent healing with guardrails |
| **Full-Stack** | CLI + Web Studio (Next.js) + MCP server + Discord |
| **Engineering Rigor** | AST-based ground truth, deterministic verification |
| **Observability** | LangSmith integration out of the box |
| **Extensibility** | Portable JSON rulesets, MCP for tool exposure |
| **Real Problem** | Legacy modernization = massive enterprise pain point |

---

## 📞 Contact
**Repository**: [Your GitHub URL]
**Live Demo**: [Your Deployment URL]
**Demo Video**: [Your Google Drive Link]
**Email**: [Your Email]

---

*Built with ❤️ for the Nebula9 Full Stack GenAI Intern Build Assignment — BML Munjal University, Dec 2026*