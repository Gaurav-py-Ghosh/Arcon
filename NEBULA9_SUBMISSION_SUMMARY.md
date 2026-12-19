# Archon — Nebula9 Internship Build Assignment Submission

## Project Overview
**Archon** is an AI agent platform that modernizes legacy codebases by enforcing architectural boundaries. Given a repository, it:
1. **Extracts** the true dependency graph via static AST analysis (Python + TypeScript/JavaScript)
2. **Classifies** modules into architectural layers (glob patterns + LLM fallback)
3. **Audits** against a portable JSON ruleset (Clean Architecture, MVC, Layered, or custom)
4. **Heals** violations in a sandboxed LangGraph workflow with AST anti-gaming guardrails and human-in-the-loop diff approval
5. **Exposes** 8 tools via MCP (SSE + stdio, MCP v1/v2 compatible) for integration with Claude Code, Cursor, or custom clients
6. **Observes** every turn, nested LLM call, token count, tool execution, and conformance check in LangSmith

---

## ✅ Assignment Requirements Met

| Requirement | Implementation |
|---|---|
| **Agent with Tool Calling** | `conformance/agent_harness.py` — 7 coding tools (`list_files`, `read_file`, `write_file`, `edit_file`, `search_symbols`, `run_command`, `check_architecture`) with path containment, validation, copy-on-write overlay, and `max_steps=8`. |
| **MCP (Model Context Protocol)** | `conformance/mcp_server.py` + `conformance/mcp_tools.py` — SSE + stdio transports (MCP v1/v2 compatible) exposing **8 tools** including conformance-gated `apply_changes`. |
| **Orchestration (LangGraph)** | `conformance/healing/agent.py` — stateful gather → plan → patch → verify → approval pause → finalize workflow with retries and checkpointing. |
| **Structured Outputs (Pydantic)** | `conformance/schemas.py`, `conformance/guardrails.py`, `conformance/healing/schemas.py`, `conformance/agent_harness.py`. |
| **Observability (LangSmith)** | `conformance/observability.py` + `arcgen_service/app/observability.py` — nested `RunTree` spans (`agent.turn` → `llm.call.*` / `agent.tool.*` / `conformance.check`) with token usage and latency. |
| **Guardrails** | `conformance/guardrails.py` (prompt-injection detection, delimiter sanitization, shell-command blocklist) + `conformance/healing/guardrails.py` (AST anti-gaming checks & sandbox verification) + LLM failover. |
| **Frontend (Next.js + TS)** | `copilot_ide/frontend/` — IDE, Architect Studio, Conformance Studio, Discord portal. |
| **Streaming + Stop** | SSE streaming + `AbortController` Stop & Retry buttons (`AgentChat.tsx`, `useAgentChat.ts`, `conformance/llm_gateway.py`). |
| **Agent Transparency** | Live `Agent steps (N)`, RAG citations, token/latency/`LangSmith ↗` footer, `HealTraceView`, `AgentObservabilityPanel`. |
| **Human-in-the-Loop** | `Ask` mode default (`Accept All` / `Reject` diffs, `▶ Run` command approval, `Undo Turn`, LangGraph approval pause, CI approval gates in `cli/heal_ci.py`). |
| **UX (Loading/Error/Retry)** | Spinners, skeletons, error states, and retry actions across IDE & Studios. |
| **Extras** | Multi-agent healing + 5-seat Bias Jury, hybrid RAG, generative UI graphs, cross-session `.archon/session.json` memory, eval harnesses (`experiments/classifier_eval/`), multi-provider model routing. |

---

## Quick Start for Evaluators

```bash
# 1. Clone & install
git clone https://github.com/Gaurav-py-Ghosh/Arcon.git
cd Arcon
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -e ".[mcp]"

# 2. Configure (at least one LLM key required for AI features; audits work offline)
cp .env.example .env

# 3. Dogfood self-audit (100% pass, 0 violations)
archon self-check

# 4. Audit demo codebase (shows 4 seeded violations)
archon check test_codebases/ecommerce_platform -b clean

# 5. Launch single-port Web Studio (zero Docker)
archon ui

# 6. List or serve MCP tools
archon mcp tools
archon mcp serve --workspace test_codebases/ecommerce_platform --port 8421
```

---

## Submission Checklist

- [x] **Public GitHub Repository** — Complete source code (`https://github.com/Gaurav-py-Ghosh/Arcon`)
- [x] **`.env.example`** — All keys documented
- [x] **No secrets committed** — Verified clean
- [x] **README** — Setup, architecture, decisions, trade-offs, limitations, AI-assisted fixes
- [x] **Live Deployment Link** — https://archon-ui.gentlemushroom-d7227a19.uaenorth.azurecontainerapps.io
- [ ] **Demo Video (2–5 min, face cam)** — Record using `DEMO_VIDEO_SCRIPT.md`, upload with "Anyone with the link – Viewer"

---

## Links to Fill Before Submitting
- **Repository**: https://github.com/Gaurav-py-Ghosh/Arcon
- **Live Demo**: https://archon-ui.gentlemushroom-d7227a19.uaenorth.azurecontainerapps.io
- **API Health**: https://archon-api.gentlemushroom-d7227a19.uaenorth.azurecontainerapps.io/health
- **ArcGen Health**: https://archon-arcgen.gentlemushroom-d7227a19.uaenorth.azurecontainerapps.io/health
- **Demo Video**: _TODO: paste Google Drive link (Anyone with the link – Viewer)_
- **Deadline**: 21 December 2026, 10:00 PM IST
