import os
import sys
import json
import fnmatch
from typing import Dict, List, Any, Optional
import click
from dotenv import load_dotenv

# Ensure UTF-8 output on Windows consoles
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

load_dotenv()

from conformance.extraction import extract_project_dependencies, scan_project_ast
from conformance.graph import build_dependency_graph
from conformance.checker import check_architecture, ConformanceReport
from conformance.layer_matching import resolve_layer_mapping as _shared_resolve_layer_mapping
from conformance.schemas import ArchitectureRuleset


def resolve_layer_mapping(
    modules: List[str],
    ruleset: Dict[str, Any],
    ruleset_path: str,
    provider: Optional[str] = None,
    root_dir: Optional[str] = None,
) -> Dict[str, str]:
    """CLI wrapper around conformance.layer_matching.resolve_layer_mapping with click output."""
    return _shared_resolve_layer_mapping(
        modules=modules,
        ruleset=ruleset,
        ruleset_path=ruleset_path,
        provider=provider,
        root_dir=root_dir,
        info_fn=click.echo,
        warn_fn=lambda msg: click.secho(msg, fg="yellow"),
    )


def detect_default_provider() -> str:
    """Detects available LLM provider based on environment variables."""
    if os.getenv("GROQ_API_KEY"):
        return "groq"
    if os.getenv("GOOGLE_API_KEY"):
        return "gemini"
    if os.getenv("NVIDIA_API_KEY"):
        return "nvidia"
    if os.getenv("OPENAI_API_KEY"):
        return "openai"
    return "none"


