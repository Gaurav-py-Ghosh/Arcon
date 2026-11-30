"""Headless CI/CD helpers for sandboxed self-healing and verified patch application."""
from __future__ import annotations

import difflib
import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from conformance.healing.guardrails import check_patch_file, resolve_safe_subpath
from conformance.healing.jobs import HealJob, _execute_heal_job
from conformance.healing.sandbox import apply_patches
from conformance.healing.schemas import (
    FileDiffPreview,
    FilePatch,
    HealingPlan,
    HealingReport,
    HealJobRequest,
    PatchSet,
)
from conformance.studio.blueprints import get_blueprint_by_id
from conformance.studio.service import ConformanceService

SHORTCUT_TO_BLUEPRINT_ID = {
    "clean": "clean_architecture",
    "archon": "archon_architecture",
    "mvc": "mvc_architecture",
    "layered": "layered_architecture",
    "3tier": "layered_architecture",
}


def resolve_heal_blueprint(rules_arg: Optional[str]) -> Tuple[str, Optional[Dict[str, Any]]]:
    """Resolve CLI rules argument to (blueprint_id, custom_ruleset)."""
    if not rules_arg or not str(rules_arg).strip():
        return "clean_architecture", None

    raw = str(rules_arg).strip()
    key = raw.lower()
    if key in SHORTCUT_TO_BLUEPRINT_ID:
        return SHORTCUT_TO_BLUEPRINT_ID[key], None

    if get_blueprint_by_id(raw) is not None:
        return raw, None

    candidate = Path(raw)
    if candidate.is_file():
        loaded = json.loads(candidate.read_text(encoding="utf-8"))
        return "custom", loaded

    raise FileNotFoundError(f"Architecture ruleset not found: '{rules_arg}'")


def format_unified_diff(previews: List[FileDiffPreview]) -> str:
    """Render standard unified diff text across all FileDiffPreview items."""
    chunks: List[str] = []
    for preview in previews:
        fromfile = "/dev/null" if preview.operation == "create" and not preview.before else f"a/{preview.path}"
        tofile = f"b/{preview.path}"
        before_lines = preview.before.splitlines(keepends=True)
        after_lines = preview.after.splitlines(keepends=True)
        if before_lines and not before_lines[-1].endswith("\n"):
            before_lines[-1] += "\n"
        if after_lines and not after_lines[-1].endswith("\n"):
            after_lines[-1] += "\n"
        diff_lines = list(
            difflib.unified_diff(
                before_lines,
                after_lines,
                fromfile=fromfile,
                tofile=tofile,
            )
        )
        if diff_lines:
            chunks.append("".join(diff_lines))
    return "\n".join(chunks)


def format_heal_summary_md(report: HealingReport) -> str:
    """Format a concise Markdown summary of a sandbox self-healing run."""
    lines: List[str] = [
        "# Archon Self-Heal Report",
        "",
        f"- **Status:** `{report.status}`",
        f"- **Codebase:** `{report.codebase}`",
        f"- **Blueprint:** `{report.blueprint_id}`",
        f"- **Attempts:** `{report.attempts}`",
    ]
    if report.summary:
        lines.append(f"- **Summary:** {report.summary}")

    if report.verification:
        v = report.verification
        lines.extend([
            "",
            "## Verification Metrics",
            "",
            "| Metric | Before | After |",
            "| :--- | :---: | :---: |",
            f"| Health Score | `{v.health_before:.1f}%` | `{v.health_after:.1f}%` |",
            f"| Violations | `{v.violations_before}` | `{v.violations_after}` |",
            "",
            f"- **Verification Passed:** `{v.passed}`",
            f"- **Tests Passed:** `{v.tests_passed}`",
        ])
        if v.resolved_violation_ids:
            lines.append(f"- **Resolved Violations:** {', '.join(f'`{x}`' for x in v.resolved_violation_ids)}")
        if v.new_violation_ids:
            lines.append(f"- **New Violations:** {', '.join(f'`{x}`' for x in v.new_violation_ids)}")
        if v.guardrail_rejections:
            lines.append(f"- **Guardrail Rejections:** {'; '.join(v.guardrail_rejections)}")
        if v.syntax_errors:
            lines.append(f"- **Syntax Errors:** {'; '.join(v.syntax_errors)}")

    if report.previews:
        lines.extend(["", "## Proposed File Changes", ""])
        for preview in report.previews:
            lines.append(f"- `{preview.path}` ({preview.operation}) — {preview.summary or 'patch ready'}")

    if report.skipped_violations:
        lines.extend(["", "## Skipped Violations", ""])
        for item in report.skipped_violations:
            lines.append(f"- `{item.get('id', '?')}`: {item.get('reason', '')}")

    lines.append("")
    return "\n".join(lines)


