# Archon Nebula9 Assignment — Implementation Plan

## Goal
Transform Archon into a **focused AI agent ("Legacy Codebase Modernizer")** with:
1. **MCP Server** — Expose agent tools via Model Context Protocol
2. **LangSmith Observability** — Track LLM calls, tool executions, token usage, latency
3. **Demo Video Script** — 2-5 min face-cam video for submission

---

## 1. MCP Server Implementation

### Files to Create/Modify

| File | Purpose |
|------|---------|
| `conformance/mcp_server.py` | FastMCP server exposing Archon agent tools |
| `conformance/mcp_tools.py` | Tool definitions compatible with MCP |
| `cli/mcp_cmd.py` | CLI command `archon mcp serve` |
| `pyproject.toml` | Add `mcp` dependency, optional-dependency group |

### MCP Tools to Expose (from `HARNESS_TOOLS` in `agent_harness.py`)
- `list_files` — List workspace files
- `read_file` — Read file with line ranges
- `write_file` — Create/overwrite file
- `edit_file` — SEARCH/REPLACE edits
- `search_symbols` — Search code symbols
- `check_architecture` — Run conformance check
- `run_command` — Execute shell command (gated)

### Transport
- **SSE** (Server-Sent Events) on `/mcp/sse` — for remote clients
- **stdio** — for local Claude Code / Cursor integration

---

## 2. LangSmith Observability Implementation

### Files to Create/Modify

| File | Purpose |
|------|---------|
| `conformance/observability.py` | LangSmith wrapper (tracing, token counting, latency) |
| `conformance/llm_gateway.py` | Add LangSmith callbacks to `stream_chat` and `complete_agent_step` |
| `conformance/agent_harness.py` | Trace agent turns, tool calls, conformance checks |
| `pyproject.toml` | Add `langsmith` dependency |

### What to Trace
| Span | Attributes |
|------|------------|
| `agent.turn` | model, role, step_count, permission_mode |
| `agent.tool_call` | tool_name, args_summary, duration_ms, success |
| `llm.call` | provider, model, prompt_tokens, completion_tokens, latency_ms |
| `conformance.check` | blueprint, score, violations_count, cycles_count |
| `mcp.request` | method, tool_name, duration_ms |

### Environment Variables
```bash
LANGSMITH_API_KEY=...
LANGSMITH_PROJECT=archon-nebula9
LANGSMITH_TRACING_V2=true
```

---

## 3. Demo Video Script (2-5 minutes)

### Structure
| Segment | Duration | Content |
|---------|----------|---------|
| **Hook** | 15s | "I built an AI agent that modernizes legacy codebases..." |
| **Problem** | 30s | Show messy ecommerce codebase with violations |
| **Architecture** | 45s | MCP + LangGraph + Conformance Engine diagram |
| **Live Demo** | 90s | Agent fixes violations in real-time |
| **Code Walkthrough** | 45s | Show one interesting piece (conformance guard) |
| **Technical Decision** | 30s | Why AST-based graphs + MCP + deterministic healing |
| **Close** | 15s | Links, thanks |

### Key Demo Flow
1. Open Conformance Studio (`archon ui`)
2. Load `test_codebases/ecommerce_platform` → shows violations
3. Launch agent: "Fix all architectural violations in this codebase"
4. Watch: agent reads → analyzes → edits → re-checks → passes
5. Show LangSmith trace in background

---

## 4. Implementation Order

1. **Add dependencies** → `pyproject.toml`
2. **LangSmith observability** → `observability.py` + integrate into `llm_gateway.py` + `agent_harness.py`
3. **MCP Server** → `mcp_server.py` + `mcp_tools.py` + `cli/mcp_cmd.py`
4. **Update CLI** → Add `archon mcp serve` command
5. **Test locally** → `archon mcp serve` + connect from Claude Code
6. **Record demo** → Follow script
7. **Push to GitHub** → Clean repo, add `.env.example`, write README
8. **Deploy** → Docker Compose on VPS / Render / Fly.io
9. **Submit** → Form + video link

---

## 5. Files to Touch (Summary)

### New Files
- `conformance/mcp_server.py`
- `conformance/mcp_tools.py`
- `conformance/observability.py`
- `cli/mcp_cmd.py`

### Modified Files
- `pyproject.toml` — add `mcp`, `langsmith` deps
- `conformance/llm_gateway.py` — add LangSmith callbacks
- `conformance/agent_harness.py` — add tracing to agent turns
- `cli/main.py` — import `mcp_cmd` group

---

## 6. Success Criteria

- [ ] `archon mcp serve` starts MCP server on `http://127.0.0.1:8421/mcp/sse`
- [ ] Claude Code can connect to MCP and call `check_architecture`, `edit_file`, etc.
- [ ] LangSmith project shows traces for: LLM calls, tool calls, agent turns, conformance checks
- [ ] Demo video recorded (2-5 min, face cam, shows working agent)
- [ ] Public GitHub repo with `.env.example` and comprehensive README
- [ ] Live deployment accessible
- [ ] Submitted before **Dec 21, 10 PM IST**

---

## 7. Risk Mitigation

| Risk | Mitigation |
|------|------------|
| MCP stdio transport complex | Start with SSE only; stdio as stretch |
| LangSmith rate limits | Batch spans, sample if needed |
| Demo flaky | Rehearse 2x, record backup take |
| Time crunch | Prioritize: LangSmith → MCP → Demo → Deploy |