def export_report(
    report: ConformanceReport,
    ruleset: Dict[str, Any],
    target_dir: str,
    out_path: str,
    G: Optional[Any] = None,
    mapping: Optional[Dict[str, str]] = None,
):
    """Exports the audit report to JSON, HTML, or Markdown."""
    ext = os.path.splitext(out_path)[1].lower()

    if ext == ".json":
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(report.model_dump_json(indent=2))
        click.secho(f"📄 Saved JSON audit report to: {out_path}", fg="cyan")

    elif ext in [".html", ".htm"]:
        if G is not None:
            from conformance.visualize import generate_interactive_html

            generate_interactive_html(
                G=G,
                output_file=out_path,
                mapping=mapping,
                violations=report.violations,
                score=report.score,
                total_edges_checked=report.total_edges_checked,
                project_name=ruleset.get("project_name", "Audit"),
                target_dir=target_dir,
                quiet=True,
            )
            click.secho(f"📄 Saved interactive HTML audit report to: {out_path}", fg="cyan")
            return
        violations_html = ""
        for idx, v in enumerate(report.violations, 1):
            line_str = f"Line {v.line_number}: " if v.line_number else ""
            snippet_str = f"<pre style='background:#1e1e1e;color:#f8f8f2;padding:8px;border-radius:4px;'>{line_str}{v.code_snippet or ''}</pre>" if v.code_snippet else ""
            violations_html += f"""
            <div style="border:1px solid #ff4757; background:rgba(255,71,87,0.05); border-radius:8px; padding:14px; margin-bottom:12px;">
                <h4 style="margin:0 0 6px 0; color:#ff4757;">Violation #{idx}: {v.source_module} ({v.source_layer}) &rarr; {v.target_module} ({v.target_layer})</h4>
                {snippet_str}
                <p><b>Hazard:</b> {v.explanation or v.reason}</p>
                <p style="color:#2ecc71;"><b>Remediation:</b> {v.remediation or 'Refactor to decouple dependencies.'}</p>
            </div>
            """
        if not violations_html:
            violations_html = "<p style='color:#2ecc71;'><b>✓ No architectural violations found!</b></p>"

        score_color = "#2ecc71" if report.score >= 80 else ("#f39c12" if report.score >= 50 else "#ff4757")

        html_content = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>Archon Conformance Report - {ruleset.get('project_name', 'Audit')}</title>
    <style>
        body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background: #0f1117; color: #e2e8f0; margin: 0; padding: 30px; }}
        .container {{ max-width: 900px; margin: 0 auto; background: #181b24; border-radius: 12px; padding: 28px; border: 1px solid #2f3542; }}
        .header {{ border-bottom: 1px solid #2f3542; padding-bottom: 16px; margin-bottom: 20px; }}
        .score {{ font-size: 36px; font-weight: bold; color: {score_color}; }}
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <h2>🏛️ Archon Architecture Conformance Audit</h2>
            <p>Target: <code>{target_dir}</code> | Blueprint: <b>{ruleset.get('project_name', 'Custom')}</b></p>
            <div class="score">{report.score:.1f}% Health Score</div>
            <p>Dependencies Checked: <b>{report.total_edges_checked}</b> | Violations: <b>{len(report.violations)}</b></p>
        </div>
        <h3>Architectural Violations</h3>
        {violations_html}
    </div>
</body>
</html>"""
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(html_content)
        click.secho(f"📄 Saved HTML audit report to: {out_path}", fg="cyan")

    elif ext in [".md", ".markdown"]:
        status_icon = "🟢" if report.score >= 80 else ("🟡" if report.score >= 50 else "🔴")
        status_text = "PASSED" if len(report.violations) == 0 else "DRIFT DETECTED"
        status_alert = "> [!TIP]\n> **Architectural Governance Passed:** All scanned modules conform strictly to the declared layers." if len(report.violations) == 0 else f"> [!CAUTION]\n> **Architectural Drift Detected:** Found **{len(report.violations)} forbidden inter-layer dependencies** that violate the blueprint rules."

        md_content = f"# 🏛️ Archon Architecture Conformance Audit\n\n"
        md_content += f"{status_alert}\n\n"
        md_content += f"### 📊 Key Performance Indicators\n\n"
        md_content += f"| Metric | Audit Value | Baseline Target | Status |\n"
        md_content += f"| :--- | :--- | :--- | :--- |\n"
        md_content += f"| **Architecture Health Score** | **`{report.score:.1f}%`** | `100.0%` | {status_icon} **{status_text}** |\n"
        md_content += f"| **Target Codebase** | `{os.path.basename(os.path.abspath(target_dir))}` | - | 📁 Scanned |\n"
        md_content += f"| **Enforced Blueprint** | `{ruleset.get('project_name', 'Custom')}` | - | 📋 Verified |\n"
        md_content += f"| **Internal Dependencies** | `{report.total_edges_checked} imports` | - | 🔗 Mapped |\n"
        md_content += f"| **Violations Flagged** | `{len(report.violations)} issues` | `0` | {'🛡️ Clean' if len(report.violations) == 0 else '⚠️ Needs Fix'} |\n\n"

        if not report.violations:
            md_content += "### 🛡️ Architectural Health Summary\n\n"
            md_content += "✨ **Zero architectural violations detected.** The codebase maintains clean separation of concerns and respects all inward dependency boundaries.\n"
        else:
            md_content += "### ⚠️ Flagged Architectural Violations\n\n"
            md_content += "| # | Offending Source | Forbidden Target | Layer Violation | Line |\n"
            md_content += "| :-: | :--- | :--- | :--- | :-: |\n"
            for idx, v in enumerate(report.violations, 1):
                line_str = f"L{v.line_number}" if v.line_number else "-"
                md_content += f"| **{idx}** | `{v.source_module}` | `{v.target_module}` | **{v.source_layer}** ➔ **{v.target_layer}** | `{line_str}` |\n"
            md_content += "\n---\n\n"

            md_content += "### 🔍 Deep Inspection & Remediation\n\n"
            for idx, v in enumerate(report.violations, 1):
                line_info = f" (Line {v.line_number})" if v.line_number else ""
                md_content += f"<details open>\n"
                md_content += f"<summary><b>Violation #{idx}: {v.source_module} ({v.source_layer}) ➔ {v.target_module} ({v.target_layer})</b></summary>\n\n"
                if v.line_number and v.code_snippet:
                    src_f = (v.source_file or "").lower()
                    fence = "typescript" if src_f.endswith((".ts", ".tsx")) else ("javascript" if src_f.endswith((".js", ".jsx", ".mjs", ".cjs")) else "python")
                    md_content += f"**Offending Code** `{line_info}`:\n```{fence}\n{v.code_snippet}\n```\n\n"
                md_content += f"**🧠 Architectural Hazard (XAI):**\n> {v.explanation or v.reason}\n\n"
                md_content += f"**💡 Recommended Remediation:**\n> {v.remediation or 'Invert or decouple this dependency.'}\n\n"
                md_content += f"</details>\n\n"

        with open(out_path, "w", encoding="utf-8") as f:
            f.write(md_content)
        click.secho(f"📄 Saved Markdown audit report to: {out_path}", fg="cyan")

    elif ext == ".pdf":
        try:
            from reportlab.lib.pagesizes import letter
            from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable
            from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
            from reportlab.lib import colors
            import datetime

            doc = SimpleDocTemplate(out_path, pagesize=letter, rightMargin=36, leftMargin=36, topMargin=36, bottomMargin=36)
            story = []
            styles = getSampleStyleSheet()

            brand_blue = colors.HexColor("#1e3a8a")
            brand_dark = colors.HexColor("#0f172a")
            color_pass = colors.HexColor("#16a34a")
            color_warn = colors.HexColor("#ea580c")
            color_fail = colors.HexColor("#dc2626")

            score_status = "PASSED" if len(report.violations) == 0 else "DRIFT DETECTED"

            title_style = ParagraphStyle('DocTitle', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=20, leading=24, textColor=brand_blue)
            subtitle_style = ParagraphStyle('DocSub', parent=styles['Normal'], fontName='Helvetica', fontSize=9, leading=13, textColor=colors.HexColor("#64748b"))
            h2_style = ParagraphStyle('SectionH2', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=12, leading=16, textColor=brand_dark, spaceBefore=10, spaceAfter=6)
            body_style = ParagraphStyle('Body', parent=styles['Normal'], fontName='Helvetica', fontSize=8.5, leading=12, textColor=brand_dark)
            code_style = ParagraphStyle('CodeBlock', parent=styles['Normal'], fontName='Courier-Bold', fontSize=8, leading=11, textColor=colors.HexColor("#b91c1c"))

            # Header
            story.append(Paragraph("🏛️ Archon Architectural Conformance Certificate", title_style))
            story.append(Paragraph(f"Generated on {datetime.datetime.now().strftime('%B %d, %Y - %H:%M:%S')} | Target: <b>{os.path.basename(os.path.abspath(target_dir))}</b>", subtitle_style))
            story.append(Spacer(1, 6))
            story.append(HRFlowable(width="100%", thickness=1.5, color=brand_blue, spaceBefore=4, spaceAfter=10))

            # KPI Table
            kpi_data = [
                [Paragraph("<b>Metric</b>", body_style), Paragraph("<b>Audit Result</b>", body_style), Paragraph("<b>Target</b>", body_style), Paragraph("<b>Status</b>", body_style)],
                [Paragraph("<b>Architecture Health Score</b>", body_style), Paragraph(f"<b>{report.score:.1f}%</b>", body_style), "100.0%", Paragraph(f"<b>{score_status}</b>", body_style)],
                [Paragraph("<b>Enforced Blueprint</b>", body_style), str(ruleset.get("project_name", "Custom")), "-", "Verified"],
                [Paragraph("<b>Dependencies Checked</b>", body_style), f"{report.total_edges_checked} imports", "-", "Analyzed"],
                [Paragraph("<b>Violations Flagged</b>", body_style), f"{len(report.violations)} issues", "0", "Clean" if len(report.violations) == 0 else "Action Required"]
            ]
            kpi_table = Table(kpi_data, colWidths=[160, 160, 90, 130])
            kpi_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor("#f1f5f9")),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
                ('PADDING', (0, 0), (-1, -1), 5),
                ('ALIGN', (2, 0), (-1, -1), 'CENTER'),
                ('BACKGROUND', (3, 1), (3, 1), colors.HexColor("#dcfce7") if len(report.violations) == 0 else colors.HexColor("#fee2e2")),
            ]))
            story.append(kpi_table)
            story.append(Spacer(1, 10))

            # Findings
            if not report.violations:
                story.append(Paragraph("🛡️ Architectural Health Summary", h2_style))
                story.append(Paragraph("✓ <b>Zero architectural violations detected.</b> The codebase strictly conforms to all defined architectural layer boundaries.", body_style))
            else:
                story.append(Paragraph("⚠️ Flagged Architectural Violations & Remediation", h2_style))
                for idx, v in enumerate(report.violations, 1):
                    v_title = f"<b>#{idx}: {v.source_module} ({v.source_layer}) &rarr; {v.target_module} ({v.target_layer})</b>"
                    story.append(Paragraph(v_title, ParagraphStyle('VTitle', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=9.5, textColor=color_fail, spaceBefore=4)))
                    if v.line_number and v.code_snippet:
                        story.append(Paragraph(f"Line {v.line_number}: {v.code_snippet}", code_style))
                    if v.explanation:
                        story.append(Paragraph(f"<b>Hazard:</b> {v.explanation}", body_style))
                    if v.remediation:
                        story.append(Paragraph(f"<b>Fix:</b> {v.remediation}", ParagraphStyle('Fix', parent=body_style, textColor=color_pass)))
                    story.append(Spacer(1, 4))

            doc.build(story)
            click.secho(f"📄 Saved PDF compliance certificate to: {out_path}", fg="cyan")
        except Exception as e:
            click.secho(f"❌ Error generating PDF report: {e}", fg="red", err=True)


BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
FIXTURES_DIR = os.path.join(BASE_DIR, "conformance", "fixtures")

PRESET_BLUEPRINTS = {
    "clean": os.path.join(FIXTURES_DIR, "clean_architecture.json"),
    "archon": os.path.join(FIXTURES_DIR, "archon_architecture.json"),
    "mvc": os.path.join(FIXTURES_DIR, "mvc_architecture.json"),
    "layered": os.path.join(FIXTURES_DIR, "layered_architecture.json"),
    "3tier": os.path.join(FIXTURES_DIR, "layered_architecture.json")
}


def resolve_ruleset_path(rules_arg: Optional[str], codebase_path: Optional[str] = None) -> str:
    """Resolves blueprint argument: prefers `<codebase>/.archon/ruleset.json` for workspace/auto/clean, else presets or path."""
    if codebase_path:
        ws_rule = os.path.join(os.path.abspath(codebase_path), ".archon", "ruleset.json")
        if os.path.isfile(ws_rule) and (not rules_arg or rules_arg.strip().lower() in ("workspace", "auto", "clean", "clean_architecture")):
            return ws_rule

    if not rules_arg:
        return PRESET_BLUEPRINTS["clean"]

    clean_arg = rules_arg.lower().strip()
    if clean_arg in PRESET_BLUEPRINTS:
        return PRESET_BLUEPRINTS[clean_arg]

    if os.path.exists(rules_arg):
        return os.path.abspath(rules_arg)

    # Check within fixtures directory
    candidate = os.path.join(FIXTURES_DIR, rules_arg)
    if os.path.exists(candidate):
        return candidate
    candidate_json = os.path.join(FIXTURES_DIR, f"{rules_arg}.json")
    if os.path.exists(candidate_json):
        return candidate_json

    return rules_arg


# ── Click CLI Group ───────────────────────────────────────────────────────────
@click.group(invoke_without_command=True)
@click.version_option(version="1.0.0", prog_name="archon")
@click.pass_context
def cli(ctx):
    """🏛️ Archon - Architecture Generation & Continuous Conformance Governance CLI

    Run `archon` on its own in a terminal to open the interactive CLI
    (arrow-key menus, slash commands, audit/self-heal controls, and agent chat).
    Run `archon runner` to start only the local IDE terminal runner.
    """
    if ctx.invoked_subcommand is None:
        if sys.stdin.isatty():
            from cli.tui import launch_interactive_cli
            launch_interactive_cli()
        else:
            click.echo(ctx.get_help())


@cli.command("check")
@click.argument("target", required=False, default=None)
@click.option(
    "--repo", "-r",
    default=None,
    help="Path to the target codebase directory to audit. (Can also be passed as positional argument: 'archon check <path>')."
)
@click.option(
    "--rules", "-b",
    default="clean",
    help="Path or preset name for architecture ruleset ('clean', 'archon', 'mvc', 'layered'). Default: 'clean'."
)
@click.option(
    "--provider", "-p",
    type=click.Choice(["kev-precise", "kev-efficient", "groq", "gemini", "nvidia", "openai", "qwen", "none"], case_sensitive=False),
    default="none",
    help="Classifier for modules no rule matches. kev-precise / kev-efficient = fine-tuned Kev-9B on the "
         "college GPU (KEV_URL; reads source / signatures), Groq fallback. Default: 'none' (fast offline mode)."
)
@click.option(
    "--out", "-o",
    type=click.Path(writable=True),
    default=None,
    help="Optional output file path for the audit report (.json, .html, .md)."
)
@click.option(
    "--threshold", "-t",
    type=float,
    default=100.0,
    help="Minimum Architecture Health Score (0-100) required to pass. Default: 100.0."
)
@click.option(
    "--exclude", "-e",
    multiple=True,
    help="Directory name(s) to exclude from AST scanning (e.g. -e test_codebases -e tests)."
)
@click.option(
    "--fail-on-violation/--no-fail",
    default=True,
    help="Whether to exit with non-zero code (1) if violations exist or score is below threshold."
)
def check_command(target: Optional[str], repo: Optional[str], rules: str, provider: str, out: Optional[str], threshold: float, exclude: tuple, fail_on_violation: bool):
    """
    Audit a codebase against an architectural blueprint ruleset.
    Usage: archon check [TARGET_PATH] [OPTIONS]
    """
    codebase_path = target or repo or "."
    if not os.path.exists(codebase_path):
        click.secho(f"❌ Error: Target codebase directory does not exist: '{codebase_path}'", fg="red", err=True)
        sys.exit(2)

    rules_path = resolve_ruleset_path(rules, codebase_path=codebase_path)
    if not os.path.exists(rules_path):
        click.secho(f"❌ Error: Architecture ruleset file does not exist: '{rules_path}'", fg="red", err=True)
        sys.exit(2)

    click.secho("\n========================================================================", fg="blue", bold=True)
    click.secho("🏛️  ARCHON ARCHITECTURE CONFORMANCE AUDIT", fg="cyan", bold=True)
    click.secho("========================================================================", fg="blue", bold=True)

    # 1. Load and validate ruleset
    try:
        with open(rules_path, "r", encoding="utf-8") as f:
            rules_data = json.load(f)
        ruleset_obj = ArchitectureRuleset(**rules_data)
        click.echo(f"📋 Loaded Blueprint: {click.style(ruleset_obj.project_name, bold=True)} ({len(ruleset_obj.layers)} layers, {len(ruleset_obj.rules)} rules)")
    except Exception as e:
        click.secho(f"❌ Error validating ruleset JSON schema: {e}", fg="red", err=True)
        sys.exit(2)

    # 2. Extract AST dependencies
    click.echo(f"🔍 Scanning codebase AST: {click.style(os.path.abspath(codebase_path), bold=True)}")
    raw_deps, module_to_file, composition_roots = scan_project_ast(codebase_path, exclude_dirs=list(exclude))
    if not raw_deps:
        click.secho(f"⚠️  No supported source files (.py, .ts, .tsx, .js, .jsx) found in {codebase_path}.", fg="yellow")
        sys.exit(0)

    # 3. Build graph
    G = build_dependency_graph(raw_deps)
    internal_nodes = [n for n, d in G.nodes(data=True) if d.get("node_type") == "internal" or d.get("type") == "internal"]
    click.echo(f"📊 Reality Graph constructed: {len(internal_nodes)} modules, {G.number_of_edges()} total dependencies")

    # 4. Resolve layer mapping
    chosen_provider = provider or detect_default_provider()
    mapping = resolve_layer_mapping(internal_nodes, rules_data, ruleset_path=rules_path, provider=chosen_provider,
                                    root_dir=codebase_path)
    for cr in composition_roots:
        if cr in G.nodes:
            mapping[cr] = "CompositionRoot"

    # 5. Run deterministic checker
    report = check_architecture(G=G, mapping=mapping, ruleset=rules_data)
    for v in report.violations:
        v.source_file = module_to_file.get(v.source_module) or v.source_file

    # 6. Format and display results
    click.secho("\n------------------------------------------------------------------------", fg="blue")
    score_color = "green" if report.score >= 80 else ("yellow" if report.score >= 50 else "red")
    score_status = "PASS" if report.score >= threshold and len(report.violations) == 0 else "FAIL"

    click.echo(
        f"Architecture Health Score: "
        + click.style(f"{report.score:.1f}%", fg=score_color, bold=True)
        + f" [{click.style(score_status, fg='green' if score_status == 'PASS' else 'red', bold=True)}] "
        + f"(Pass Threshold: {threshold:.1f}%)"
    )
    click.echo(f"Dependencies Checked:     {report.total_edges_checked}")
    click.echo(f"Violations Flagged:       {len(report.violations)}")
    click.secho("------------------------------------------------------------------------\n", fg="blue")

    if report.violations:
        click.secho("⚠️  DETECTED ARCHITECTURAL VIOLATIONS:\n", fg="red", bold=True)
        for idx, v in enumerate(report.violations, 1):
            click.secho(f"[{idx}] {v.source_module} ({v.source_layer}) ➔ {v.target_module} ({v.target_layer})", fg="red", bold=True)
            if v.line_number and v.code_snippet:
                click.secho(f"    📍 File snippet (line {v.line_number}):", fg="bright_black")
                click.secho(f"       {v.code_snippet}", fg="yellow")
            if v.explanation:
                click.secho(f"    🧠 Architectural Hazard: {v.explanation}", fg="white")
            if v.remediation:
                click.secho(f"    💡 Recommended Fix:     {v.remediation}", fg="green")
            click.echo()
    else:
        click.secho("✓ CONFORMANCE CHECK PASSED: Codebase strictly conforms to the architecture blueprint!\n", fg="green", bold=True)

    # 7. Export report if requested
    if out:
        export_report(report, rules_data, codebase_path, out, G=G, mapping=mapping)

    from conformance.jenkins import auto_trigger_jenkins_after_audit
    j_ok, j_msg = auto_trigger_jenkins_after_audit(codebase_path, rules)
    if j_ok:
        click.secho(f"🔔 {j_msg}", fg="cyan")

    # 8. Exit code
    if fail_on_violation and (len(report.violations) > 0 or report.score < threshold):
        click.secho(f"❌ Audit Failed: Found {len(report.violations)} violation(s). Exiting with code 1.\n", fg="red", bold=True)
        sys.exit(1)
    else:
        click.secho("✓ Audit Succeeded. Exiting with code 0.\n", fg="green", bold=True)
        sys.exit(0)


@cli.command("self-check")
@click.option(
    "--out", "-o",
    type=click.Path(writable=True),
    default=None,
    help="Optional output file path for the audit report (.json, .html, .md)."
)
@click.option(
    "--fail-on-violation/--no-fail",
    default=True,
    help="Whether to exit with non-zero code (1) if violations exist."
)
@click.pass_context
def self_check_command(ctx, out: Optional[str], fail_on_violation: bool):
    """
    Audit Archon on itself (Dogfooding mode).
    Scans Archon against archon_architecture.json, automatically excluding test codebases.
    """
    click.secho("\n🐶 Running Archon Self-Audit (Dogfooding mode)...", fg="magenta", bold=True)
    ctx.invoke(
        check_command,
        target=BASE_DIR,
        repo=None,
        rules="archon",
        provider="none",
        out=out,
        threshold=100.0,
        exclude=("test_codebases", "tests", "copilot_ide", "experiments", "kube-pred", "jenkins", "generation"),
        fail_on_violation=fail_on_violation
    )


@cli.command("generate")
@click.option(
    "--srs", "-s",
    required=True,
    type=click.Path(exists=True, file_okay=True, dir_okay=False, readable=True),
    help="Path to the Software Requirements Specification (SRS) text or markdown file."
)
@click.option(
    "--out", "-o",
    default="architecture.json",
    help="Output file path for the generated architecture blueprint ruleset JSON."
)
def generate_command(srs: str, out: str):
    """
    Generate an architectural blueprint ruleset from a Software Requirements Specification (SRS).
    Delegates to the ArcGen microservice CLI (`copilot_ide/services/arcgen_service/cli.py`).
    """
    import subprocess

    arcgen_cli = os.path.join(BASE_DIR, "copilot_ide", "services", "arcgen_service", "cli.py")
    if not os.path.isfile(arcgen_cli):
        click.secho("❌ ArcGen CLI not found at copilot_ide/services/arcgen_service/cli.py.", fg="red", err=True)
        sys.exit(1)

    click.secho("\n========================================================================", fg="blue", bold=True)
    click.secho("🏛️  ARCHON ARCHITECTURE GENERATION PIPELINE (ArcGen)", fg="cyan", bold=True)
    click.secho("========================================================================", fg="blue", bold=True)
    click.echo(f"📄 Reading SRS from: {click.style(srs, bold=True)}")
    click.echo(f"🎯 Target output: {out}\n")
    rc = subprocess.call([sys.executable, arcgen_cli, "--file", srs, "--out", out])
    sys.exit(rc)


@cli.command("runner")
@click.option("--port", "-p", default=7337, show_default=True, help="Port on 127.0.0.1 the IDE connects to.")
@click.option("--ui-url", default=lambda: os.environ.get("ARCHON_UI_URL", "http://localhost:3000"), show_default="http://localhost:3000", help="Where the IDE runs; its origin is the only one allowed in.")
@click.option("--api-url", default=lambda: os.environ.get("ARCHON_API_URL", "http://localhost:8000"), show_default="http://localhost:8000", help="Orchestrator that GitHub calls are forwarded to.")
@click.option("--allow-origin", multiple=True, help="Another browser origin to allow (repeatable).")
@click.option("--shell", "shell", default=None, help="Shell to start, e.g. bash or pwsh (default: your usual shell).")
@click.option("--no-browser", is_flag=True, help="Don't open the IDE.")
def runner_command(port: int, ui_url: str, api_url: str, allow_origin: tuple, shell: Optional[str], no_browser: bool):
    """Start the local runner: a real terminal and the GitHub token for the IDE."""
    try:
        from cli.runner import RunnerConfig, origins_for, serve
        from cli.runner.pty_session import default_shell
    except ImportError as e:
        click.secho(f"The runner needs extra packages ({e.name}). Install them with:", fg="red")
        click.echo('  pip install -e ".[runner]"')
        sys.exit(1)

    config = RunnerConfig(
        cwd=os.getcwd(),
        api_url=api_url,
        allowed_origins=origins_for(ui_url, list(allow_origin)),
        shell=shell.split() if shell else default_shell(),
    )
    try:
        serve(config, port=port, open_url=None if no_browser else f"{ui_url.rstrip('/')}/ide", echo=click.echo)
    except OSError:
        click.secho(f"Port {port} is in use. Is another archon runner open? Stop it, or pass --port.", fg="red")
        sys.exit(1)


@cli.command("tui")
def tui_command():
    """Launch the interactive Claude Code-style Archon terminal UI."""
    from cli.tui import launch_interactive_cli
    launch_interactive_cli()


@cli.command("cli")
def cli_alias_command():
    """Launch the standalone interactive Archon CLI agent on the current folder."""
    from cli.tui import launch_interactive_cli
    launch_interactive_cli()


@cli.command("ui")
@click.argument("target", required=False, default=".")
@click.option("--port", "-p", type=int, default=8420, show_default=True, help="Port on 127.0.0.1 for the single-port Archon UI + API.")
@click.option("--eval", "eval_mode", is_flag=True, help="Expose Ask (RAG) and Evaluation tabs in the Web UI.")
@click.option("--dev", "dev_mode", is_flag=True, help="Run Next.js dev server (:3000) with hot reload alongside native API.")
@click.option("--no-open", is_flag=True, help="Start server without opening a browser tab.")
@click.option("--no-auth", is_flag=True, help="Bypass the Web UI login wall locally (sets ARCHON_AUTH_REQUIRED=0).")
@click.option("--require-auth", is_flag=True, help="Enable the Web UI login wall locally (sets ARCHON_AUTH_REQUIRED=1).")
def ui_command(target: str, port: int, eval_mode: bool, dev_mode: bool, no_open: bool, no_auth: bool, require_auth: bool):
    """Boot the native single-port Archon Web Studio & Editor on a project folder (zero Docker)."""
    from pathlib import Path
    from cli.ui_server import serve_ui

    ws = Path(target).expanduser().resolve()
    if not ws.is_dir():
        raise click.ClickException(f"Target folder does not exist: {ws}")
    if require_auth:
        os.environ["ARCHON_AUTH_REQUIRED"] = "1"
    elif no_auth:
        os.environ["ARCHON_AUTH_REQUIRED"] = "0"
    serve_ui(
        workspace=ws,
        port=port,
        eval_mode=eval_mode,
        dev_mode=dev_mode,
        open_browser=not no_open,
        echo=click.echo,
    )


from cli.models_cmd import models_group  # noqa: E402
from cli.discord_cmd import discord_group  # noqa: E402
from cli.mcp_cmd import register as register_mcp  # noqa: E402
cli.add_command(models_group)
cli.add_command(discord_group)
register_mcp(cli)


@cli.command("heal")
@click.argument("target", required=False, default=".")
@click.option("--rules", "-b", default="clean", show_default=True, help="Blueprint preset ('clean', 'archon', 'mvc', 'layered') or ruleset JSON path.")
@click.option("--mode", "-m", type=click.Choice(["all", "single"], case_sensitive=False), default="all", show_default=True, help="Heal all eligible violations or a single violation.")
@click.option("--violation", "-v", "violation_id", default=None, help="Target violation ID ('source_module->target_module') when --mode single.")
@click.option("--provider", "-p", default=None, help="LLM provider (omnikey | groq | gemini | openai | nvidia | freellmapi | auto).")
@click.option("--model", default=None, help="Optional model override for the healing agent.")
@click.option("--max-attempts", type=int, default=3, show_default=True, help="Maximum LangGraph repair attempts (1-5).")
@click.option("--out-dir", "-o", default="archon_heal_out", show_default=True, help="Directory to write heal_report.json, heal_diff.patch, and heal_summary.md.")
def heal_command(
    target: str,
    rules: str,
    mode: str,
    violation_id: Optional[str],
    provider: Optional[str],
    model: Optional[str],
    max_attempts: int,
    out_dir: str,
):
    """Run sandboxed self-healing without modifying the workspace and export verified diffs."""
    from cli.heal_ci import run_headless_heal

    try:
        report, artifacts = run_headless_heal(
            target_path=target,
            rules=rules,
            mode=mode.lower(),
            violation_id=violation_id,
            provider=provider,
            model=model,
            max_attempts=max_attempts,
            out_dir=out_dir,
            echo=click.echo,
        )
    except Exception as exc:
        click.secho(f"❌ Self-heal error: {exc}", fg="red", err=True)
        sys.exit(1)

    click.secho(f"📄 Heal report:  {artifacts['report']}", fg="cyan")
    click.secho(f"📄 Heal diff:    {artifacts['diff']}", fg="cyan")
    click.secho(f"📄 Heal summary: {artifacts['summary']}", fg="cyan")

    if report.previews and report.status in ("healed", "partial"):
        click.secho(f"✓ Self-heal produced {len(report.previews)} verified file change(s) ({report.status}).", fg="green")
        sys.exit(0)

    click.secho(f"⚠️  Self-heal did not produce verified patches ({report.status}): {report.summary}", fg="yellow", err=True)
    sys.exit(2)


@cli.command("apply-heal")
@click.argument("report_json", type=click.Path(exists=True, dir_okay=False, readable=True))
@click.option("--target", "-t", default=None, help="Override target codebase directory (defaults to report.codebase).")
@click.option("--file", "-f", "only_files", multiple=True, help="Apply patches only for specified relative file path(s).")
@click.option("--verify/--no-verify", default=True, show_default=True, help="Re-run conformance audit after applying patches.")
def apply_heal_command(report_json: str, target: Optional[str], only_files: tuple, verify: bool):
    """Validate guardrails and apply approved patches from a heal_report.json file."""
    from cli.heal_ci import apply_approved_heal

    try:
        result = apply_approved_heal(
            report_path=report_json,
            target_override=target,
            only_files=list(only_files) if only_files else None,
            verify=verify,
            echo=click.echo,
        )
    except Exception as exc:
        click.secho(f"❌ Apply-heal failed: {exc}", fg="red", err=True)
        sys.exit(1)

    click.secho(f"✓ Applied {len(result['applied_files'])} file(s) cleanly.", fg="green")
    sys.exit(0)


@cli.command("ci-gate")
@click.option("--stage", type=click.Choice(["heal-control", "audit-pass", "accept-changes", "notify"], case_sensitive=False), required=True, help="Approval gate stage or one-way notification.")
@click.option("--api-url", default=lambda: os.environ.get("APPROVAL_API_URL", "https://archon-api.gentlemushroom-d7227a19.uaenorth.azurecontainerapps.io"), show_default=True, help="Archon API base URL hosting /api/ci/approvals.")
@click.option("--audit-json", type=click.Path(exists=True, dir_okay=False, readable=True), default=None, help="Audit JSON path for heal-control stage.")
@click.option("--heal-report", type=click.Path(exists=True, dir_okay=False, readable=True), default=None, help="Heal report JSON path for accept-changes stage.")
@click.option("--diff-file", type=click.Path(exists=True, dir_okay=False, readable=True), default=None, help="Unified diff patch file for accept-changes stage.")
@click.option("--build-id", default="", help="CI build identifier.")
@click.option("--build-url", default="", help="CI build URL.")
@click.option("--target", default=".", help="Audited target path.")
@click.option("--title", default="Archon CI/CD Update", help="Notification title for --stage notify.")
@click.option("--message", default="", help="Notification message for --stage notify.")
@click.option("--timeout", type=int, default=1800, show_default=True, help="Seconds to wait for remote approval.")
@click.option("--poll-interval", type=float, default=3.0, show_default=True, help="Seconds between status polls.")
@click.option("--decision-out", default="gate_decision.json", show_default=True, help="Path to write gate decision JSON.")
def ci_gate_command(
    stage: str,
    api_url: str,
    audit_json: Optional[str],
    heal_report: Optional[str],
    diff_file: Optional[str],
    build_id: str,
    build_url: str,
    target: str,
    title: str,
    message: str,
    timeout: int,
    poll_interval: float,
    decision_out: str,
):
    """Run an interactive mobile/WhatsApp/ntfy/Discord CI approval gate."""
    from pathlib import Path
    from cli.approval_gate import run_remote_approval_gate, send_status_notification

    norm_stage = stage.lower()
    ntfy_topic = os.environ.get("NTFY_TOPIC", "").strip() or None
    ntfy_server = os.environ.get("NTFY_SERVER", "https://ntfy.sh").strip() or "https://ntfy.sh"
    discord_url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip() or None
    discord_bot_token = os.environ.get("DISCORD_BOT_TOKEN", "").strip() or None
    discord_channel_id = os.environ.get("DISCORD_CHANNEL_ID", "").strip() or None
    wa_token = os.environ.get("WHATSAPP_ACCESS_TOKEN", "").strip() or None
    wa_phone_id = os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "").strip() or None
    wa_to = os.environ.get("WHATSAPP_TO", "").strip() or None
    ci_secret = os.environ.get("ARCHON_CI_SECRET", "").strip() or None
    if not discord_url or not discord_bot_token or not discord_channel_id or not ci_secret:
        try:
            from conformance.discord_bridge import resolve_discord_settings

            ds = resolve_discord_settings(workspace=Path(target).resolve() if Path(target).exists() else None)
            discord_url = discord_url or (str(ds.get("webhook_url") or "").strip() or None)
            discord_bot_token = discord_bot_token or (str(ds.get("bot_token") or "").strip() or None)
            discord_channel_id = discord_channel_id or (str(ds.get("channel_id") or "").strip() or None)
            ci_secret = ci_secret or (str(ds.get("ci_secret") or "").strip() or None)
        except Exception:
            pass

    if norm_stage == "notify":
        sent = send_status_notification(
            title=title,
            message=message or "Archon CI/CD notification.",
            ntfy_topic=ntfy_topic,
            ntfy_server=ntfy_server,
            discord_webhook_url=discord_url,
            discord_bot_token=discord_bot_token,
            discord_channel_id=discord_channel_id,
            whatsapp_token=wa_token,
            whatsapp_phone_id=wa_phone_id,
            whatsapp_to=wa_to,
        )
        click.echo(f"Notification dispatch status: {json.dumps(sent)}")
        sys.exit(0)

    audit_data = json.loads(Path(audit_json).read_text(encoding="utf-8")) if audit_json else None
    heal_data = json.loads(Path(heal_report).read_text(encoding="utf-8")) if heal_report else None
    diff_text = Path(diff_file).read_text(encoding="utf-8") if diff_file else ""

    try:
        decision = run_remote_approval_gate(
            api_url=api_url,
            stage=norm_stage,
            audit_data=audit_data,
            heal_report_data=heal_data,
            diff_text=diff_text,
            build_id=build_id,
            build_url=build_url,
            target=target,
            timeout_s=timeout,
            poll_interval_s=poll_interval,
            ci_secret=ci_secret,
            ntfy_topic=ntfy_topic,
            ntfy_server=ntfy_server,
            discord_webhook_url=discord_url,
            discord_bot_token=discord_bot_token,
            discord_channel_id=discord_channel_id,
            whatsapp_token=wa_token,
            whatsapp_phone_id=wa_phone_id,
            whatsapp_to=wa_to,
            echo=click.echo,
        )
    except Exception as exc:
        click.secho(f"❌ CI gate error: {exc}", fg="red", err=True)
        sys.exit(1)

    out_p = Path(decision_out)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(decision, indent=2), encoding="utf-8")
    click.secho(f"📄 Gate decision saved to: {out_p} (action={decision.get('action')})", fg="cyan")

    if decision.get("action") == "timeout":
        click.secho("⏰ Approval gate timed out.", fg="red", err=True)
        sys.exit(1)
    sys.exit(0)


@cli.command("init")
@click.argument("target", required=False, default=".")
@click.option(
    "--blueprint", "-b",
    type=click.Choice(["clean", "layered", "mvc"], case_sensitive=False),
    default="clean",
    help="Architecture style blueprint ('clean', 'layered', 'mvc'). Default: 'clean'.",
)
@click.option(
    "--stack", "-s",
    type=click.Choice(["python", "ts", "fullstack", "none"], case_sensitive=False),
    default="python",
    help="Target starter stack ('python', 'ts', 'fullstack', 'none'). Default: 'python'.",
)
@click.option("--name", "-n", default=None, help="Project name override.")
@click.option("--prompt", "-p", default=None, help="Optional app description for prompt-driven starter generation.")
@click.option("--model", "-m", default=None, help="Optional model spec override when using --prompt.")
@click.option("--overwrite", is_flag=True, default=False, help="Overwrite existing starter files.")
def init_command(
    target: str,
    blueprint: str,
    stack: str,
    name: Optional[str],
    prompt: Optional[str],
    model: Optional[str],
    overwrite: bool,
):
    """Initialize `.archon/ruleset.json` and scaffold an architecture-compliant project."""
    from conformance.scaffolder import init_workspace

    res = init_workspace(
        target_dir=target,
        project_name=name,
        blueprint=blueprint.lower(),
        stack=stack.lower(),
        prompt=prompt,
        model_spec=model,
        overwrite=overwrite,
    )
    click.secho(f"Initialized Archon workspace: {res.workspace_path}", fg="cyan", bold=True)
    click.echo(f"  Project   : {res.project_name} (blueprint={blueprint.lower()}, stack={res.stack})")
    click.echo(f"  Contract  : {res.ruleset_path}")
    click.echo(f"  Created   : {len(res.created_files)} file(s)" + (f" ({', '.join(res.created_files[:6])})" if res.created_files else ""))
    if res.skipped_files:
        click.echo(f"  Skipped   : {len(res.skipped_files)} existing file(s)")
    if res.undo_id:
        click.echo(f"  Undo ID   : {res.undo_id} (use /undo or archon check)")
    score = res.conformance.get("score", 100.0)
    viols = len(res.conformance.get("violations") or [])
    edges = res.conformance.get("checked_edges", 0)
    click.secho(f"  Guard     : {score:.1f}% ({edges} edge(s) checked, {viols} violation(s))", fg="green" if viols == 0 else "yellow")


if __name__ == "__main__":
    cli()
