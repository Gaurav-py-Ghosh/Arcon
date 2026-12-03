"""Claude Code-style interactive terminal UI for Archon."""
from __future__ import annotations

import concurrent.futures
import http.cookiejar
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from dotenv import load_dotenv
from conformance.jenkins import (
    auto_trigger_jenkins_after_audit,
    should_auto_trigger_jenkins,
    trigger_jenkins_build,
)
try:
    from rich import box
    from rich.console import Console
    from rich.panel import Panel
    from rich.syntax import Syntax
    from rich.table import Table
    from rich.text import Text
except ImportError:  # Allow container workers without rich to import trigger helpers
    box = Console = Panel = Syntax = Table = Text = Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SELF_CHECK_EXCLUDES = ("test_codebases", "tests", "copilot_ide", "experiments", "kube-pred", "jenkins", "generation")

LOCAL_SERVICES: List[Tuple[str, str, int]] = [
    ("Orchestrator", "http://127.0.0.1:8000/health", 8000),
    ("ArcGen", "http://127.0.0.1:8004/health", 8004),
    ("Web UI", "http://127.0.0.1:3000", 3000),
    ("RAG", "http://127.0.0.1:8001/health", 8001),
    ("Ingestion", "http://127.0.0.1:8002/health", 8002),
    ("Evaluation", "http://127.0.0.1:8003/health", 8003),
    ("Jenkins CI", "http://127.0.0.1:8088/api/json", 8088),
]

SLASH_COMMANDS: Dict[str, str] = {
    "/menu": "Open interactive arrow-key action menu",
    "/init": "Initialize .archon/ruleset.json & scaffold Clean/Layered/MVC app",
    "/audit": "Run architecture conformance audit on active target",
    "/heal": "Run sandbox self-healing & review diff to accept/reject",
    "/diff": "Show unified diff from the latest self-heal run",
    "/target": "Switch target codebase directory",
    "/blueprint": "Switch architecture blueprint (clean, archon, mvc, layered)",
    "/models": "Configure cloud API keys, local endpoints & active model",
    "/discord": "Set up Discord bot, copy invite link, sync slash commands & test channel",
    "/model": "Switch active LLM model",
    "/mode": "Cycle permission mode (Ask Approval / Auto-Edit / Full Auto)",
    "/undo": "Undo the last agent edit checkpoint on disk",
    "/ui": "Open single-port native Web Studio & Editor on active workspace",
    "/jenkins": "Trigger Jenkins audit & Discord approval pipeline",
    "/status": "Show model gateway & optional Docker container health",
    "/ide": "Open Web Editor on active workspace",
    "/clear": "Clear screen and conversation history",
    "/help": "Show available slash commands",
    "/exit": "Exit Archon CLI",
    "/quit": "Exit Archon CLI",
}


@dataclass
class SelectItem:
    """Single selectable row in an interactive arrow-key menu."""

    key: str
    label: str
    description: str = ""


@dataclass
class ArchonTuiSession:
    """Mutable interactive CLI session state."""

    target_path: str
    blueprint: str
    api_url: str = "http://127.0.0.1:8000"
    arcgen_url: str = "http://127.0.0.1:8004"
    ui_url: str = "http://localhost:3000"
    jenkins_url: str = "http://127.0.0.1:8088"
    model: str = "gemma3:4b"
    permission_mode: str = "approval"
    chat_history: List[Dict[str, str]] = field(default_factory=list)
    last_audit: Optional[Dict[str, Any]] = None
    last_heal_artifacts: Optional[Dict[str, str]] = None
    last_heal_report: Optional[Any] = None

    @classmethod
    def create_default(cls, cwd: Optional[str] = None) -> "ArchonTuiSession":
        resolved = Path(cwd or os.getcwd()).resolve()
        if resolved in (Path.home().resolve(), Path("/")):
            resolved = REPO_ROOT.resolve()
        blueprint = "archon" if resolved == REPO_ROOT.resolve() else "clean"
        return cls(
            target_path=str(resolved),
            blueprint=blueprint,
            api_url=os.environ.get("ARCHON_API_URL", "http://127.0.0.1:8000").rstrip("/"),
            arcgen_url=os.environ.get("ARCHON_ARCGEN_URL", "http://127.0.0.1:8004").rstrip("/"),
            ui_url=os.environ.get("ARCHON_UI_URL", "http://localhost:3000").rstrip("/"),
            jenkins_url=os.environ.get("ARCHON_JENKINS_URL", "http://127.0.0.1:8088").rstrip("/"),
        )


def _load_repo_env() -> None:
    """Load repo and copilot_ide .env files so global `archon` finds API keys from any directory."""
    for candidate in (REPO_ROOT / ".env", REPO_ROOT / "copilot_ide" / ".env"):
        if candidate.is_file():
            load_dotenv(dotenv_path=candidate, override=False)


def _default_http_probe(url: str, timeout: float = 0.6) -> Tuple[bool, Optional[int], str]:
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= int(resp.status) < 400, int(resp.status), resp.read(2048).decode("utf-8", errors="ignore")
    except urllib.error.HTTPError as exc:
        # Web UI or auth-protected endpoints can return 307/403 while still being alive
        return int(exc.code) < 500, int(exc.code), ""
    except Exception:
        return False, None, ""