def run_headless_heal(
    target_path: str = ".",
    rules: Optional[str] = "clean",
    mode: str = "all",
    violation_id: Optional[str] = None,
    provider: Optional[str] = None,
    model: Optional[str] = None,
    max_attempts: int = 3,
    out_dir: str = "archon_heal_out",
    echo: Callable[[str], None] = print,
    plan_fn: Optional[Callable[[Dict[str, Any]], HealingPlan]] = None,
    patch_fn: Optional[Callable[[Dict[str, Any]], PatchSet]] = None,
) -> Tuple[HealingReport, Dict[str, str]]:
    """Run sandboxed self-healing synchronously and write JSON, diff patch, and Markdown artifacts."""
    resolved_target = Path(target_path or ".").resolve()
    if not resolved_target.exists():
        raise FileNotFoundError(f"Target codebase directory does not exist: '{target_path}'")

    blueprint_id, custom_ruleset = resolve_heal_blueprint(rules)
    norm_provider = None if provider in (None, "", "auto", "none") else provider
    norm_model = model.strip() if isinstance(model, str) and model.strip() else None

    req = HealJobRequest(
        codebase_path=str(resolved_target),
        blueprint_id=blueprint_id,
        custom_ruleset=custom_ruleset,
        mode="single" if mode == "single" else "all",
        violation_id=violation_id,
        provider=norm_provider,
        model=norm_model,
        max_attempts=max_attempts,
        include_external=True,
    )

    job = HealJob(req)
    orig_emit = job.emit

    def _streaming_emit(
        event_type: str,
        message: str = "",
        data: Optional[Dict[str, Any]] = None,
    ) -> None:
        agent = data.get("_agent") if isinstance(data, dict) else None
        if message:
            prefix = f"[{agent}] " if agent else ""
            echo(f"{prefix}{message}")
        orig_emit(event_type, message, data)

    job.emit = _streaming_emit  # type: ignore[method-assign]
    _execute_heal_job(job, plan_fn=plan_fn, patch_fn=patch_fn)

    report = job.report
    if report is None:
        err_msgs = [ev.get("message", "") for ev in job.events if ev.get("type") == "error"]
        summary = err_msgs[-1] if err_msgs else "Healing job failed without producing a report."
        report = HealingReport(
            status="failed",
            codebase=str(resolved_target),
            blueprint_id=blueprint_id,
            summary=summary,
        )

    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    report_file = out_path / "heal_report.json"
    diff_file = out_path / "heal_diff.patch"
    summary_file = out_path / "heal_summary.md"

    report_file.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    diff_file.write_text(format_unified_diff(report.previews), encoding="utf-8")
    summary_file.write_text(format_heal_summary_md(report), encoding="utf-8")

    return report, {
        "report": str(report_file),
        "diff": str(diff_file),
        "summary": str(summary_file),
    }


def _validate_selected_patches(target_dir: Path, patches: List[FilePatch]) -> List[str]:
    """Pre-validate path safety, search/replace uniqueness, and AST guardrails without mutating files."""
    errors: List[str] = []
    staged: Dict[str, Tuple[Optional[str], str]] = {}

    for patch in patches:
        raw_rel = patch.path.replace("\\", "/")
        if ".." in Path(raw_rel).parts or raw_rel.startswith("/"):
            errors.append(f"{patch.path}: path traversal rejected")
            continue
        rel = raw_rel.lstrip("/")
        try:
            target = resolve_safe_subpath(target_dir, rel)
        except ValueError as exc:
            errors.append(str(exc))
            continue

        if patch.operation == "create":
            before = staged[rel][0] if rel in staged else (target.read_text(encoding="utf-8") if target.exists() else None)
            after = patch.content or ""
        else:
            if rel in staged:
                before, current = staged[rel]
            elif target.exists():
                current = target.read_text(encoding="utf-8")
                before = current
            else:
                errors.append(f"{rel}: target file does not exist for modify patch")
                continue

            after = current
            edit_failed = False
            for edit in patch.edits:
                count = after.count(edit.search)
                if count != 1:
                    errors.append(f"{rel}: search block matched {count} times (must match once)")
                    edit_failed = True
                    break
                after = after.replace(edit.search, edit.replace, 1)
            if edit_failed:
                continue

        staged[rel] = (before, after)

    for rel, (before, after) in staged.items():
        errors.extend(check_patch_file(rel, before, after))

    return errors


def apply_approved_heal(
    report_path: str,
    target_override: Optional[str] = None,
    only_files: Optional[List[str]] = None,
    verify: bool = True,
    echo: Callable[[str], None] = print,
) -> Dict[str, Any]:
    """Validate guardrails, apply approved patches from `heal_report.json`, and optionally re-audit."""
    raw = json.loads(Path(report_path).read_text(encoding="utf-8"))
    report = HealingReport.model_validate(raw)

    target_dir = Path(target_override or report.codebase).resolve()
    if not target_dir.is_dir():
        raise FileNotFoundError(f"Target directory does not exist: '{target_dir}'")

    selected = list(report.patches)
    if only_files:
        wanted = {f.replace("\\", "/").lstrip("/") for f in only_files if f.strip()}
        selected = [p for p in selected if p.path.replace("\\", "/").lstrip("/") in wanted]

    if not selected:
        raise ValueError("No patches selected to apply.")

    guardrail_errors = _validate_selected_patches(target_dir, selected)
    if guardrail_errors:
        raise ValueError("Guardrail validation failed: " + "; ".join(guardrail_errors))

    changes, apply_errors = apply_patches(target_dir, selected)
    if apply_errors:
        raise RuntimeError("Failed to apply patches: " + "; ".join(apply_errors))

    applied_files = sorted(changes.keys())
    echo(f"Applied {len(applied_files)} file(s): {', '.join(applied_files)}")

    result: Dict[str, Any] = {
        "status": "applied",
        "codebase": str(target_dir),
        "applied_files": applied_files,
        "verified": False,
        "health_after": None,
        "violations_after": None,
    }

    if verify:
        audit = ConformanceService(str(target_dir)).run_audit(
            target_path=str(target_dir),
            blueprint_id=report.blueprint_id,
            persist_session=False,
        )
        if audit.get("status") != "success":
            raise RuntimeError(f"Post-apply audit failed: {audit.get('error', 'unknown error')}")
        health_after = float(audit.get("metrics", {}).get("healthScore", 0.0))
        violations_after = len(audit.get("violations") or [])
        result["health_after"] = health_after
        result["violations_after"] = violations_after
        result["verified"] = True
        echo(f"Post-apply audit: {health_after:.1f}% health, {violations_after} violation(s)")

    return result
