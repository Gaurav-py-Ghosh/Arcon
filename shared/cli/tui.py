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
try:
    from rich import box
    from rich.console import Console
    from rich.panel import Panel
    from rich.syntax import Syntax
    from rich.table import Table
    from rich.text import Text
except ImportError:  # Allow container workers without rich to import trigger helpers
    box = Console = Panel = Syntax = Table = Text = Any

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SELF_CHECK_EXCLUDES = ("test_codebases", "tests", "copilot_ide", "experiments", "kube-pred", "jenkins")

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
    "/audit": "Run architecture conformance audit on active target",
    "/heal": "Run sandbox self-healing & review diff to accept/reject",
    "/diff": "Show unified diff from the latest self-heal run",
    "/target": "Switch target codebase directory",
    "/blueprint": "Switch architecture blueprint (clean, archon, mvc, layered)",
    "/model": "Switch chat LLM model from local Orchestrator",
    "/jenkins": "Trigger Jenkins audit & Discord approval pipeline",
    "/status": "Show local Docker container health & ports",
    "/ide": "Start local runner (:7337) & open Web IDE (:3000/ide)",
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
    """Fetch model choices from local Orchestrator `/api/models`."""
    fn = probe_fn or _default_http_probe
    up, _, body = fn(f"{api_url.rstrip('/')}/api/models", 0.8)
    if up and body:
        try:
            models = json.loads(body).get("models") or []
            if isinstance(models, list) and models:
                return [str(m) for m in models]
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
    """Display Claude Code-style Archon header with live local Docker service dots."""
    dots = Text()
    for idx, svc in enumerate(services):
        if idx:
            dots.append("  ")
        dots.append("● " if svc["up"] else "○ ", style="bold green" if svc["up"] else "dim red")
        dots.append(f"{svc['name']}:{svc['port']}", style="white" if svc["up"] else "dim")

    body = Text()
    body.append("Archon Interactive CLI", style="bold cyan")
    body.append("  v1.0.0\n", style="dim")
    body.append("Target: ", style="dim")
    body.append(_display_target(session.target_path), style="bold white")
    body.append("   Blueprint: ", style="dim")
    body.append(session.blueprint, style="bold magenta")
    body.append("   Model: ", style="dim")
    body.append(session.model + "\n", style="bold green")
    body.append("Docker: ", style="dim")
    body.append_text(dots)
    body.append("\n\nType a message to chat with Archon, type ", style="dim")
    body.append("/", style="bold cyan")
    body.append(" for slash commands, or press ", style="dim")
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
    from shared.cli.heal_ci import resolve_heal_blueprint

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
            from shared.cli.main import resolve_layer_mapping

            bp_info = resolve_blueprint(bp_id)
            raw_deps = extract_project_dependencies(str(target), exclude_dirs=excludes)
            G = build_dependency_graph(raw_deps)
            internal = [n for n, d in G.nodes(data=True) if d.get("node_type") == "internal" or d.get("type") == "internal"]
            with open(REPO_ROOT / "shared" / "fixtures" / "archon_architecture.json", "r", encoding="utf-8") as f:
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
    from shared.cli.heal_ci import apply_approved_heal, run_headless_heal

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


def should_auto_trigger_jenkins() -> bool:
    """Return True when audit commands should auto-trigger Jenkins + Discord approval gates."""
    if os.getenv("ARCHON_SKIP_JENKINS_TRIGGER") == "1" or os.getenv("ARCHON_AUTO_JENKINS") == "0":
        return False
    if any(os.getenv(v) for v in ("BUILD_NUMBER", "JENKINS_HOME", "JENKINS_URL", "PYTEST_CURRENT_TEST")):
        return False
    if "unittest" in sys.modules:
        return False
    return True