def probe_local_services(
    probe_fn: Optional[Callable[[str, float], Tuple[bool, Optional[int], str]]] = None,
) -> List[Dict[str, Any]]:
    """Probe local Docker containers in parallel with a short timeout."""
    fn = probe_fn or _default_http_probe

    def _check(item: Tuple[str, str, int]) -> Dict[str, Any]:
        name, url, port = item
        up, code, _ = fn(url, 0.6)
        return {"name": name, "url": url, "port": port, "up": up, "code": code}

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(LOCAL_SERVICES)) as pool:
        return list(pool.map(_check, LOCAL_SERVICES))


def fetch_available_models(
    api_url: str,
    probe_fn: Optional[Callable[[str, float], Tuple[bool, Optional[int], str]]] = None,
) -> List[str]:
    """Fetch model choices from Orchestrator `/api/models` or unified local/cloud discovery."""
    fn = probe_fn or _default_http_probe
    up, _, body = fn(f"{api_url.rstrip('/')}/api/models", 0.8)
    if up and body:
        try:
            models = json.loads(body).get("models") or []
            if isinstance(models, list) and models:
                return [str(m) for m in models]
        except Exception:
            pass
    if probe_fn is None:
        try:
            from conformance.llm_gateway import discover_models

            discovered = discover_models(probe_live=True, timeout=0.8).get("models") or []
            if discovered:
                return [str(m) for m in discovered]
        except Exception:
            pass
    return ["gemma3:4b"]


def parse_sse_token_line(line: str) -> Tuple[Optional[str], Optional[str], bool]:
    """Parse one SSE line from `/api/agent/chat` into (token, error, done)."""
    raw = (line or "").strip()
    if not raw.startswith("data:"):
        return None, None, False
    payload_txt = raw[5:].strip()
    if not payload_txt:
        return None, None, False
    try:
        data = json.loads(payload_txt)
    except json.JSONDecodeError:
        return None, None, False
    if not isinstance(data, dict):
        return None, None, False
    return (
        str(data["token"]) if data.get("token") is not None else None,
        str(data["error"]) if data.get("error") is not None else None,
        bool(data.get("done", False)),
    )


def _display_target(target_path: str) -> str:
    p = Path(target_path).resolve()
    if p == REPO_ROOT.resolve():
        return "Archon (repo root)"
    try:
        rel = p.relative_to(REPO_ROOT.resolve())
        return rel.as_posix()
    except ValueError:
        return str(p)


def interactive_select(
    title: str,
    items: List[SelectItem],
    subtitle: str = "",
    console: Optional[Console] = None,
) -> Optional[str]:
    """Render an arrow-key navigable selector (Esc/Ctrl+C cancels)."""
    if not items:
        return None

    if not sys.stdin.isatty():
        return items[0].key

    try:
        from prompt_toolkit.application import Application
        from prompt_toolkit.formatted_text import FormattedText
        from prompt_toolkit.key_binding import KeyBindings
        from prompt_toolkit.layout import HSplit, Layout, Window
        from prompt_toolkit.layout.controls import FormattedTextControl
        from prompt_toolkit.styles import Style
        from prompt_toolkit.widgets import Frame
    except ImportError:
        out = console or Console()
        out.print(f"\n[bold cyan]{title}[/bold cyan]")
        if subtitle:
            out.print(f"[dim]{subtitle}[/dim]")
        for idx, item in enumerate(items, 1):
            desc = f" — [dim]{item.description}[/dim]" if item.description else ""
            out.print(f"  [cyan]{idx}[/cyan]. {item.label}{desc}")
        raw = input("Choose number (blank to cancel): ").strip()
        if not raw:
            return None
        try:
            choice = int(raw)
            return items[choice - 1].key if 1 <= choice <= len(items) else None
        except ValueError:
            return None

    state = {"idx": 0}
    kb = KeyBindings()

    @kb.add("up")
    @kb.add("k")
    def _up(_event):
        state["idx"] = (state["idx"] - 1) % len(items)

    @kb.add("down")
    @kb.add("j")
    def _down(_event):
        state["idx"] = (state["idx"] + 1) % len(items)

    @kb.add("enter")
    def _enter(event):
        event.app.exit(result=items[state["idx"]].key)

    @kb.add("escape")
    @kb.add("q")
    @kb.add("c-c")
    def _cancel(event):
        event.app.exit(result=None)

    def _get_menu_text() -> FormattedText:
        frags: List[Tuple[str, str]] = []
        if subtitle:
            frags.append(("class:subtitle", f" {subtitle}\n\n"))
        for idx, item in enumerate(items):
            active = idx == state["idx"]
            pointer = " ❯ " if active else "   "
            lbl_style = "class:selected" if active else "class:item"
            frags.append((lbl_style, f"{pointer}{item.label}"))
            if item.description:
                frags.append(("class:desc", f"  {item.description}"))
            frags.append(("", "\n"))
        frags.append(("class:hint", "\n ↑/↓ navigate · Enter select · Esc cancel"))
        return FormattedText(frags)

    style = Style.from_dict({
        "frame.border": "#3b82f6",
        "frame.label": "bold #38bdf8",
        "subtitle": "#94a3b8",
        "selected": "bold #22d3ee",
        "item": "#e2e8f0",
        "desc": "#64748b",
        "hint": "italic #64748b",
    })

    body = Frame(
        Window(content=FormattedTextControl(_get_menu_text), always_hide_cursor=True),
        title=title,
    )
    app: Application[Optional[str]] = Application(
        layout=Layout(HSplit([body])),
        key_bindings=kb,
        style=style,
        full_screen=False,
    )
    return app.run()


