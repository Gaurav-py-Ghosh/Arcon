# Archon Nebula9 Demo Video Script (2-5 minutes)

## Overview
- **Target Length**: 3-4 minutes
- **Format**: Face cam + screen recording
- **Style**: Conversational, technical but accessible

---

## Segment 1: Hook (0:00 - 0:15)
**Visual**: Face cam, terminal in background
**Script**:
> "Hey! I'm [Name], and I built **Archon** — an AI agent that modernizes legacy codebases by enforcing architectural boundaries. Give it a messy repo, and it outputs verified, conforming code with a full audit trail. Let me show you."

---

## Segment 2: The Problem (0:15 - 0:45)
**Visual**: Split screen — face cam + VS Code / Conformance Studio
**Actions**:
1. Open `archon ui` → Conformance Studio
2. Load `test_codebases/ecommerce_platform`
3. Run audit against Clean Architecture blueprint
4. Show violations: "Presentation → Infrastructure" bypassing Application layer

**Script**:
> "Here's a typical e-commerce codebase. It *looks* clean — Domain, Application, Infrastructure, Presentation layers. But watch what happens when we audit it against Clean Architecture rules..."
> 
> *[Run audit]*
> 
> "Boom. **3 violations**. The presentation layer is directly querying the database — bypassing use cases entirely. This is exactly the kind of architectural drift that makes systems unmaintainable."

---

## Segment 3: Architecture Overview (0:45 - 1:30)
**Visual**: Architecture diagram (can draw on screen or show prepared slide)
**Key Points**:
- **AST Extraction** → NetworkX DiGraph (deterministic, no LLM guesses)
- **Layer Classification** → Glob patterns + LLM fallback (Groq/OmniKey/Ollama)
- **Ruleset Contract** → JSON (portable, versioned, `.archon/ruleset.json`)
- **Conformance Checker** → Deterministic violation detection + XAI explanations
- **Self-Healing Agent** → LangGraph sandbox with guardrails
- **MCP Server** → Exposes tools to any client (Claude Code, Cursor, etc.)
- **LangSmith Observability** → Full tracing of every LLM call, tool use, conformance check

**Script**:
> "Archon isn't a wrapper — it's a **platform**. The dependency graph comes from static AST analysis, not LLM hallucinations. Rules live in portable JSON contracts. The agent uses LangGraph with sandboxed execution and conformance gates at every step. And now it exposes everything via MCP so you can drive it from Claude Code, Cursor, or your own tools."

---

## Segment 4: Live Demo — Agent Fixes Violations (1:30 - 3:00)
**Visual**: Face cam + terminal (split) + Conformance Studio browser tab
**Actions**:
1. **Terminal**: `archon mcp serve --workspace test_codebases/ecommerce_platform`
2. **Claude Code** (or show MCP connection): "Fix all architectural violations in this codebase"
3. **Watch live**:
   - Agent reads files (`list_files`, `read_file`)
   - Runs conformance check (`check_architecture`)
   - Plans edits (`edit_file` with SEARCH/REPLACE)
   - Re-runs conformance → **100% score, 0 violations**
4. **Show Conformance Studio**: Green health score, violation drawer empty
5. **Show LangSmith trace** (browser): Expand one trace → show LLM call → tool calls → conformance check

**Script**:
> "Now the magic. I'll start the MCP server and ask the agent to fix everything."
> 
> *[Run agent via MCP]*
> 
> "Watch — it reads the violating files, understands the architecture rules, makes surgical edits using SEARCH/REPLACE blocks, and **verifies its own work** with a conformance re-check. No human in the loop needed for this."
> 
> *[Wait for completion]*
> 
> "And there it is — **100% health score, zero violations**. The presentation layer now calls the Application use case, which uses the Domain entities, and Infrastructure implements the repository interface. Clean Architecture enforced automatically."

---

## Segment 5: Code Walkthrough — The Conformance Guard (3:00 - 3:45)
**Visual**: Face cam + VS Code (open `conformance/agent_harness.py`)
**Focus**: Lines 1055-1080 — the self-repair loop

**Script**:
> "The secret sauce is this **conformance guard** in the agent loop. After every edit that touches source files, it re-runs the AST conformance check. If new violations appear, it feeds the remediation advice back to the LLM and forces a retry. This is deterministic — the graph, the rules, the check — all code, no prompt engineering."

---

## Segment 6: Technical Decision — Why AST + MCP + LangGraph? (3:45 - 4:15)
**Visual**: Face cam (close up)
**Script**:
> "Three decisions define this architecture:
> 
> 1. **AST over LLM for graphs** — Dependency graphs must be 100% accurate. LLMs hallucinate imports; `ast.parse` doesn't.
> 
> 2. **MCP for tool exposure** — The agent's tools (read, write, search, check_architecture) are now standard MCP tools. Any client — Claude Code, Cursor, a custom UI — can drive Archon without custom integration.
> 
> 3. **LangGraph for orchestration** — The healing flow (Architect → Specialist → Verifier) needs state, retries, human-in-the-loop gates. LangGraph gives us that with streaming, checkpointing, and observability built in."

---

## Segment 7: Close (4:15 - 4:30)
**Visual**: Face cam + GitHub repo URL on screen
**Script**:
> "Archon is open source. The repo has the CLI, Web Studio, MCP server, and full LangSmith integration. Try it: `archon check your-repo` or connect via MCP. Thanks for watching — and if you're building agentic systems, remember: **ground truth comes from code, not prompts**."

---

## Recording Checklist
- [ ] Face cam visible throughout
- [ ] Screen recording at 1080p+
- [ ] Terminal font size readable (14pt+)
- [ ] Browser tabs pre-loaded (Conformance Studio, LangSmith)
- [ ] Demo repo clean (no uncommitted changes)
- [ ] MCP server tested beforehand
- [ ] Backup recording (phone) just in case
- [ ] Audio: test mic, reduce background noise

---

## Key Commands for Demo
```bash
# Start MCP server (terminal 1)
archon mcp serve --workspace test_codebases/ecommerce_platform --port 8421

# In another terminal - connect via Claude Code
claude mcp add archon http://127.0.0.1:8421/mcp/sse

# Or run audit directly
archon check test_codebases/ecommerce_platform -b clean -o audit.html

# Launch Web Studio
archon ui
```

---

## LangSmith Trace Talking Points
When showing the trace, highlight:
- **`agent.turn`** span: model, step count, permission mode
- **`agent.tool_call`** spans: tool name, args summary, duration, success
- **`llm.call`** spans: provider, model, prompt/completion tokens, latency
- **`conformance.check`** span: blueprint, score, violations, cycles
- **Error handling**: Show a failed tool call and retry