def trigger_jenkins_build(
    jenkins_url: str,
    target_path: str,
    ruleset: str,
    http_post: Optional[Callable[[str, bytes, Dict[str, str]], Tuple[int, str]]] = None,
) -> Tuple[bool, str]:
    """Trigger local `archon-audit-heal` Jenkins job with active target & blueprint."""
    p = Path(target_path).resolve()
    jenkins_target = str(p)
    for base in (REPO_ROOT.resolve(), Path("/archon_workspace"), Path("/archon_repo")):
        try:
            rel = p.relative_to(base.resolve()).as_posix()
            jenkins_target = rel or "."
            break
        except ValueError:
            continue

    bp = ruleset.lower().strip()
    if bp not in ("archon", "clean", "mvc", "layered"):
        bp = "clean"

    base_url = jenkins_url.rstrip("/")
    url = f"{base_url}/job/archon-audit-heal/buildWithParameters"
    body = urllib.parse.urlencode({
        "TARGET_PATH": jenkins_target,
        "RULESET": bp,
        "APPROVAL_CHANNEL": "auto",
    }).encode("utf-8")
    headers = {"Content-Type": "application/x-www-form-urlencoded"}

    if http_post is not None:
        code, msg = http_post(url, body, headers)
        return 200 <= code < 400, msg

    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    try:
        crumb_req = urllib.request.Request(f"{base_url}/crumbIssuer/api/json", method="GET")
        with opener.open(crumb_req, timeout=2.5) as crumb_resp:
            if 200 <= int(crumb_resp.status) < 300:
                crumb_data = json.loads(crumb_resp.read().decode("utf-8") or "{}")
                field_name = crumb_data.get("crumbRequestField")
                field_val = crumb_data.get("crumb")
                if field_name and field_val:
                    headers[str(field_name)] = str(field_val)
    except Exception:
        pass

    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with opener.open(req, timeout=4.0) as resp:
            return 200 <= int(resp.status) < 400, f"Queued Jenkins build (HTTP {resp.status}) for {jenkins_target} ({bp}). Check Discord #general / {base_url}/job/archon-audit-heal/"
    except urllib.error.HTTPError as exc:
        if exc.code == 400:
            try:
                plain_req = urllib.request.Request(
                    f"{base_url}/job/archon-audit-heal/build",
                    data=b"",
                    headers={k: v for k, v in headers.items() if k != "Content-Type"},
                    method="POST",
                )
                with opener.open(plain_req, timeout=4.0) as resp2:
                    return 200 <= int(resp2.status) < 400, f"Queued Jenkins build (HTTP {resp2.status}) for {jenkins_target} ({bp})."
            except Exception as exc2:
                return False, f"Jenkins trigger fallback failed: {exc2}"
        return False, f"Jenkins returned HTTP {exc.code}"
    except Exception as exc:
        return False, f"Could not reach Jenkins at {jenkins_url}: {exc}"


def auto_trigger_jenkins_after_audit(target_path: str, ruleset: str) -> Tuple[bool, str]:
    """Trigger local Jenkins pipeline after an audit if not running inside CI or tests."""
    if not should_auto_trigger_jenkins():
        return False, "Auto-trigger suppressed in current environment"
    default_url = "http://host.docker.internal:8088" if Path("/.dockerenv").exists() else "http://127.0.0.1:8088"
    jenkins_url = (os.getenv("ARCHON_JENKINS_URL") or default_url).strip().rstrip("/")
    return trigger_jenkins_build(jenkins_url, target_path, ruleset)


def stream_agent_chat(session: ArchonTuiSession, user_message: str, console: Console) -> None:
    """Stream a reply from local Orchestrator `/api/agent/chat`."""
    import httpx

    session.chat_history.append({"role": "user", "content": user_message})
    payload = {
        "messages": session.chat_history[-12:],
        "model": session.model,
        "temperature": 0.2,
    }
    chunks: List[str] = []
    console.print(f"[bold cyan]Archon ({session.model}):[/bold cyan] ", end="")
    try:
        with httpx.Client(timeout=None) as client:
            with client.stream("POST", f"{session.api_url}/api/agent/chat", json=payload) as resp:
                if resp.status_code >= 400:
                    console.print(f"\n[red]Orchestrator returned HTTP {resp.status_code}[/red]")
                    return
                for line in resp.iter_lines():
                    token, err, done = parse_sse_token_line(line)
                    if err:
                        console.print(f"\n[red]{err}[/red]")
                        return
                    if token:
                        chunks.append(token)
                        sys.stdout.write(token)
                        sys.stdout.flush()
                    if done:
                        break
        sys.stdout.write("\n\n")
        sys.stdout.flush()
        reply = "".join(chunks).strip()
        if reply:
            session.chat_history.append({"role": "assistant", "content": reply})
    except Exception as exc:
        console.print(f"\n[yellow]Chat unavailable ({exc}). Is Orchestrator running on {session.api_url}?[/yellow]")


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
    models = fetch_available_models(session.api_url)
    chosen = interactive_select(
        "Select Chat Model (via Orchestrator)",
        [SelectItem(m, m, "Active" if m == session.model else "") for m in models],
        console=console,
    )
    if chosen:
        session.model = chosen
        console.print(f"[green]Model switched to:[/green] {chosen}")