def render_welcome(console: Console, session: ArchonTuiSession, services: List[Dict[str, Any]]) -> None:
    """Display standalone Archon CLI header with active workspace, blueprint, and model."""
    up_services = [svc for svc in services if svc["up"]]
    body = Text()
    body.append("Archon CLI", style="bold cyan")
    body.append("  v1.0.0\n", style="dim")
    body.append("Workspace: ", style="dim")
    body.append(_display_target(session.target_path), style="bold white")
    body.append("   Blueprint: ", style="dim")
    body.append(session.blueprint, style="bold magenta")
    body.append("   Model: ", style="dim")
    body.append(session.model + "\n", style="bold green")
    if up_services:
        dots = Text()
        for idx, svc in enumerate(up_services):
            if idx:
                dots.append("  ")
            dots.append("● ", style="bold green")
            dots.append(f"{svc['name']}:{svc['port']}", style="white")
        body.append("Live services: ", style="dim")
        body.append_text(dots)
        body.append("\n")
    body.append("\nChat directly below, run ", style="dim")
    body.append("/ui", style="bold cyan")
    body.append(" for the Web Editor, ", style="dim")
    body.append("/models", style="bold cyan")
    body.append(" to configure LLMs, or press ", style="dim")
    body.append("Enter", style="bold cyan")
    body.append(" for menu.", style="dim")

    console.print(Panel(body, border_style="cyan", box=box.ROUNDED, padding=(1, 2)))


def render_services_table(console: Console, services: List[Dict[str, Any]]) -> None:
    """Print detailed table of local Docker container health and endpoints."""
    table = Table(title="Local Archon Docker Stack", box=box.ROUNDED, border_style="cyan")
    table.add_column("Service", style="bold white")
    table.add_column("Status")
    table.add_column("Port", justify="right", style="cyan")
    table.add_column("Endpoint", style="dim")
    for svc in services:
        status = "[bold green]● UP[/bold green]" if svc["up"] else "[red]○ DOWN[/red]"
        table.add_row(svc["name"], status, str(svc["port"]), svc["url"])
    console.print(table)


def run_audit_action(session: ArchonTuiSession, console: Console) -> Dict[str, Any]:
    """Run deterministic conformance audit on session target & blueprint."""
    from conformance.studio.service import ConformanceService, resolve_blueprint
    from cli.heal_ci import resolve_heal_blueprint

    target = Path(session.target_path).resolve()
    if target in (Path.home().resolve(), Path("/")):
        console.print("[yellow]Refusing to scan entire home/root directory. Use /target to select a project folder.[/yellow]")
        return {"status": "error", "error": "Refused to scan home/root directory"}

    bp_id, custom_ruleset = resolve_heal_blueprint(session.blueprint)
    excludes = list(SELF_CHECK_EXCLUDES) if (target == REPO_ROOT.resolve() and bp_id == "archon_architecture") else []

    with console.status(f"[cyan]Scanning AST & checking rules ({bp_id})...[/cyan]"):
        service = ConformanceService(str(REPO_ROOT))
        if excludes:
            from conformance.checker import check_architecture
            from conformance.extraction import extract_project_dependencies
            from conformance.graph import build_dependency_graph
            from conformance.layer_matching import resolve_layer_mapping

            bp_info = resolve_blueprint(bp_id)
            raw_deps = extract_project_dependencies(str(target), exclude_dirs=excludes)
            G = build_dependency_graph(raw_deps)
            internal = [n for n, d in G.nodes(data=True) if d.get("node_type") == "internal" or d.get("type") == "internal"]
            with open(REPO_ROOT / "conformance" / "fixtures" / "archon_architecture.json", "r", encoding="utf-8") as f:
                ruleset = json.load(f)
            mapping = resolve_layer_mapping(internal, ruleset, ruleset_path="", provider="none", root_dir=str(target))
            rep = check_architecture(G=G, mapping=mapping, ruleset=ruleset)
            audit = {
                "status": "success",
                "blueprint": {"id": bp_id, "name": bp_info.get("name", bp_id)},
                "metrics": {
                    "healthScore": rep.score,
                    "totalDependencies": rep.total_edges_checked,
                    "violationsCount": len(rep.violations),
                },
                "violations": [v.model_dump() for v in rep.violations],
            }
        else:
            audit = service.run_audit(
                target_path=str(target),
                blueprint_id=bp_id,
                custom_ruleset=custom_ruleset,
                persist_session=False,
            )

    session.last_audit = audit
    if audit.get("status") != "success":
        console.print(f"[red]Audit error: {audit.get('error', 'unknown error')}[/red]")
        return audit

    metrics = audit.get("metrics") or {}
    score = float(metrics.get("healthScore", 0.0))
    viols = audit.get("violations") or []
    score_style = "bold green" if score >= 99.9 and not viols else ("bold yellow" if score >= 50 else "bold red")

    console.print(
        Panel(
            f"Health Score: [{score_style}]{score:.1f}%[/{score_style}]   "
            f"Dependencies: [bold]{metrics.get('totalDependencies', 0)}[/bold]   "
            f"Violations: [bold]{len(viols)}[/bold]",
            title=f"Audit Result — {_display_target(session.target_path)} ({bp_id})",
            border_style="green" if not viols else "yellow",
        )
    )

    if viols:
        tbl = Table(box=box.SIMPLE_HEAVY)
        tbl.add_column("#", style="cyan", justify="right")
        tbl.add_column("Source -> Target", style="bold white")
        tbl.add_column("Layer Violation", style="yellow")
        tbl.add_column("Line", justify="right", style="dim")
        for idx, v in enumerate(viols, 1):
            tbl.add_row(
                str(idx),
                f"{v.get('source_module')} -> {v.get('target_module')}",
                f"{v.get('source_layer')} -> {v.get('target_layer')}",
                str(v.get("line_number") or "-"),
            )
        console.print(tbl)

    if should_auto_trigger_jenkins():
        j_ok, j_msg = trigger_jenkins_build(session.jenkins_url, session.target_path, session.blueprint)
        if j_ok:
            console.print(f"[green]🔔 {j_msg}[/green]")
        else:
            console.print(f"[dim]Jenkins auto-trigger skipped ({j_msg})[/dim]")
    return audit


