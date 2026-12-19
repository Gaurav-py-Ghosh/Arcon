# Archon — Nebula9 Demo Video Script & Flow (Target: ~4:00)

## Pre-Recording Setup
1. **Face Cam Overlay**: Bottom-right corner, visible throughout the entire video (mandatory).
2. **Browser Tab 1 (Live Deployed URL)**: [Conformance Studio](https://archon-ui.gentlemushroom-d7227a19.uaenorth.azurecontainerapps.io/conformance) (and [IDE](https://archon-ui.gentlemushroom-d7227a19.uaenorth.azurecontainerapps.io/ide) ready via top nav).
3. **Browser Tab 2 (LangSmith)**: `archon-nebula9` LangSmith project open to Traces view.
4. **VS Code / Editor**: `conformance/agent_harness.py` (`run_agent_turn`) and `conformance/mcp_server.py`.
5. **Terminal (14pt+ font)**: Clean working directory ready for `archon self-check` and `archon mcp tools`.

---

## Segment 1: Hook & Problem Statement (0:00 – 0:30)
**Visual**: Face cam + Live Deployed Web Studio (`/conformance` with `test_codebases/ecommerce_platform` vs Clean Architecture).
**Action**: Click **Run Audit** so the dependency graph renders and flags the **4 violations**.
**Script**:
> "Hi Nebula9 team, I'm Gaurav. I built **Archon** — an agentic architecture governance and self-healing platform.
>
> Most AI coding tools generate code fast, but they silently introduce architectural drift — like a presentation controller directly querying a database and bypassing the application layer. Archon solves that end-to-end: it extracts the real dependency graph via static AST analysis, audits it against a portable JSON contract, and uses a guarded multi-step agent to refactor and verify fixes before anything hits disk.
>
> Right here on my live Azure deployment, auditing our demo e-commerce repo against Clean Architecture immediately flags **4 layer-boundary violations** and pinpoints the exact offending imports."

---

## Segment 2: Live Agent Demo — Tools, Streaming, HITL & Guardrails (0:30 – 1:45)
**Visual**: Switch to `/ide` on your live deployment (same repo open).
**Actions**:
1. Point out permission mode is set to **`Ask`** (Human-in-the-Loop).
2. Send: `Audit this workspace against Clean Architecture and fix the layer violation in the presentation layer using dependency inversion.`
3. While streaming, point out `Agent steps (N)`, the red **Stop** button, and live conformance self-repair.
4. When complete, show the multi-file diff preview, click **`✓ Accept All`** (and mention **`Reject`** / **`↩ Undo Turn`**), and watch the bottom status bar re-audit automatically.

**Script**:
> "Now let's fix this with Archon's coding agent in the IDE. Notice the permission mode is set to **Ask** — human-in-the-loop by default.
>
> As I send the task, the agent plans its steps and decides which tools to call — listing files, reading source code, running `check_architecture`, and staging `SEARCH/REPLACE` diffs in an in-memory overlay. You can watch every tool step live in the panel, and stop or retry generation at any point.
>
> Before proposing the patch, Archon runs a deterministic AST conformance check on the staged overlay. And because this is a consequential file write, it pauses for explicit approval — I can review the diff, click **Accept All**, or **Reject / Undo** the whole turn. Once accepted, the background conformance guard re-audits automatically."

---

## Segment 3: MCP Server + LangSmith Observability (1:45 – 2:35)
**Visual**: Terminal + LangSmith Traces tab.
**Actions**:
1. Run `archon self-check` → `100.0% [PASS], 0 violations`.
2. Run `archon mcp tools` (or start `archon mcp serve --workspace test_codebases/ecommerce_platform --port 8421`) showing the 8 MCP tools including `check_architecture` and conformance-gated `apply_changes`.
3. Open the latest `agent.turn` trace in LangSmith (or click **`LangSmith ↗`** in the chat footer) and expand nested `llm.call.*`, `agent.tool.*`, and `conformance.check` spans.

**Script**:
> "Two backend pieces make this production-ready.
>
> First, **MCP**: Archon exposes its entire toolset — including `check_architecture` and guarded `apply_changes` — over both SSE and stdio via `archon mcp serve`, so external clients like Claude Code or Cursor can reuse our exact conformance engine without custom glue. And running `archon self-check` shows Archon enforces a 100% clean architecture on its own repo too.
>
> Second, **Observability**: every turn streams token usage and latency to the UI footer and sends a nested RunTree to **LangSmith**. Expanding this trace shows the parent `agent.turn`, every child LLM call with token counts, every tool call, and the deterministic `conformance.check` result."

---

## Segment 4: Code Walkthrough — One Interesting Piece (2:35 – 3:25)
**Visual**: VS Code open to `conformance/agent_harness.py` (`run_agent_turn`).
**Focus**:
1. `inspect_prompt()` prompt-injection guardrail + `max_steps=8` + `HarnessOverlay`.
2. Live AST conformance self-repair gate (`check_architecture_on_overlay` vs baseline).
3. Brief mention of anti-gaming AST guardrails in `conformance/healing/guardrails.py`.

**Script**:
> "For the code walkthrough, here's the core loop in `conformance/agent_harness.py`.
>
> First, before hitting any LLM, user input passes through a prompt-injection guardrail, and all file writes go into a copy-on-write `HarnessOverlay` inside a bounded `max_steps` loop — nothing touches disk prematurely.
>
> The part I'm most proud of is this **conformance guard**: whenever the agent stages edits to source files, we run `check_architecture_on_overlay` — pure static AST analysis plus Tarjan cycle detection — and compare against the baseline. If the agent accidentally introduced a new layer violation or cycle, we don't trust the LLM's opinion — we inject the exact deterministic violation back into the loop and force a self-repair pass. And in our LangGraph healing workflow, we also run anti-gaming AST guardrails so the model can't cheat by deleting tests or stripping code."

---

## Segment 5: Key Technical Decision & Trade-off (3:25 – 4:00)
**Visual**: Face cam + optional glance at `README.md` Section 8 trade-offs table.
**Script**:
> "If I highlight one technical decision, it's **separating deterministic ground truth from LLM reasoning**: dependency graphs and conformance checks are 100% static AST + NetworkX + Pydantic ruleset contracts, never LLM-inferred.
>
> The alternative was letting an LLM inspect files and judge architectural compliance directly. That's faster to prototype, but LLMs hallucinate imports, miss transitive cycles, and give inconsistent scores between runs. Using static AST analysis trades away dynamic `importlib` runtime tracing, which we document as a limitation — but in exchange, every violation is reproducible, verifiable in milliseconds, and safe to use as a hard gate inside an autonomous agent loop.
>
> All code, tests, `.env.example`, and setup docs are in the public GitHub repo, and the live app is linked in the README. Thanks for watching — I'd love to walk through any part of this in the technical discussion!"

---

## Key Commands for Demo
```bash
archon self-check
archon check test_codebases/ecommerce_platform -b clean -o audit.html
archon mcp tools
archon mcp serve --workspace test_codebases/ecommerce_platform --port 8421
```