def _launch_ide_runner(session: ArchonTuiSession, console: Console) -> None:
    from shared.runner import RunnerConfig, origins_for, serve
    from shared.runner.pty_session import default_shell

    console.print(f"[cyan]Starting local runner & opening {session.ui_url}/ide (Ctrl+C returns to Archon CLI)...[/cyan]")
    config = RunnerConfig(
        cwd=session.target_path,
        api_url=session.api_url,
        allowed_origins=origins_for(session.ui_url, []),
        shell=default_shell(),
    )
    try:
        serve(config, port=7337, open_url=f"{session.ui_url.rstrip('/')}/ide", echo=lambda m: console.print(f"  [dim]{m}[/dim]"))
    except OSError:
        console.print("[yellow]Port 7337 is already in use (runner already running).[/yellow]")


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
            SelectItem("audit", "🔍 Run Conformance Audit", "Choose project & run architecture check"),
            SelectItem("heal", "🩺 Self-Heal Violations", "Sandbox repair + interactive diff approval"),
            SelectItem("target", "📁 Switch Target Codebase", _display_target(session.target_path)),
            SelectItem("blueprint", "📋 Switch Blueprint", session.blueprint),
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
    if choice == "audit":
        _audit_with_project_picker(session, console)
    elif choice == "heal":
        run_heal_action(session, console)
    elif choice == "target":
        _select_target(session, console)
    elif choice == "blueprint":
        _select_blueprint(session, console)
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
    elif verb == "/model":
        _select_model(session, console)
    elif verb == "/jenkins":
        ok, msg = trigger_jenkins_build(session.jenkins_url, session.target_path, session.blueprint)
        console.print(f"[{'green' if ok else 'red'}]{msg}[/{'green' if ok else 'red'}]")
    elif verb == "/status":
        render_services_table(console, probe_local_services())
    elif verb == "/ide":
        _launch_ide_runner(session, console)
    elif verb == "/clear":
        session.chat_history.clear()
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
    """Start the Claude Code-style Archon interactive terminal UI."""
    _load_repo_env()
    console = Console()
    session = ArchonTuiSession.create_default()
    services = probe_local_services()
    models = fetch_available_models(session.api_url)
    session.model = models[0]

    render_welcome(console, session, services)
    if _open_action_menu(session, console) == "exit":
        return

    from prompt_toolkit import PromptSession
    from prompt_toolkit.completion import Completer, Completion
    from prompt_toolkit.formatted_text import HTML
    from prompt_toolkit.history import InMemoryHistory
    from prompt_toolkit.styles import Style

    class _SlashCompleter(Completer):
        def get_completions(self, document, _complete_event):
            text = document.text_before_cursor.lstrip()
            if not text.startswith("/"):
                return
            for cmd, desc in SLASH_COMMANDS.items():
                if cmd.startswith(text.lower()):
                    yield Completion(cmd, start_position=-len(text), display=cmd, display_meta=desc)

    prompt_style = Style.from_dict({"bottom-toolbar": "bg:#111827 #94a3b8"})
    prompt_session: PromptSession[str] = PromptSession(
        history=InMemoryHistory(),
        completer=_SlashCompleter(),
        complete_while_typing=True,
        style=prompt_style,
    )

    while True:
        try:
            toolbar = HTML(
                f" <b>{_display_target(session.target_path)}</b> · "
                f"blueprint: <b>{session.blueprint}</b> · "
                f"model: <b>{session.model}</b> · "
                f"Enter: menu · /help · /exit"
            )
            raw = prompt_session.prompt(HTML("<ansicyan><b>❯ </b></ansicyan>"), bottom_toolbar=toolbar)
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