def run_heal_action(session: ArchonTuiSession, console: Console) -> None:
    """Interactive sandbox self-heal with live diff preview and accept/reject control."""
    from cli.heal_ci import apply_approved_heal, run_headless_heal

    audit = session.last_audit
    if not audit or audit.get("status") != "success":
        audit = run_audit_action(session, console)

    viols = audit.get("violations") or []
    if not viols:
        console.print("[green]No architectural violations to heal.[/green]")
        return

    heal_items = [SelectItem("all", "🩺 Heal All Violations", f"Attempt DIP repair for all {len(viols)} violations")]
    for idx, v in enumerate(viols[:12], 1):
        vid = f"{v.get('source_module')}->{v.get('target_module')}"
        heal_items.append(
            SelectItem(f"single:{vid}", f"🎯 #{idx} {vid}", f"{v.get('source_layer')} -> {v.get('target_layer')}")
        )
    heal_items.append(SelectItem("cancel", "↩ Cancel", "Return to prompt"))

    choice = interactive_select("Self-Heal Scope", heal_items, subtitle="Runs safely in an isolated sandbox copy", console=console)
    if not choice or choice == "cancel":
        return

    mode = "all"
    violation_id = None
    if choice.startswith("single:"):
        mode = "single"
        violation_id = choice.split(":", 1)[1]

    out_dir = str(Path(tempfile.gettempdir()) / "archon_tui_heal")
    console.print(f"[cyan]Running sandbox self-heal (mode={mode})...[/cyan]")
    report, artifacts = run_headless_heal(
        target_path=session.target_path,
        rules=session.blueprint,
        mode=mode,
        violation_id=violation_id,
        out_dir=out_dir,
        echo=lambda msg: console.print(f"  [dim]{msg}[/dim]"),
    )
    session.last_heal_report = report
    session.last_heal_artifacts = artifacts

    if not report.previews or report.status not in ("healed", "partial"):
        console.print(f"[yellow]Self-heal finished without verified patches: {report.summary}[/yellow]")
        return

    diff_text = Path(artifacts["diff"]).read_text(encoding="utf-8")
    console.print(Panel(Syntax(diff_text or "(empty diff)", "diff", theme="monokai", line_numbers=True), title="Verified Self-Heal Diff", border_style="green"))

    decision = interactive_select(
        "Accept Self-Heal Changes?",
        [
            SelectItem("apply", "✓ Accept & Apply Patches", "Validate guardrails, write files, and re-audit"),
            SelectItem("reject", "✗ Reject & Discard", "Leave workspace files untouched"),
        ],
        subtitle=report.summary,
        console=console,
    )
    if decision == "apply":
        res = apply_approved_heal(artifacts["report"], verify=True, echo=lambda m: console.print(f"[green]{m}[/green]"))
        console.print(
            f"[bold green]Applied cleanly![/bold green] Health: {res['health_after']:.1f}% | Remaining violations: {res['violations_after']}"
        )
        session.last_audit = None
    else:
        console.print("[yellow]Changes discarded. Workspace untouched.[/yellow]")


def _workspace_context_summary(workspace: Path, max_files: int = 40) -> str:
    skip = {".git", "node_modules", ".venv", "venv", "__pycache__", ".next", "dist", "build", "out"}
    files: List[str] = []
    for dirpath, dirnames, filenames in os.walk(workspace):
        dirnames[:] = sorted(d for d in dirnames if d not in skip and not d.startswith("."))
        for fn in sorted(filenames):
            if fn.startswith("."):
                continue
            rel = (Path(dirpath) / fn).relative_to(workspace).as_posix()
            files.append(rel)
            if len(files) >= max_files:
                return "\n".join(files)
    return "\n".join(files)


def _persist_session(session: ArchonTuiSession) -> None:
    try:
        from conformance.platform_config import load_workspace_session, save_workspace_session

        ws = Path(session.target_path).resolve()
        ws_sess = load_workspace_session(ws)
        ws_sess.blueprint = session.blueprint
        ws_sess.active_model = session.model
        if session.permission_mode in ("approval", "auto_edit", "full_auto"):
            ws_sess.permission_mode = session.permission_mode  # type: ignore[assignment]
        ws_sess.chat_history = list(session.chat_history[-100:])
        save_workspace_session(ws, ws_sess)
    except Exception:
        pass


_MODE_ORDER: Tuple[str, ...] = ("approval", "auto_edit", "full_auto")
_MODE_LABELS: Dict[str, str] = {
    "approval": "Ask Approval",
    "auto_edit": "Auto-Edit",
    "full_auto": "Full Auto",
}


def cycle_permission_mode(session: ArchonTuiSession, explicit: Optional[str] = None) -> str:
    """Cycle (or set) permission mode and persist to global PlatformConfig + workspace session."""
    if explicit and explicit in _MODE_ORDER:
        next_mode = explicit
    else:
        idx = _MODE_ORDER.index(session.permission_mode) if session.permission_mode in _MODE_ORDER else 0
        next_mode = _MODE_ORDER[(idx + 1) % len(_MODE_ORDER)]
    session.permission_mode = next_mode
    try:
        from conformance.platform_config import load_platform_config, save_platform_config

        cfg = load_platform_config()
        cfg.permission_mode = next_mode  # type: ignore[assignment]
        save_platform_config(cfg)
    except Exception:
        pass
    _persist_session(session)
    return next_mode


def stream_agent_chat(session: ArchonTuiSession, user_message: str, console: Console) -> None:
    """Execute one coding/architecture turn using the shared agent harness (zero Docker required)."""
    import asyncio
    from rich.markdown import Markdown
    from conformance.agent_harness import apply_patches_with_undo, run_agent_turn

    ws = Path(session.target_path).resolve()
    session.chat_history.append({"role": "user", "content": user_message})

    def _on_event(ev: Dict[str, Any]) -> None:
        status = ev.get("status")
        summary = ev.get("summary") or ""
        if status in ("done", "error") and summary:
            color = "dim" if status == "done" else "yellow"
            console.print(f"  [{color}]↳ {summary}[/{color}]")

    def _approve_cmd(cmd: str) -> bool:
        if session.permission_mode == "full_auto":
            return True
        if not sys.stdin.isatty():
            return False
        try:
            ans = input(f"\nAllow shell command '{cmd}'? [y/N]: ").strip().lower()
            return ans in ("y", "yes")
        except Exception:
            return False

    try:
        result = asyncio.run(
            run_agent_turn(
                workspace=ws,
                messages=list(session.chat_history[-12:]),
                model_spec=session.model,
                permission_mode=session.permission_mode,
                blueprint=session.blueprint,
                command_approver=_approve_cmd,
                on_event=_on_event,
            )
        )
    except Exception as exc:
        console.print(f"\n[yellow]Agent harness error ({exc}). Run /models to verify LLM config.[/yellow]")
        return

    if result.error:
        console.print(f"\n[red]{result.error}[/red]")
        return

    console.print(f"\n[bold cyan]Archon ({session.model}):[/bold cyan]")
    if result.reply:
        console.print(Markdown(result.reply))
        session.chat_history.append({"role": "assistant", "content": result.reply})
        _persist_session(session)

    if result.proposed_commands:
        pending_cmds = [c for c in result.proposed_commands if not c.executed]
        if pending_cmds:
            for c in pending_cmds:
                console.print(f"  [yellow]Command awaiting approval:[/yellow] [bold]{c.command}[/bold]")

    if result.patches:
        if result.applied:
            names = ", ".join(p.path for p in result.patches)
            console.print(f"[green]✓ Auto-applied {len(result.patches)} file(s): {names}[/green] [dim](run /undo to revert)[/dim]")
        else:
            combined_diff = "\n".join(p.unified_diff or f"+++ {p.path}\n{p.after[:600]}" for p in result.patches)
            console.print(
                Panel(
                    Syntax(combined_diff, "diff", theme="monokai", line_numbers=False),
                    title=f"Proposed Edits ({len(result.patches)} file(s))",
                    border_style="cyan",
                )
            )
            decision = interactive_select(
                "Apply Agent Changes?",
                [
                    SelectItem("apply", "✓ Accept & Apply", f"Write {len(result.patches)} file(s) with /undo support"),
                    SelectItem("reject", "✗ Reject", "Leave workspace files untouched"),
                ],
                console=console,
            )
            if decision == "apply":
                cp = apply_patches_with_undo(ws, result.patches, summary=user_message[:80])
                console.print(f"[bold green]✓ Applied {len(result.patches)} file(s).[/bold green] [dim](undo id: {cp.id if cp else '-'} · /undo to revert)[/dim]")
            else:
                console.print("[yellow]Proposed changes discarded.[/yellow]")
    console.print()


def _select_target(session: ArchonTuiSession, console: Console) -> None:
    demo_dir = str((REPO_ROOT / "test_codebases" / "ecommerce_platform").resolve())
    items = [
        SelectItem(os.getcwd(), "📁 Current Directory", os.getcwd()),
        SelectItem(demo_dir, "🧪 Demo: ecommerce_platform", "Seeded Clean Architecture violations for audit/heal testing"),
        SelectItem(str(REPO_ROOT.resolve()), "🏛️ Archon Repo (self-check)", str(REPO_ROOT.resolve())),
        SelectItem("__custom__", "✏️ Custom Path...", "Type a folder path"),
    ]
    chosen = interactive_select("Select Target Codebase", items, console=console)
    if not chosen:
        return
    if chosen == "__custom__":
        chosen = input("Enter target folder path: ").strip()
        if not chosen:
            return
    target = Path(chosen).expanduser().resolve()
    if not target.exists():
        console.print(f"[red]Path does not exist: {target}[/red]")
        return
    session.target_path = str(target)
    if target == REPO_ROOT.resolve():
        session.blueprint = "archon"
    elif target == Path(demo_dir).resolve():
        session.blueprint = "clean"
    session.last_audit = None
    console.print(f"[green]Target switched to:[/green] {_display_target(session.target_path)} (blueprint: {session.blueprint})")


def _select_blueprint(session: ArchonTuiSession, console: Console) -> None:
    chosen = interactive_select(
        "Select Architecture Blueprint",
        [
            SelectItem("clean", "clean", "Standard 4-layer Clean Architecture"),
            SelectItem("archon", "archon", "Archon 5-layer System Architecture"),
            SelectItem("mvc", "mvc", "Model-View-Controller (MVC)"),
            SelectItem("layered", "layered", "Traditional 3-Tier Layered"),
        ],
        console=console,
    )
    if chosen:
        session.blueprint = chosen
        session.last_audit = None
        console.print(f"[green]Blueprint switched to:[/green] {chosen}")


def _select_model(session: ArchonTuiSession, console: Console) -> None:
    ws = Path(session.target_path).resolve()
    try:
        from conformance.llm_gateway import discover_models

        models = discover_models(workspace=ws, probe_live=True, timeout=1.0)["models"]
    except Exception:
        models = fetch_available_models(session.api_url)
    chosen = interactive_select(
        "Select Chat Model",
        [SelectItem(m, m, "Active" if m == session.model else "") for m in models],
        console=console,
    )
    if chosen:
        session.model = chosen
        try:
            from conformance.platform_config import load_platform_config, save_platform_config

            cfg = load_platform_config()
            cfg.active_model = chosen
            save_platform_config(cfg)
        except Exception:
            pass
        _persist_session(session)
        console.print(f"[green]Model switched to:[/green] {chosen}")


def _launch_ide_runner(session: ArchonTuiSession, console: Console) -> None:
    from cli.ui_server import serve_ui

    _persist_session(session)
    console.print(f"[cyan]Starting single-port native Archon Web UI on {session.target_path} (Ctrl+C returns to CLI)...[/cyan]")
    serve_ui(workspace=Path(session.target_path).resolve(), open_browser=True, echo=lambda m: console.print(f"  [dim]{m}[/dim]"))


def _audit_with_project_picker(session: ArchonTuiSession, console: Console, arg: str = "") -> None:
    """Choose a project (if no arg given), run conformance audit, and offer follow-up actions."""
    demo_dir = str((REPO_ROOT / "test_codebases" / "ecommerce_platform").resolve())
    arg_clean = (arg or "").strip()

    if arg_clean:
        low = arg_clean.lower()
        if low in ("ecommerce", "ecommerce_platform", "demo"):
            session.target_path = demo_dir
            session.blueprint = "clean"
        elif low in ("archon", "self", "."):
            session.target_path = str(REPO_ROOT.resolve())
            session.blueprint = "archon"
        else:
            cand = Path(arg_clean).expanduser().resolve()
            if not cand.exists():
                console.print(f"[red]Path does not exist: {cand}[/red]")
                return
            session.target_path = str(cand)
            session.blueprint = "archon" if cand == REPO_ROOT.resolve() else "clean"
    else:
        chosen = interactive_select(
            "Choose Project to Audit",
            [
                SelectItem("current", f"▶ Active: {_display_target(session.target_path)}", f"Blueprint: {session.blueprint}"),
                SelectItem("ecommerce", "🧪 Demo: ecommerce_platform", "Seeded Clean Architecture violations (4 violations)"),
                SelectItem("archon", "🏛️ Archon Repo (self-check)", "Archon System Architecture blueprint"),
                SelectItem("custom", "✏️ Custom Folder Path...", "Type any local project folder path"),
                SelectItem("cancel", "↩ Cancel", "Return without auditing"),
            ],
            console=console,
        )
        if not chosen or chosen == "cancel":
            return
        if chosen == "ecommerce":
            session.target_path = demo_dir
            session.blueprint = "clean"
        elif chosen == "archon":
            session.target_path = str(REPO_ROOT.resolve())
            session.blueprint = "archon"
        elif chosen == "custom":
            raw_path = input("Enter project folder path: ").strip()
            if not raw_path:
                return
            cand = Path(raw_path).expanduser().resolve()
            if not cand.exists():
                console.print(f"[red]Path does not exist: {cand}[/red]")
                return
            session.target_path = str(cand)
            session.blueprint = "archon" if cand == REPO_ROOT.resolve() else "clean"

    audit = run_audit_action(session, console)
    if audit.get("violations"):
        next_step = interactive_select(
            "Next Step",
            [
                SelectItem("heal", "🩺 Self-Heal Violations", "Enter sandbox repair & diff review"),
                SelectItem("jenkins", "🔧 Trigger Jenkins + Discord CI", "Send approval gate to Discord #general"),
                SelectItem("back", "💬 Return to Prompt", ""),
            ],
            console=console,
        )
        if next_step == "heal":
            run_heal_action(session, console)
        elif next_step == "jenkins":
            ok, msg = trigger_jenkins_build(session.jenkins_url, session.target_path, session.blueprint)
            console.print(f"[{'green' if ok else 'red'}]{msg}[/{'green' if ok else 'red'}]")


def _open_action_menu(session: ArchonTuiSession, console: Console) -> str:
    """Show the top-level interactive arrow-key menu. Returns 'continue' or 'exit'."""
    choice = interactive_select(
        "Archon Interactive Controls",
        [
            SelectItem("chat", "💬 Chat / Slash Prompt", f"Talk to Archon ({session.model}) or type /commands"),
            SelectItem("init", "✨ Initialize / Scaffold Workspace", "Create .archon/ruleset.json + starter layers"),
            SelectItem("audit", "🔍 Run Conformance Audit", "Choose project & run architecture check"),
            SelectItem("heal", "🩺 Self-Heal Violations", "Sandbox repair + interactive diff approval"),
            SelectItem("target", "📁 Switch Target Codebase", _display_target(session.target_path)),
            SelectItem("blueprint", "📋 Switch Blueprint", session.blueprint),
            SelectItem("discord", "🤖 Discord Bot & Channel", "Invite bot, pick channel, sync slash commands"),
            SelectItem("jenkins", "🔧 Trigger Jenkins + Discord CI", session.jenkins_url),
            SelectItem("ide", "🌐 Open Web IDE & Runner", f"{session.ui_url}/ide"),
            SelectItem("status", "📊 Local Docker Status", "Check containers on :3000, :8000-:8004, :8088"),
            SelectItem("exit", "🚪 Exit", ""),
        ],
        subtitle="Use ↑/↓ + Enter to pick an action, or Esc for the ❯ prompt",
        console=console,
    )
    if choice in (None, "chat"):
        return "continue"
    if choice == "exit":
        return "exit"
    if choice == "init":
        return _handle_slash_command("/init", session, console)
    if choice == "audit":
        _audit_with_project_picker(session, console)
    elif choice == "heal":
        run_heal_action(session, console)
    elif choice == "target":
        _select_target(session, console)
    elif choice == "blueprint":
        _select_blueprint(session, console)
    elif choice == "discord":
        return _handle_slash_command("/discord", session, console)
    elif choice == "jenkins":
        ok, msg = trigger_jenkins_build(session.jenkins_url, session.target_path, session.blueprint)
        console.print(f"[{'green' if ok else 'red'}]{msg}[/{'green' if ok else 'red'}]")
    elif choice == "ide":
        _launch_ide_runner(session, console)
    elif choice == "status":
        render_services_table(console, probe_local_services())
    return "continue"


def _handle_slash_command(cmd: str, session: ArchonTuiSession, console: Console) -> str:
    parts = cmd.strip().split(maxsplit=1)
    verb = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""
    if verb in ("/exit", "/quit"):
        return "exit"
    if verb == "/menu":
        return _open_action_menu(session, console)
    if verb == "/init":
        from conformance.scaffolder import infer_stack_from_prompt, init_workspace

        if arg:
            chosen_stack = infer_stack_from_prompt(arg, default="python")
            chosen_bp = session.blueprint if session.blueprint in ("clean", "layered", "mvc") else "clean"
            prompt_arg = arg
        else:
            picked_bp = interactive_select(
                "Select Architecture Blueprint",
                [
                    SelectItem("clean", "Clean Architecture", "Domain / Application / Infrastructure / Presentation"),
                    SelectItem("layered", "Layered (3-Tier)", "Presentation / Business / DataAccess"),
                    SelectItem("mvc", "MVC", "Model / View / Controller"),
                ],
                console=console,
            )
            if not picked_bp:
                return "continue"
            picked_stack = interactive_select(
                "Select Target Stack",
                [
                    SelectItem("python", "Python", "Clean Python packages with AST conformance contract"),
                    SelectItem("ts", "TypeScript / React", "TypeScript tsconfig @/* aliases + TSX view"),
                    SelectItem("fullstack", "Fullstack (Python + TypeScript)", "backend/ Python + frontend/ TypeScript"),
                    SelectItem("none", "Contract Only (.archon/ruleset.json)", "Write .archon/ruleset.json without starter files"),
                ],
                console=console,
            )
            if not picked_stack:
                return "continue"
            chosen_bp = picked_bp
            chosen_stack = picked_stack
            prompt_arg = None

        res = init_workspace(
            target_dir=session.target_path,
            blueprint=chosen_bp,
            stack=chosen_stack,
            prompt=prompt_arg,
            model_spec=session.model,
        )
        session.blueprint = "workspace"
        _persist_session(session)
        console.print(
            f"[green]✨ Initialized {res.project_name}[/green] "
            f"(stack={res.stack}, created={len(res.created_files)} file(s), "
            f"guard={res.conformance.get('score', 100.0):.1f}%)"
        )
        return "continue"
    if verb == "/audit":
        _audit_with_project_picker(session, console, arg=arg)
    elif verb == "/heal":
        run_heal_action(session, console)
    elif verb == "/diff":
        diff_path = (session.last_heal_artifacts or {}).get("diff")
        if diff_path and Path(diff_path).is_file():
            console.print(Panel(Syntax(Path(diff_path).read_text(encoding="utf-8"), "diff", theme="monokai", line_numbers=True), title="Last Self-Heal Diff", border_style="cyan"))
        else:
            console.print("[yellow]No self-heal diff yet. Run /heal first.[/yellow]")
    elif verb == "/target":
        _select_target(session, console)
    elif verb == "/blueprint":
        _select_blueprint(session, console)
    elif verb == "/models":
        from cli.models_cmd import interactive_models_menu

        interactive_models_menu(session, console, interactive_select, SelectItem)
    elif verb == "/discord":
        from cli.discord_cmd import interactive_discord_menu

        interactive_discord_menu(session, console, interactive_select, SelectItem)
    elif verb == "/model":
        _select_model(session, console)
    elif verb == "/mode":
        nxt = cycle_permission_mode(session, arg.lower() if arg.lower() in _MODE_ORDER else None)
        console.print(f"[cyan]Permission mode:[/cyan] [bold]{_MODE_LABELS.get(nxt, nxt)}[/bold] ({nxt})")
    elif verb == "/undo":
        from conformance.agent_harness import undo_last_turn

        cp = undo_last_turn(Path(session.target_path).resolve(), checkpoint_id=arg or None)
        if cp is None:
            console.print("[yellow]Nothing to undo in this workspace.[/yellow]")
        else:
            files = ", ".join(e.path for e in cp.entries)
            console.print(f"[green]↩ Reverted checkpoint {cp.id}:[/green] {files}")
    elif verb in ("/ui", "/ide"):
        _launch_ide_runner(session, console)
    elif verb == "/jenkins":
        ok, msg = trigger_jenkins_build(session.jenkins_url, session.target_path, session.blueprint)
        console.print(f"[{'green' if ok else 'red'}]{msg}[/{'green' if ok else 'red'}]")
    elif verb == "/status":
        render_services_table(console, probe_local_services())
    elif verb == "/clear":
        session.chat_history.clear()
        _persist_session(session)
        console.clear()
        render_welcome(console, session, probe_local_services())
    elif verb == "/help":
        tbl = Table(title="Archon Slash Commands", box=box.SIMPLE)
        tbl.add_column("Command", style="bold cyan")
        tbl.add_column("Action", style="white")
        for k, desc in SLASH_COMMANDS.items():
            tbl.add_row(k, desc)
        console.print(tbl)
    else:
        console.print(f"[yellow]Unknown command '{verb}'. Type /help or /menu.[/yellow]")
    return "continue"


def launch_interactive_cli() -> None:
    """Start the standalone interactive Archon CLI straight onto the workspace prompt."""
    _load_repo_env()
    console = Console()
    session = ArchonTuiSession.create_default()
    ws = Path(session.target_path).resolve()

    try:
        from conformance.llm_gateway import discover_models
        from conformance.platform_config import load_platform_config, load_workspace_session

        cfg = load_platform_config(workspace=ws)
        ws_sess = load_workspace_session(ws)
        if ws_sess.blueprint:
            session.blueprint = ws_sess.blueprint
        session.permission_mode = ws_sess.permission_mode or cfg.permission_mode or "approval"
        if ws_sess.chat_history:
            session.chat_history = list(ws_sess.chat_history[-40:])
        snap = discover_models(workspace=ws, probe_live=True, timeout=0.8)
        session.model = ws_sess.active_model or snap["active_model"]
    except Exception:
        models = fetch_available_models(session.api_url)
        session.model = models[0]

    services = probe_local_services()
    render_welcome(console, session, services)

    from prompt_toolkit import PromptSession
    from prompt_toolkit.completion import Completer, Completion
    from prompt_toolkit.formatted_text import HTML
    from prompt_toolkit.history import InMemoryHistory
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.styles import Style

    class _SlashCompleter(Completer):
        def get_completions(self, document, _complete_event):
            text = document.text_before_cursor.lstrip()
            if not text.startswith("/"):
                return
            for cmd, desc in SLASH_COMMANDS.items():
                if cmd.startswith(text.lower()):
                    yield Completion(cmd, start_position=-len(text), display=cmd, display_meta=desc)

    kb = KeyBindings()

    @kb.add("s-tab")
    def _cycle_mode(event):
        cycle_permission_mode(session)
        event.app.invalidate()

    prompt_style = Style.from_dict({"bottom-toolbar": "bg:#111827 #94a3b8"})
    prompt_session: PromptSession[str] = PromptSession(
        history=InMemoryHistory(),
        completer=_SlashCompleter(),
        complete_while_typing=True,
        key_bindings=kb,
        style=prompt_style,
    )

    while True:
        try:
            def _toolbar() -> HTML:
                mode_lbl = _MODE_LABELS.get(session.permission_mode, session.permission_mode)
                return HTML(
                    f" <b>{_display_target(session.target_path)}</b> · "
                    f"mode: <b>{mode_lbl}</b> (Shift+Tab) · "
                    f"blueprint: <b>{session.blueprint}</b> · "
                    f"model: <b>{session.model}</b> · "
                    f"/ui · /help"
                )

            raw = prompt_session.prompt(HTML("<ansicyan><b>❯ </b></ansicyan>"), bottom_toolbar=_toolbar)
        except KeyboardInterrupt:
            console.print("[dim](Ctrl+C — type /exit or Ctrl+D to quit)[/dim]")
            continue
        except EOFError:
            break

        text = raw.strip()
        if not text:
            if _open_action_menu(session, console) == "exit":
                break
            continue

        if text.startswith("/"):
            if _handle_slash_command(text, session, console) == "exit":
                break
            continue

        stream_agent_chat(session, text, console)
