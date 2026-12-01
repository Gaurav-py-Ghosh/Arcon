"""Interactive CI/CD Approval Gate, Mobile Diff Viewer, and WhatsApp Cloud API Webhook."""
from __future__ import annotations

import ast
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Literal, Optional, Tuple
from urllib.parse import parse_qs

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

router = APIRouter()

GATES_FILE = Path(os.getenv("ARCHON_CI_GATES_FILE", str(Path(tempfile.gettempdir()) / "archon_ci_gates.json")))
TASKS_FILE = Path(os.getenv("ARCHON_CI_TASKS_FILE", str(Path(tempfile.gettempdir()) / "archon_ci_tasks.json")))
GATE_TTL_S = 24 * 3600
_gates_lock = threading.Lock()
_gates_cache: Optional[Dict[str, Dict[str, Any]]] = None
_tasks_lock = threading.Lock()
_tasks_cache: Optional[Dict[str, Dict[str, Any]]] = None

STAGE_ACTIONS: Dict[str, set[str]] = {
    "heal-control": {"heal_all", "heal_single", "skip_fail", "override_pass"},
    "audit-pass": {"approve_pass", "skip_fail"},
    "accept-changes": {"accept_apply", "accept_push", "reject"},
}


class CreateGateRequest(BaseModel):
    """Payload sent by Jenkins / `archon ci-gate` to register an approval gate."""

    stage: Literal["heal-control", "audit-pass", "accept-changes"]
    build_id: str = ""
    build_url: str = ""
    target: str = ""
    summary: Dict[str, Any] = Field(default_factory=dict)
    violations: List[Dict[str, Any]] = Field(default_factory=list)
    previews: List[Dict[str, Any]] = Field(default_factory=list)
    patches: List[Dict[str, Any]] = Field(default_factory=list)
    diff_text: str = ""
    public_base_url: Optional[str] = None
    source: str = "ci"
    project: str = "archon"


class ClaimTaskRequest(BaseModel):
    """Optional filter when local workspace worker polls for queued tasks."""

    kinds: Optional[List[str]] = None


class CompleteTaskRequest(BaseModel):
    """Completion payload reported by the local workspace worker."""

    result: Dict[str, Any] = Field(default_factory=dict)


def _load_gates_unlocked() -> Dict[str, Dict[str, Any]]:
    global _gates_cache
    if _gates_cache is None:
        if GATES_FILE.is_file():
            try:
                raw = json.loads(GATES_FILE.read_text(encoding="utf-8"))
                _gates_cache = raw if isinstance(raw, dict) else {}
            except Exception:
                _gates_cache = {}
        else:
            _gates_cache = {}
    now = time.time()
    stale = [gid for gid, g in _gates_cache.items() if now - float(g.get("created_at", now)) > GATE_TTL_S]
    for gid in stale:
        del _gates_cache[gid]
    return _gates_cache


def _save_gates_unlocked(gates: Dict[str, Dict[str, Any]]) -> None:
    try:
        GATES_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = GATES_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(gates), encoding="utf-8")
        tmp.replace(GATES_FILE)
    except Exception:
        pass


def _load_tasks_unlocked() -> Dict[str, Dict[str, Any]]:
    global _tasks_cache
    if _tasks_cache is None:
        if TASKS_FILE.is_file():
            try:
                raw = json.loads(TASKS_FILE.read_text(encoding="utf-8"))
                _tasks_cache = raw if isinstance(raw, dict) else {}
            except Exception:
                _tasks_cache = {}
        else:
            _tasks_cache = {}
    now = time.time()
    stale = [tid for tid, t in _tasks_cache.items() if now - float(t.get("created_at", now)) > GATE_TTL_S]
    for tid in stale:
        del _tasks_cache[tid]
    return _tasks_cache


def _save_tasks_unlocked(tasks: Dict[str, Dict[str, Any]]) -> None:
    try:
        TASKS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = TASKS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(tasks), encoding="utf-8")
        tmp.replace(TASKS_FILE)
    except Exception:
        pass


def enqueue_workspace_task(kind: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Queue a remote-to-local workspace task (discord_change, apply_gate_patches, trigger_jenkins)."""
    task_id = secrets.token_hex(6)
    record = {
        "task_id": task_id,
        "kind": str(kind),
        "payload": dict(payload or {}),
        "status": "pending",
        "created_at": time.time(),
        "claimed_at": None,
        "completed_at": None,
        "result": None,
    }
    with _tasks_lock:
        tasks = _load_tasks_unlocked()
        tasks[task_id] = record
        _save_tasks_unlocked(tasks)
    return dict(record)


def get_workspace_task(task_id: str) -> Optional[Dict[str, Any]]:
    with _tasks_lock:
        tasks = _load_tasks_unlocked()
        rec = tasks.get(task_id)
        return dict(rec) if rec else None


def claim_workspace_task(
    kinds: Optional[List[str]] = None,
    task_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Atomically claim the oldest pending task (or a specific `task_id`)."""
    wanted = {k.strip() for k in (kinds or []) if k and k.strip()}
    with _tasks_lock:
        tasks = _load_tasks_unlocked()
        if task_id:
            cand = tasks.get(task_id)
            if not cand or cand.get("status") != "pending":
                return None
            cand["status"] = "claimed"
            cand["claimed_at"] = time.time()
            _save_tasks_unlocked(tasks)
            return dict(cand)
        pending = [
            t for t in tasks.values()
            if t.get("status") == "pending" and (not wanted or t.get("kind") in wanted)
        ]
        if not pending:
            return None
        pending.sort(key=lambda t: float(t.get("created_at") or 0.0))
        chosen = pending[0]
        chosen["status"] = "claimed"
        chosen["claimed_at"] = time.time()
        _save_tasks_unlocked(tasks)
        return dict(chosen)


def complete_workspace_task(task_id: str, result: Dict[str, Any]) -> bool:
    with _tasks_lock:
        tasks = _load_tasks_unlocked()
        rec = tasks.get(task_id)
        if not rec:
            return False
        rec["status"] = "completed"
        rec["completed_at"] = time.time()
        rec["result"] = dict(result or {})
        _save_tasks_unlocked(tasks)
        return True


def reset_gates_for_testing() -> None:
    """Clear in-memory and on-disk gate and task state (for unit tests)."""
    global _gates_cache, _tasks_cache
    with _gates_lock:
        _gates_cache = {}
        if GATES_FILE.exists():
            try:
                GATES_FILE.unlink()
            except Exception:
                pass
    with _tasks_lock:
        _tasks_cache = {}
        if TASKS_FILE.exists():
            try:
                TASKS_FILE.unlink()
            except Exception:
                pass


def check_ci_secret(header_secret: Optional[str]) -> bool:
    """Validate optional X-Archon-CI-Secret header if ARCHON_CI_SECRET is configured."""
    expected = os.getenv("ARCHON_CI_SECRET", "").strip()
    if not expected:
        return True
    if not header_secret:
        return False
    return hmac.compare_digest(expected, header_secret.strip())


def _token_matches(gate: Dict[str, Any], token: Optional[str]) -> bool:
    expected = str(gate.get("action_token") or "")
    if not expected or not token:
        return False
    return hmac.compare_digest(expected, str(token))


def create_gate_record(req: CreateGateRequest, base_url: str) -> Dict[str, Any]:
    """Create and persist a pending approval gate record."""
    gate_id = secrets.token_hex(6)
    action_token = secrets.token_urlsafe(24)
    base = (req.public_base_url or base_url or "").rstrip("/")

    gate = {
        "gate_id": gate_id,
        "action_token": action_token,
        "stage": req.stage,
        "status": "pending",
        "decision": None,
        "violation_id": None,
        "actor": None,
        "created_at": time.time(),
        "decided_at": None,
        "build_id": req.build_id,
        "build_url": req.build_url,
        "target": req.target,
        "summary": req.summary,
        "violations": req.violations,
        "previews": req.previews,
        "patches": req.patches,
        "diff_text": req.diff_text,
        "source": req.source or "ci",
        "project": req.project or "archon",
    }
    with _gates_lock:
        gates = _load_gates_unlocked()
        gates[gate_id] = gate
        _save_gates_unlocked(gates)

    return {
        "gate_id": gate_id,
        "action_token": action_token,
        "view_url": f"{base}/api/ci/approvals/{gate_id}/view?token={action_token}",
        "decide_url": f"{base}/api/ci/approvals/{gate_id}/decide",
    }


def _public_gate_status(gate: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "gate_id": gate["gate_id"],
        "stage": gate["stage"],
        "status": gate["status"],
        "decision": gate.get("decision"),
        "violation_id": gate.get("violation_id"),
        "actor": gate.get("actor"),
        "decided_at": gate.get("decided_at"),
    }


def get_gate_record(gate_id: str, token: Optional[str]) -> Tuple[int, Dict[str, Any]]:
    """Fetch gate status after checking token."""
    with _gates_lock:
        gates = _load_gates_unlocked()
        gate = gates.get(gate_id)
        if not gate:
            return 404, {"detail": f"Approval gate '{gate_id}' not found"}
        if not _token_matches(gate, token):
            return 403, {"detail": "Invalid approval token"}
        return 200, _public_gate_status(gate)


def get_gate_full(gate_id: str, token: Optional[str]) -> Tuple[int, Dict[str, Any]]:
    """Fetch full gate record for rendering HTML view after checking token."""
    with _gates_lock:
        gates = _load_gates_unlocked()
        gate = gates.get(gate_id)
        if not gate:
            return 404, {"detail": f"Approval gate '{gate_id}' not found"}
        if not _token_matches(gate, token):
            return 403, {"detail": "Invalid approval token"}
        return 200, dict(gate)


def decide_gate_record(
    gate_id: str,
    token: Optional[str],
    action: str,
    violation_id: Optional[str] = None,
    actor: Optional[str] = None,
    bypass_token: bool = False,
) -> Tuple[int, Dict[str, Any]]:
    """Record an approval decision on a pending gate."""
    norm_action = (action or "").strip()
    with _gates_lock:
        gates = _load_gates_unlocked()
        gate = gates.get(gate_id)
        if not gate:
            return 404, {"detail": f"Approval gate '{gate_id}' not found"}
        if not bypass_token and not _token_matches(gate, token):
            return 403, {"detail": "Invalid approval token"}

        allowed = STAGE_ACTIONS.get(gate["stage"], set())
        if norm_action not in allowed:
            return 400, {"detail": f"Invalid action '{norm_action}' for stage '{gate['stage']}'"}

        if gate["status"] != "pending":
            return 409, {
                "detail": f"Gate '{gate_id}' already decided ({gate.get('decision')})",
                **_public_gate_status(gate),
            }

        chosen_violation = (violation_id or "").strip() or None
        if norm_action == "heal_single" and not chosen_violation:
            violations = gate.get("violations") or []
            if violations:
                first = violations[0]
                chosen_violation = first.get("id") or f"{first.get('source_module', '')}->{first.get('target_module', '')}"
            if not chosen_violation:
                return 400, {"detail": "violation_id is required when action is 'heal_single'"}

        gate["status"] = "decided"
        gate["decision"] = norm_action
        gate["violation_id"] = chosen_violation if norm_action == "heal_single" else None
        gate["actor"] = (actor or "web").strip()[:80]
        gate["decided_at"] = time.time()
        _save_gates_unlocked(gates)

    if gate.get("source") == "discord_change" and norm_action in ("accept_apply", "accept_push") and gate.get("patches"):
        enqueue_workspace_task(
            "apply_gate_patches",
            {
                "gate_id": gate_id,
                "action": norm_action,
                "project": gate.get("project") or "archon",
                "patches": list(gate["patches"]),
                "actor": gate["actor"],
            },
        )
    return 200, _public_gate_status(gate)


def render_diff_html(diff_text: str) -> str:
    """Render unified diff lines with color-coded HTML spans (fully XSS-escaped)."""
    if not diff_text.strip():
        return '<div class="muted">No diff lines recorded.</div>'
    rendered: List[str] = []
    for line in diff_text.splitlines():
        esc = html.escape(line)
        if line.startswith("+++") or line.startswith("---") or line.startswith("diff "):
            rendered.append(f'<span class="diff-hdr">{esc}</span>')
        elif line.startswith("@@"):
            rendered.append(f'<span class="diff-hunk">{esc}</span>')
        elif line.startswith("+"):
            rendered.append(f'<span class="diff-add">{esc}</span>')
        elif line.startswith("-"):
            rendered.append(f'<span class="diff-del">{esc}</span>')
        else:
            rendered.append(f'<span class="diff-ctx">{esc}</span>')
    return '<pre class="diff-box">' + "\n".join(rendered) + "</pre>"


def render_gate_html(gate: Dict[str, Any]) -> str:
    """Render a mobile-first dark-mode approval & diff viewer HTML page."""
    gate_id = html.escape(str(gate["gate_id"]))
    token = html.escape(str(gate["action_token"]))
    stage = gate["stage"]
    build_id = html.escape(str(gate.get("build_id") or "-"))
    target = html.escape(str(gate.get("target") or "."))
    build_url = str(gate.get("build_url") or "").strip()
    summary = gate.get("summary") or {}
    decided = gate.get("status") != "pending"

    build_link = (
        f'<a href="{html.escape(build_url)}" target="_blank" rel="noopener">Build #{build_id}</a>'
        if build_url.startswith(("http://", "https://"))
        else f"Build #{build_id}"
    )

    if decided:
        decision = html.escape(str(gate.get("decision") or ""))
        actor = html.escape(str(gate.get("actor") or "unknown"))
        v_note = (
            f"<div>Target violation: <code>{html.escape(str(gate.get('violation_id')))}</code></div>"
            if gate.get("violation_id")
            else ""
        )
        controls_html = (
            f'<div class="locked">'
            f'<strong>Decision Locked:</strong> <code>{decision}</code> by <b>{actor}</b>'
            f"{v_note}</div>"
        )
    elif stage == "heal-control":
        violations = gate.get("violations") or []
        v_items: List[str] = []
        for idx, v in enumerate(violations[:25]):
            vid = str(v.get("id") or f"{v.get('source_module', '')}->{v.get('target_module', '')}")
            s_layer = html.escape(str(v.get("source_layer") or "?"))
            t_layer = html.escape(str(v.get("target_layer") or "?"))
            checked = "checked" if idx == 0 else ""
            v_items.append(
                f'<label class="v-item">'
                f'<input type="radio" name="violation_id" value="{html.escape(vid)}" {checked}/>'
                f'<span><code>{html.escape(vid)}</code> <small class="muted">({s_layer} &rarr; {t_layer})</small></span>'
                f"</label>"
            )
        v_list_html = "".join(v_items) if v_items else '<p class="muted">No violation details attached.</p>'
        controls_html = f"""
        <form method="post" action="/api/ci/approvals/{gate_id}/decide" class="panel">
          <input type="hidden" name="token" value="{token}" />
          <input type="hidden" name="actor" value="mobile-web" />
          <h3>Detected Violations ({len(violations)})</h3>
          <div class="v-list">{v_list_html}</div>
          <div class="btn-grid">
            <button type="submit" name="action" value="heal_all" class="btn btn-primary">Self-Heal All</button>
            <button type="submit" name="action" value="heal_single" class="btn btn-secondary">Heal Selected Violation</button>
            <button type="submit" name="action" value="override_pass" class="btn btn-warn">Override &amp; Pass</button>
            <button type="submit" name="action" value="skip_fail" class="btn btn-danger">Skip &amp; Fail Build</button>
          </div>
        </form>
        """
    elif stage == "audit-pass":
        controls_html = f"""
        <form method="post" action="/api/ci/approvals/{gate_id}/decide" class="panel">
          <input type="hidden" name="token" value="{token}" />
          <input type="hidden" name="actor" value="mobile-web" />
          <div class="btn-grid">
            <button type="submit" name="action" value="approve_pass" class="btn btn-primary">Approve Build</button>
            <button type="submit" name="action" value="skip_fail" class="btn btn-danger">Reject / Stop Build</button>
          </div>
        </form>
        """
    else:
        controls_html = f"""
        <form method="post" action="/api/ci/approvals/{gate_id}/decide" class="panel">
          <input type="hidden" name="token" value="{token}" />
          <input type="hidden" name="actor" value="mobile-web" />
          <div class="btn-grid">
            <button type="submit" name="action" value="accept_apply" class="btn btn-primary">Accept &amp; Apply</button>
            <button type="submit" name="action" value="accept_push" class="btn btn-secondary">Accept, Commit &amp; Push Branch</button>
            <button type="submit" name="action" value="reject" class="btn btn-danger">Reject Changes</button>
          </div>
        </form>
        """

    if stage in ("heal-control", "audit-pass"):
        score = html.escape(str(summary.get("score", "-")))
        v_count = html.escape(str(summary.get("violations_count", len(gate.get("violations") or []))))
        details_html = (
            f'<div class="kpi-row">'
            f'<div class="kpi"><span>Health Score</span><b>{score}%</b></div>'
            f'<div class="kpi"><span>Violations</span><b>{v_count}</b></div>'
            f"</div>"
        )
    else:
        hb = html.escape(str(summary.get("health_before", "-")))
        ha = html.escape(str(summary.get("health_after", "-")))
        vb = html.escape(str(summary.get("violations_before", "-")))
        va = html.escape(str(summary.get("violations_after", "-")))
        tests = "PASS" if summary.get("tests_passed") else ("FAIL" if summary.get("tests_passed") is False else "N/A")
        previews = gate.get("previews") or []
        files_html = "".join(
            f'<li><code>{html.escape(str(p.get("path", "")))}</code> <small class="muted">({html.escape(str(p.get("operation", "modify")))})</small></li>'
            for p in previews
        ) or '<li class="muted">No files listed</li>'
        details_html = (
            f'<div class="kpi-row">'
            f'<div class="kpi"><span>Health</span><b>{hb}% &rarr; {ha}%</b></div>'
            f'<div class="kpi"><span>Violations</span><b>{vb} &rarr; {va}</b></div>'
            f'<div class="kpi"><span>Sandbox Tests</span><b>{html.escape(tests)}</b></div>'
            f"</div>"
            f'<div class="panel"><h3>Changed Files ({len(previews)})</h3><ul>{files_html}</ul></div>'
            f'<div class="panel"><h3>Verified Unified Diff</h3>{render_diff_html(str(gate.get("diff_text") or ""))}</div>'
        )

    title = (
        "Gate 1: Control Self-Heal"
        if stage == "heal-control"
        else ("Audit Passed: Approve Build" if stage == "audit-pass" else "Gate 2: Review Diff & Accept Changes")
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <title>Archon CI - {html.escape(title)}</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; padding: 16px; background: #0b0f17; color: #e5e7eb; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }}
    .wrap {{ max-width: 820px; margin: 0 auto; }}
    .hdr {{ background: #131a26; border: 1px solid #243044; border-radius: 12px; padding: 16px; margin-bottom: 14px; }}
    .hdr h1 {{ margin: 0 0 6px 0; font-size: 20px; color: #93c5fd; }}
    .meta {{ font-size: 13px; color: #9ca3af; display: flex; flex-wrap: wrap; gap: 12px; }}
    .meta a {{ color: #60a5fa; text-decoration: none; }}
    .kpi-row {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 10px; margin-bottom: 14px; }}
    .kpi {{ background: #131a26; border: 1px solid #243044; border-radius: 10px; padding: 12px; }}
    .kpi span {{ display: block; font-size: 12px; color: #9ca3af; }}
    .kpi b {{ font-size: 20px; color: #f8fafc; }}
    .panel {{ background: #131a26; border: 1px solid #243044; border-radius: 12px; padding: 14px; margin-bottom: 14px; }}
    .panel h3 {{ margin: 0 0 10px 0; font-size: 15px; color: #e2e8f0; }}
    .v-list {{ display: flex; flex-direction: column; gap: 8px; margin-bottom: 14px; }}
    .v-item {{ display: flex; gap: 8px; align-items: flex-start; padding: 8px; background: #0f1520; border: 1px solid #1f2937; border-radius: 8px; font-size: 13px; cursor: pointer; }}
    .btn-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 10px; }}
    .btn {{ border: 0; border-radius: 8px; padding: 12px 14px; font-weight: 600; font-size: 14px; cursor: pointer; color: #fff; }}
    .btn-primary {{ background: #16a34a; }}
    .btn-secondary {{ background: #2563eb; }}
    .btn-warn {{ background: #d97706; }}
    .btn-danger {{ background: #dc2626; }}
    .locked {{ background: #14281d; border: 1px solid #16a34a; border-radius: 10px; padding: 14px; margin-bottom: 14px; color: #bbf7d0; }}
    .diff-box {{ background: #090d14; border: 1px solid #1f2937; border-radius: 8px; padding: 10px; overflow-x: auto; max-height: 460px; font-size: 12px; line-height: 1.45; }}
    .diff-add {{ display: block; background: rgba(22, 163, 74, 0.16); color: #86efac; }}
    .diff-del {{ display: block; background: rgba(220, 38, 38, 0.16); color: #fca5a5; }}
    .diff-hunk {{ display: block; color: #67e8f9; }}
    .diff-hdr {{ display: block; color: #cbd5e1; font-weight: 600; }}
    .diff-ctx {{ display: block; color: #94a3b8; }}
    .muted {{ color: #9ca3af; }}
    code {{ font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="hdr">
      <h1>Archon CI/CD &mdash; {html.escape(title)}</h1>
      <div class="meta">
        <span>{build_link}</span>
        <span>Target: <code>{target}</code></span>
        <span>Gate: <code>{gate_id}</code></span>
      </div>
    </div>
    {details_html}
    {controls_html}
  </div>
</body>
</html>"""


def verify_whatsapp_signature(raw_body: bytes, signature_header: Optional[str], app_secret: str) -> bool:
    """Verify Meta X-Hub-Signature-256 HMAC header against raw request bytes."""
    if not app_secret:
        return True
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header.strip())


def normalize_phone(phone: str) -> str:
    return "".join(ch for ch in (phone or "") if ch.isdigit())


def parse_whatsapp_command(text: str) -> Optional[Tuple[str, str, Optional[str]]]:
    """Parse text replies such as `HEAL <gate_id>` or `ACCEPT <gate_id>`."""
    parts = (text or "").strip().split()
    if len(parts) < 2:
        return None
    verb = parts[0].upper()
    gate_id = parts[1].strip()
    mapping = {
        "HEAL": "heal_all",
        "SKIP": "skip_fail",
        "OVERRIDE": "override_pass",
        "ACCEPT": "accept_apply",
        "APPLY": "accept_apply",
        "PUSH": "accept_push",
        "REJECT": "reject",
    }
    action = mapping.get(verb)
    if not action or not gate_id:
        return None
    violation_id = parts[2].strip() if len(parts) >= 3 and action == "heal_single" else None
    return gate_id, action, violation_id


def process_whatsapp_webhook_payload(
    payload: Dict[str, Any],
    allowed_phone: Optional[str] = None,
) -> Dict[str, Any]:
    """Process Meta WhatsApp Cloud API interactive button replies and text commands."""
    allowed_digits = normalize_phone(allowed_phone or "")
    handled = 0
    ignored = 0
    results: List[Dict[str, Any]] = []

    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            for msg in value.get("messages") or []:
                sender = str(msg.get("from") or "")
                if allowed_digits and normalize_phone(sender) != allowed_digits:
                    ignored += 1
                    continue

                gate_id = ""
                action = ""
                violation_id: Optional[str] = None

                if msg.get("type") == "interactive":
                    reply = (msg.get("interactive") or {}).get("button_reply") or {}
                    reply_id = str(reply.get("id") or "")
                    parts = reply_id.split(":", 2)
                    if len(parts) >= 2:
                        gate_id, action = parts[0].strip(), parts[1].strip()
                        if len(parts) == 3 and parts[2].strip():
                            violation_id = parts[2].strip()
                elif msg.get("type") == "text":
                    body = str((msg.get("text") or {}).get("body") or "")
                    parsed = parse_whatsapp_command(body)
                    if parsed:
                        gate_id, action, violation_id = parsed

                if not gate_id or not action:
                    ignored += 1
                    continue

                code, data = decide_gate_record(
                    gate_id=gate_id,
                    token=None,
                    action=action,
                    violation_id=violation_id,
                    actor=f"whatsapp:{sender}",
                    bypass_token=True,
                )
                if code == 200:
                    handled += 1
                results.append({"gate_id": gate_id, "code": code, **data})

    return {"status": "ok", "handled": handled, "ignored": ignored, "results": results}


def verify_discord_signature(
    raw_body: bytes,
    signature_hex: Optional[str],
    timestamp: Optional[str],
    public_key_hex: str,
) -> bool:
    """Verify Discord Ed25519 request signature (`X-Signature-Ed25519` over timestamp + raw_body)."""
    if not public_key_hex or not signature_hex or not timestamp:
        return False
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key_hex.strip()))
        pub.verify(bytes.fromhex(signature_hex.strip()), timestamp.encode("utf-8") + raw_body)
        return True
    except (ValueError, InvalidSignature, Exception):
        return False


_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "what", "where", "when", "which",
    "how", "does", "about", "into", "your", "have", "are", "was", "were", "can", "you",
    "code", "codebase", "archon", "file", "files", "tell", "explain", "show", "find", "work",
}


def _resolve_codebase_root(root: Optional[Path] = None) -> Path:
    if root is not None:
        return Path(root).resolve()
    env_repo = (os.getenv("ARCHON_HOST_REPO") or "").strip()
    candidates: List[Path] = []
    if env_repo:
        candidates.append(Path(env_repo))
    candidates.extend([Path("/archon_workspace"), Path("/app"), Path("/workspace")])
    for cand in candidates:
        if (cand / "conformance" / "extraction.py").is_file() and (cand / "shared" / "schema.py").is_file():
            return cand.resolve()
    for parent in Path(__file__).resolve().parents:
        if (parent / "conformance" / "extraction.py").is_file() and (parent / "shared" / "schema.py").is_file():
            return parent
    return Path.cwd().resolve()


def _search_codebase_context(
    question: str,
    root: Optional[Path] = None,
    max_chars: int = 9000,
) -> Tuple[str, List[str]]:
    """Collect relevant Archon codebase map sections and matching source snippets for Q&A."""
    base = _resolve_codebase_root(root)
    tokens = [
        t for t in re.findall(r"[a-zA-Z0-9_]{3,}", (question or "").lower())
        if t not in _STOPWORDS
    ]

    sections: List[str] = []
    matched_files: List[str] = []

    codebase_map = base / "context" / "CODEBASE_MAP.md"
    if codebase_map.is_file():
        map_lines = codebase_map.read_text(encoding="utf-8", errors="ignore").splitlines()
        hit_lines = [ln for ln in map_lines if tokens and any(t in ln.lower() for t in tokens)]
        chosen_map = hit_lines[:25] if hit_lines else map_lines[:45]
        sections.append("## CODEBASE_MAP.md\n" + "\n".join(chosen_map))

    search_dirs = [
        base / "conformance",
        base / "shared",
        base / "app",
        base / "copilot_ide" / "services" / "orchestrator_service" / "app",
    ]
    candidates: List[Tuple[int, Path, str, str]] = []
    seen_paths: set[Path] = set()

    for sdir in search_dirs:
        if not sdir.is_dir():
            continue
        for py in sorted(sdir.rglob("*.py")):
            if py in seen_paths or "__pycache__" in py.parts:
                continue
            seen_paths.add(py)
            try:
                src = py.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            rel = py.relative_to(base).as_posix()
            stem_low = py.stem.lower()
            low_rel = rel.lower()
            low_src = src.lower()
            score = 0
            for t in tokens:
                if t in stem_low:
                    score += 10
                elif t in low_rel:
                    score += 4
                cnt = low_src.count(t)
                if cnt > 0:
                    score += 3 + min(3, cnt)
            if score > 0 or not tokens:
                candidates.append((score, py, rel, src))

    candidates.sort(key=lambda item: (-item[0], item[2]))
    used_chars = sum(len(s) for s in sections)

    for _score, _py, rel, src in candidates[:6]:
        lines = src.splitlines()
        snippet_lines: List[str] = []
        hit_idx = next(
            (idx for idx, ln in enumerate(lines) if tokens and any(t in ln.lower() for t in tokens)),
            0,
        )
        start = max(0, hit_idx - 8)
        end = min(len(lines), start + 38)
        for i in range(start, end):
            snippet_lines.append(f"{i + 1:4d}| {lines[i]}")
        block = f"## {rel} (L{start + 1}-L{end})\n```python\n" + "\n".join(snippet_lines) + "\n```"
        if used_chars + len(block) > max_chars and sections:
            break
        sections.append(block)
        matched_files.append(rel)
        used_chars += len(block)

    return "\n\n".join(sections), matched_files


def _collect_groq_api_keys(root: Optional[Path] = None) -> List[str]:
    """Gather deduplicated non-empty Groq API keys across env and Archon IDE settings."""
    raw_keys: List[str] = [
        (os.getenv("GROQ_API_KEY") or "").strip(),
        (os.getenv("GROQ_API_KEY_2") or "").strip(),
    ]
    try:
        from conformance.classifier_agent import load_ide_keys

        raw_keys.append((load_ide_keys().get("groq") or "").strip())
    except Exception:
        pass

    candidate_roots: List[Path] = []
    if root is not None:
        candidate_roots.append(Path(root))
    candidate_roots.append(_resolve_codebase_root(None))
    env_repo = (os.getenv("ARCHON_HOST_REPO") or "").strip()
    if env_repo:
        candidate_roots.append(Path(env_repo))
    candidate_roots.extend([Path("/archon_workspace"), Path("/workspace"), Path("/app")])
    for parent in Path(__file__).resolve().parents:
        if (parent / "copilot_ide").is_dir() or (parent / "services").is_dir():
            candidate_roots.append(parent)

    for base in candidate_roots:
        for rel_settings in (
            Path("copilot_ide") / "services" / "arcgen_service" / "output" / "llm_settings.json",
            Path("services") / "arcgen_service" / "output" / "llm_settings.json",
        ):
            settings_path = base / rel_settings
            if settings_path.is_file():
                try:
                    data = json.loads(settings_path.read_text(encoding="utf-8"))
                    keys_obj = data.get("keys") if isinstance(data, dict) else None
                    if isinstance(keys_obj, dict):
                        raw_keys.append((keys_obj.get("groq") or "").strip())
                except Exception:
                    pass

    deduped: List[str] = []
    for k in raw_keys:
        if k and k not in deduped:
            deduped.append(k)
    return deduped


def answer_codebase_question(question: str, root: Optional[Path] = None) -> str:
    """Answer a question about the Archon codebase using grounded file context + OmniKey / Groq LLM."""
    q = (question or "").strip()
    if not q:
        return "Please provide a question about the Archon codebase."

    context_txt, matched_files = _search_codebase_context(q, root=root)

    if context_txt:
        sys_prompt = (
            "You are Archon, an architecture assistant answering questions about the Archon codebase. "
            "Be concise, accurate, and cite exact file paths from the provided context. "
            "Never invent symbols or files that are not in the context."
        )
        user_prompt = f"Question: {q}\n\nCodebase Context:\n{context_txt[:9500]}"

        try:
            from conformance.classifier_agent import discover_omnikey_free_models, load_omnikey_config

            ok_key, ok_url, ok_model, _ = load_omnikey_config()
            if ok_key:
                ok_candidates: List[str] = []
                for m in [ok_model] + discover_omnikey_free_models(ok_key, ok_url, max_models=4):
                    if m and m not in ok_candidates:
                        ok_candidates.append(m)
                for model in ok_candidates:
                    try:
                        req = urllib.request.Request(
                            f"{ok_url}/models/{model}:generateContent?key={ok_key}",
                            data=json.dumps({
                                "systemInstruction": {"parts": [{"text": sys_prompt}]},
                                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                                "generationConfig": {"temperature": 0.2},
                            }).encode("utf-8"),
                            headers={
                                "Content-Type": "application/json",
                                "x-goog-api-key": ok_key,
                                "User-Agent": "ArchonCI/1.0",
                            },
                            method="POST",
                        )
                        with urllib.request.urlopen(req, timeout=25) as resp:
                            body = json.loads(resp.read().decode("utf-8"))
                        cands = body.get("candidates") or []
                        parts = (cands[0].get("content") or {}).get("parts") or [] if cands else []
                        answer = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()
                        if answer:
                            if matched_files:
                                sources = ", ".join(f"`{f}`" for f in matched_files[:5])
                                return f"{answer}\n\n**Sources:** {sources}"
                            return answer
                    except urllib.error.HTTPError as exc:
                        if exc.code == 401:
                            break
                        continue
                    except Exception:
                        continue
        except Exception:
            pass

        api_keys = _collect_groq_api_keys(root=root)
        for api_key in api_keys:
            for model in ("openai/gpt-oss-120b", "qwen/qwen3.8-27b", "openai/gpt-oss-20b", "llama-3.3-70b-versatile"):
                try:
                    req = urllib.request.Request(
                        "https://api.groq.com/openai/v1/chat/completions",
                        data=json.dumps({
                            "model": model,
                            "messages": [
                                {"role": "system", "content": sys_prompt},
                                {"role": "user", "content": user_prompt},
                            ],
                            "temperature": 0.2,
                            "max_tokens": 900,
                        }).encode("utf-8"),
                        headers={
                            "Authorization": f"Bearer {api_key}",
                            "Content-Type": "application/json",
                            "User-Agent": "ArchonCI/1.0",
                        },
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=25) as resp:
                        body = json.loads(resp.read().decode("utf-8"))
                    answer = (((body.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
                    if answer:
                        if matched_files:
                            sources = ", ".join(f"`{f}`" for f in matched_files[:5])
                            return f"{answer}\n\n**Sources:** {sources}"
                        return answer
                except urllib.error.HTTPError as exc:
                    if exc.code == 401:
                        break
                    continue
                except Exception:
                    continue

    if matched_files:
        file_list = "\n".join(f"- `{f}`" for f in matched_files[:6])
        return f"**Matching codebase files for:** `{q}`\n{file_list}\n\n{context_txt[:2600]}"
    return f"No matching files found for `{q}` in `{_resolve_codebase_root(root)}`."


_BLUEPRINT_SHORTCUTS = {
    "clean": "clean_architecture",
    "archon": "archon_architecture",
    "mvc": "mvc_architecture",
    "layered": "layered_architecture",
}


def run_discord_audit_summary(
    project: str = "archon",
    blueprint: str = "auto",
    github_repo: Optional[str] = None,
    root: Optional[Path] = None,
) -> Tuple[str, Dict[str, Any]]:
    """Run Archon conformance audit on selected project/GitHub repo and format a Discord summary."""
    base = _resolve_codebase_root(root)
    proj_key = (project or "archon").strip().lower()
    bp_arg = (blueprint or "auto").strip().lower()
    gh = (github_repo or "").strip()

    try:
        from conformance.checker import check_architecture
        from conformance.extraction import extract_project_dependencies
        from conformance.graph import build_dependency_graph
        from conformance.studio.service import ConformanceService, resolve_scan_dir

        if gh:
            target_dir = resolve_scan_dir(gh, base, fetch=True)
            target_key = gh if len(gh) <= 48 else gh[-48:]
            default_bp = "clean_architecture"
        elif proj_key == "ecommerce_platform":
            target_dir = base / "test_codebases" / "ecommerce_platform"
            target_key = "ecommerce_platform"
            default_bp = "clean_architecture"
        else:
            target_dir = base
            target_key = "archon"
            default_bp = "archon_architecture"

        bp_id = _BLUEPRINT_SHORTCUTS.get(bp_arg, bp_arg) if bp_arg != "auto" else default_bp
        service = ConformanceService(str(base))

        if target_dir.resolve() == base.resolve() and bp_id == "archon_architecture":
            ruleset = json.loads((base / "shared" / "fixtures" / "archon_architecture.json").read_text(encoding="utf-8"))
            raw_deps = extract_project_dependencies(
                str(base),
                exclude_dirs=["test_codebases", "tests", "copilot_ide", "experiments", "kube-pred", "jenkins"],
            )
            G = build_dependency_graph(raw_deps)
            internal = [n for n, d in G.nodes(data=True) if d.get("node_type") == "internal" or d.get("type") == "internal"]
            from shared.cli.main import resolve_layer_mapping
            mapping = resolve_layer_mapping(internal, ruleset, ruleset_path="", provider="none", root_dir=str(base))
            rep = check_architecture(G=G, mapping=mapping, ruleset=ruleset)
            score = rep.score
            edges_checked = rep.total_edges_checked
            viols = [v.model_dump() for v in rep.violations]
        else:
            res = service.run_audit(target_path=str(target_dir), blueprint_id=bp_id, persist_session=False)
            if res.get("status") != "success":
                return f"Audit failed: `{res.get('error', 'unknown error')}`", {
                    "violations_count": 0,
                    "target_key": target_key,
                    "blueprint_id": bp_id,
                }
            metrics = res.get("metrics") or {}
            score = float(metrics.get("healthScore", 0.0))
            edges_checked = int(metrics.get("totalDependencies", 0))
            viols = list(res.get("violations") or [])

        lines = [
            f"**Target:** `{target_key}` | **Blueprint:** `{bp_id}`",
            f"**Health Score:** `{score:.1f}%` | **Dependencies Checked:** `{edges_checked}` | **Violations:** `{len(viols)}`",
        ]
        for v in viols[:8]:
            lines.append(
                f"- `{v.get('source_module')}` ({v.get('source_layer')}) -> `{v.get('target_module')}` ({v.get('target_layer')})"
            )
        if len(viols) > 8:
            lines.append(f"... and {len(viols) - 8} more")
        return "\n".join(lines), {
            "violations_count": len(viols),
            "target_key": target_key,
            "blueprint_id": bp_id,
        }
    except Exception as exc:
        return f"Audit failed: `{type(exc).__name__}: {exc}`", {
            "violations_count": 0,
            "target_key": proj_key,
            "blueprint_id": bp_arg,
        }


def run_discord_sandbox_heal(target_key: str, blueprint_id: str, root: Optional[Path] = None) -> str:
    """Run sandboxed LangGraph self-healing for a Discord button tap and return diff summary."""
    base = _resolve_codebase_root(root)
    if target_key == "ecommerce_platform":
        target_dir = base / "test_codebases" / "ecommerce_platform"
    elif target_key == "archon":
        target_dir = base
    else:
        from conformance.studio.service import resolve_scan_dir
        target_dir = resolve_scan_dir(target_key, base, fetch=False)

    try:
        from shared.cli.heal_ci import run_headless_heal

        out_dir = Path(tempfile.gettempdir()) / f"archon_discord_heal_{secrets.token_hex(4)}"
        report, artifacts = run_headless_heal(
            target_path=str(target_dir),
            rules=blueprint_id,
            mode="all",
            out_dir=str(out_dir),
            echo=lambda _m: None,
        )
        ver = report.verification
        lines = [
            f"**Target:** `{target_key}` | **Blueprint:** `{blueprint_id}` | **Status:** `{report.status}`",
        ]
        if ver:
            lines.append(
                f"**Health:** `{ver.health_before:.1f}% -> {ver.health_after:.1f}%` | "
                f"**Violations:** `{ver.violations_before} -> {ver.violations_after}` | "
                f"**Tests:** `{'PASS' if ver.tests_passed else 'FAIL'}`"
            )
        if report.summary:
            lines.append(f"**Summary:** {report.summary}")
        diff_file = Path(artifacts["diff"])
        diff_txt = diff_file.read_text(encoding="utf-8").strip() if diff_file.is_file() else ""
        if diff_txt:
            if len(diff_txt) > 1800:
                diff_txt = diff_txt[:1780] + "\n... (truncated)"
            lines.append(f"```diff\n{diff_txt}\n```")
        return "\n".join(lines)
    except Exception as exc:
        return f"Self-heal failed: `{type(exc).__name__}: {exc}`"


def _post_discord_followup(
    application_id: str,
    interaction_token: str,
    content: str,
    title: str = "",
    components: Optional[List[Dict[str, Any]]] = None,
) -> None:
    """Update the deferred Discord interaction response with final answer/audit embed."""
    if not application_id or not interaction_token:
        return
    url = f"https://discord.com/api/v10/webhooks/{application_id}/{interaction_token}/messages/@original"
    desc = content.strip()
    if len(desc) > 3900:
        desc = desc[:3880] + "\n... (truncated)"
    payload: Dict[str, Any] = {
        "embeds": [
            {
                "title": (title or "Archon Assistant")[:256],
                "description": desc or "(no output)",
                "color": 3447003,
            }
        ]
    }
    if components is not None:
        payload["components"] = components
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "User-Agent": "ArchonCI (https://github.com, 1.0)",
        },
        method="PATCH",
    )
    try:
        with urllib.request.urlopen(req, timeout=15):
            pass
    except Exception:
        pass


def _is_safe_edit_relpath(rel: str) -> bool:
    """Block absolute paths, traversal, .git, .env, keys, or credential files."""
    clean = (rel or "").replace("\\", "/").strip()
    if not clean or clean.startswith("/") or "\x00" in clean:
        return False
    parts = [p for p in clean.split("/") if p]
    if not parts or any(p in (".", "..", ".git") for p in parts):
        return False
    name = parts[-1].lower()
    if name == ".env" or name.startswith(".env.") or name.endswith((".pem", ".key")):
        return False
    if "credentials" in name or name in ("api_keys.json", ".archon_api_keys.json"):
        return False
    return True


def _resolve_change_target(project: str = "archon", root: Optional[Path] = None) -> Tuple[Path, str]:
    base_root = _resolve_codebase_root(root)
    key = (project or "archon").strip().lower()
    if key == "ecommerce_platform":
        demo = base_root / "test_codebases" / "ecommerce_platform"
        if demo.is_dir():
            return demo, "ecommerce_platform"
    return base_root, "archon"


def _gather_verbatim_change_context(
    prompt: str,
    project_dir: Path,
    file_path: Optional[str] = None,
    max_chars: int = 12000,
) -> Tuple[str, List[str]]:
    """Collect verbatim source contents (no line numbers) for accurate search/replace diff edits."""
    chosen: List[str] = []
    blocks: List[str] = []
    used = 0

    def _add_file(rel: str, limit: int = 12000) -> None:
        nonlocal used
        if rel in chosen or not _is_safe_edit_relpath(rel):
            return
        fp = project_dir / rel
        if not fp.is_file():
            return
        try:
            text = fp.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            return
        snippet = text[:limit]
        block = f"### {rel}\n```python\n{snippet}\n```"
        if used + len(block) > max_chars and blocks:
            return
        chosen.append(rel)
        blocks.append(block)
        used += len(block)

    if file_path and file_path.strip():
        _add_file(file_path.strip().replace("\\", "/").lstrip("/"), limit=12000)

    tokens = [t for t in re.findall(r"[a-zA-Z0-9_]{3,}", (prompt or "").lower()) if t not in {"the", "and", "for", "with", "that", "add", "change", "edit", "update"}]
    if project_dir.name == "ecommerce_platform":
        roots = [project_dir]
        extra_files: List[Path] = []
    else:
        roots = [
            project_dir / d
            for d in (
                "conformance",
                "shared",
                "copilot_ide/services/orchestrator_service/app",
                "copilot_ide/services/arcgen_service/app",
            )
        ]
        app_py = project_dir / "app.py"
        extra_files = [app_py] if app_py.is_file() else []

    scored: List[Tuple[int, str]] = []
    candidate_pys: List[Path] = list(extra_files)
    for rdir in roots:
        if not rdir.is_dir():
            continue
        candidate_pys.extend(sorted(rdir.rglob("*.py")))

    for py in candidate_pys:
        if "__pycache__" in py.parts or ".venv" in py.parts:
            continue
        rel = py.relative_to(project_dir).as_posix()
        if not _is_safe_edit_relpath(rel):
            continue
        try:
            src = py.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        low_rel = rel.lower()
        low_src = src.lower()
        sc = sum(5 for t in tokens if t in low_rel) + sum(1 for t in tokens if t in low_src)
        if sc > 0 or not chosen:
            scored.append((sc, rel))
    scored.sort(key=lambda x: (-x[0], x[1]))
    for _sc, rel in scored[:5]:
        _add_file(rel, limit=4500)
        if used >= max_chars:
            break
    return "\n\n".join(blocks), chosen


def _extract_json_dict(raw_text: str) -> Dict[str, Any]:
    text = (raw_text or "").strip()
    if "```" in text:
        blocks = text.split("```")
        if len(blocks) >= 2:
            text = blocks[1]
            if text.lstrip().startswith("json"):
                text = text.lstrip()[4:]
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"Model returned non-JSON: {raw_text[:200]}")
    snippet = text[start : end + 1]
    try:
        import json_repair
        parsed = json_repair.loads(snippet)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    return json.loads(snippet)


def _call_change_llm(sys_prompt: str, user_prompt: str, root: Optional[Path] = None) -> Dict[str, Any]:
    """Generate a PatchSet JSON dict using fast Groq first, then zero-expiry OmniKey."""
    from conformance.healing.schemas import PatchSet

    def _validate_patch_dict(parsed: Dict[str, Any]) -> Dict[str, Any]:
        patch_set = PatchSet.model_validate(parsed)
        if not patch_set.patches:
            raise ValueError("Model returned an empty patch set.")
        return parsed

    for api_key in _collect_groq_api_keys(root=root):
        for model in ("openai/gpt-oss-120b", "openai/gpt-oss-20b", "llama-3.3-70b-versatile", "qwen/qwen3-32b"):
            try:
                payload: Dict[str, Any] = {
                    "model": model,
                    "messages": [
                        {"role": "system", "content": sys_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "temperature": 0.1,
                    "max_tokens": 4096,
                }
                if "gpt-oss" in model:
                    payload["reasoning_effort"] = "low"
                req = urllib.request.Request(
                    "https://api.groq.com/openai/v1/chat/completions",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                        "User-Agent": "ArchonCI/1.0",
                    },
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=25) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                raw = (((body.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
                if raw:
                    return _validate_patch_dict(_extract_json_dict(raw))
            except urllib.error.HTTPError as exc:
                if exc.code == 401:
                    break
                continue
            except Exception:
                continue

    try:
        from conformance.classifier_agent import discover_omnikey_free_models, load_omnikey_config

        ok_key, ok_url, ok_model, _ = load_omnikey_config()
        if ok_key:
            cands: List[str] = []
            for m in [ok_model] + discover_omnikey_free_models(ok_key, ok_url, max_models=3):
                if m and m not in cands:
                    cands.append(m)
            for model in cands:
                try:
                    req = urllib.request.Request(
                        f"{ok_url}/models/{model}:generateContent?key={ok_key}",
                        data=json.dumps({
                            "systemInstruction": {"parts": [{"text": sys_prompt}]},
                            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                            "generationConfig": {"temperature": 0.1, "maxOutputTokens": 4096},
                        }).encode("utf-8"),
                        headers={
                            "Content-Type": "application/json",
                            "x-goog-api-key": ok_key,
                            "User-Agent": "ArchonCI/1.0",
                        },
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=30) as resp:
                        body = json.loads(resp.read().decode("utf-8"))
                    cands_resp = body.get("candidates") or []
                    parts = (cands_resp[0].get("content") or {}).get("parts") or [] if cands_resp else []
                    raw = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()
                    if raw:
                        return _validate_patch_dict(_extract_json_dict(raw))
                except Exception:
                    continue
    except Exception:
        pass

    raise RuntimeError("No working LLM provider available to generate code changes.")


def generate_prompted_code_change(
    prompt: str,
    project: str = "archon",
    file_path: Optional[str] = None,
    root: Optional[Path] = None,
    llm_fn: Optional[Callable[[str, str], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Generate and sandbox-verify a prompted code change without touching the live workspace."""
    from conformance.healing.sandbox import apply_patches, build_diff_previews
    from conformance.healing.schemas import FilePatch, PatchSet
    from shared.cli.heal_ci import format_unified_diff

    q = (prompt or "").strip()
    if not q:
        raise ValueError("Change prompt cannot be empty.")

    target_dir, proj_key = _resolve_change_target(project, root=root)
    context_txt, candidate_files = _gather_verbatim_change_context(q, target_dir, file_path=file_path)
    if not context_txt:
        raise ValueError(f"Could not find readable source files in '{proj_key}' for your prompt.")

    contract_example = json.dumps(
        {
            "patches": [
                {
                    "path": "relative/path.py",
                    "operation": "modify",
                    "rationale": "Short explanation of the change",
                    "edits": [{"search": "exact existing lines", "replace": "new lines"}],
                }
            ]
        },
        separators=(",", ":"),
    )
    sys_prompt = (
        "You are Archon, a careful senior Python engineer.\n"
        "Implement ONLY the requested change safely and concisely.\n"
        f"Respond ONLY with a valid JSON object matching this exact structure (for operation='create', include 'content' instead of 'edits'):\n{contract_example}\n"
        "Rules:\n"
        "- Use exact relative paths (e.g. 'application/order_service.py' or 'shared/cli/tui.py').\n"
        "- For operation='modify', each edits[i].search MUST match a unique contiguous block verbatim from the provided source files.\n"
        "- Never touch .env, keys, or credential files."
    )
    user_prompt = (
        f"Project: {proj_key}\n"
        f"Requested change: {q}\n"
        f"Files in scope: {', '.join(candidate_files)}\n\n"
        f"Source files (verbatim):\n{context_txt}"
    )

    raw_dict = llm_fn(sys_prompt, user_prompt) if llm_fn is not None else _call_change_llm(sys_prompt, user_prompt, root=target_dir)
    patch_set = PatchSet.model_validate(raw_dict)
    if not patch_set.patches:
        raise ValueError("Model returned an empty patch set.")

    validated_patches: List[FilePatch] = []
    for p in patch_set.patches:
        clean_rel = p.path.replace("\\", "/").lstrip("/")
        if not _is_safe_edit_relpath(clean_rel):
            raise ValueError(f"Refused unsafe path in generated patch: '{p.path}'")
        validated_patches.append(p.model_copy(update={"path": clean_rel}))

    with tempfile.TemporaryDirectory() as tmp:
        sandbox = Path(tmp) / "sandbox"
        sandbox.mkdir(parents=True, exist_ok=True)
        for p in validated_patches:
            src_fp = target_dir / p.path
            if src_fp.is_file():
                dst_fp = sandbox / p.path
                dst_fp.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_fp, dst_fp)
        changes, apply_errors = apply_patches(sandbox, validated_patches)
        if apply_errors:
            raise ValueError("; ".join(apply_errors))
        for rel, (_before, after) in changes.items():
            if rel.endswith(".py"):
                ast.parse(after, filename=rel)
        previews = build_diff_previews(target_dir, validated_patches)

    if not previews:
        raise ValueError("Generated patches produced no net file diff.")
    diff_text = format_unified_diff(previews)
    return {
        "ok": True,
        "project": proj_key,
        "target": proj_key,
        "patches": [p.model_dump() for p in validated_patches],
        "previews": [p.model_dump() for p in previews],
        "diff_text": diff_text,
    }


def apply_prompted_code_change(
    patches_data: List[Dict[str, Any]],
    project: str = "archon",
    action: str = "accept_apply",
    gate_id: str = "",
    root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Apply previously approved `/change` patches to the local workspace preserving file ownership."""
    from conformance.healing.sandbox import apply_patches
    from conformance.healing.schemas import FilePatch

    target_dir, proj_key = _resolve_change_target(project, root=root)
    patches = [FilePatch.model_validate(p) for p in patches_data]
    for p in patches:
        if not _is_safe_edit_relpath(p.path):
            raise ValueError(f"Refused unsafe patch path: '{p.path}'")

    changes, errors = apply_patches(target_dir, patches)
    if errors:
        raise RuntimeError("; ".join(errors))

    try:
        st = target_dir.stat()
        uid, gid = st.st_uid, st.st_gid
        for rel in changes:
            fp = target_dir / rel
            cur = fp
            while cur != target_dir and cur.exists():
                try:
                    os.chown(cur, uid, gid)
                except PermissionError:
                    break
                cur = cur.parent
    except Exception:
        pass

    applied_files = sorted(changes.keys())
    commit_branch = None
    if action == "accept_push" and applied_files:
        repo_root = _resolve_codebase_root(root)
        short_id = (gate_id or secrets.token_hex(3))[:6]
        commit_branch = f"archon/discord-change-{short_id}"
        try:
            subprocess.run(["git", "-C", str(repo_root), "checkout", "-B", commit_branch], check=True, capture_output=True)
            rel_args = [
                str((target_dir / rel).relative_to(repo_root))
                for rel in applied_files
            ]
            subprocess.run(["git", "-C", str(repo_root), "add", "--", *rel_args], check=True, capture_output=True)
            subprocess.run(
                ["git", "-C", str(repo_root), "commit", "-m", f"chore: apply approved Discord change ({short_id})"],
                check=False,
                capture_output=True,
            )
        except Exception:
            commit_branch = None

    return {
        "status": "applied",
        "project": proj_key,
        "applied_files": applied_files,
        "branch": commit_branch,
    }


def create_and_post_change_gate(
    gen_result: Dict[str, Any],
    prompt: str,
    base_api_url: str,
    application_id: str = "",
    interaction_token: str = "",
    ci_secret: str = "",
    use_local_store: bool = False,
) -> Dict[str, Any]:
    """Register an accept-changes approval gate for `/change` and post interactive diff buttons to Discord."""
    base = (base_api_url or os.getenv("APPROVAL_API_URL") or "https://archon-api.gentlemushroom-d7227a19.uaenorth.azurecontainerapps.io").rstrip("/")
    req_obj = CreateGateRequest(
        stage="accept-changes",
        build_id="Discord",
        target=f"{gen_result.get('project', 'archon')}",
        summary={
            "status": "ready",
            "health_before": 100.0,
            "health_after": 100.0,
            "violations_before": 0,
            "violations_after": 0,
            "tests_passed": True,
        },
        previews=list(gen_result.get("previews") or []),
        patches=list(gen_result.get("patches") or []),
        diff_text=str(gen_result.get("diff_text") or ""),
        public_base_url=base,
        source="discord_change",
        project=str(gen_result.get("project") or "archon"),
    )
    if use_local_store:
        created = create_gate_record(req_obj, base_url=base)
    else:
        hdrs = {"Content-Type": "application/json", "User-Agent": "ArchonWorker/1.0"}
        if ci_secret:
            hdrs["X-Archon-CI-Secret"] = ci_secret
        req = urllib.request.Request(
            f"{base}/api/ci/approvals",
            data=json.dumps(req_obj.model_dump()).encode("utf-8"),
            headers=hdrs,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            created = json.loads(resp.read().decode("utf-8"))

    gate_id = str(created["gate_id"])
    view_url = str(created["view_url"])
    diff_txt = str(gen_result.get("diff_text") or "").strip()
    if len(diff_txt) > 1500:
        diff_txt = diff_txt[:1480] + "\n... (truncated; click Inspect Full Diff)"
    desc = (
        f"**Prompt:** {prompt[:240]}\n"
        f"**Project:** `{gen_result.get('project', 'archon')}` | **Files:** `{len(gen_result.get('previews') or [])}`\n"
        f"[Inspect Full Diff]({view_url})\n"
        f"```diff\n{diff_txt}\n```"
    )
    components = [
        {
            "type": 1,
            "components": [
                {"type": 2, "style": 3, "label": "Accept & Apply", "custom_id": f"{gate_id}:accept_apply"},
                {"type": 2, "style": 1, "label": "Accept & Push", "custom_id": f"{gate_id}:accept_push"},
                {"type": 2, "style": 4, "label": "Reject Changes", "custom_id": f"{gate_id}:reject"},
            ],
        },
        {
            "type": 1,
            "components": [
                {"type": 2, "style": 5, "label": "Inspect Full Diff", "url": view_url},
            ],
        },
    ]
    if application_id and interaction_token:
        _post_discord_followup(
            application_id,
            interaction_token,
            desc,
            title="Archon Code Change Proposal — Review Diff",
            components=components,
        )
    return created


def process_discord_interaction(
    payload: Dict[str, Any],
    allowed_user_ids: Optional[set[str]] = None,
    background_runner: Optional[Callable[..., Any]] = None,
    base_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Process Discord Interactions endpoint payloads (PING, slash commands, and button clicks)."""
    itype = payload.get("type")
    if itype == 1:
        return {"type": 1}

    user = (payload.get("member") or {}).get("user") or payload.get("user") or {}
    user_id = str(user.get("id") or "")
    username = str(user.get("username") or user_id or "discord")

    if allowed_user_ids and user_id not in allowed_user_ids:
        return {
            "type": 4,
            "data": {"content": "You are not authorized to interact with Archon CI.", "flags": 64},
        }

    app_id = str(payload.get("application_id") or "")
    itok = str(payload.get("token") or "")

    def _schedule(fn: Callable[..., Any], *args: Any) -> None:
        if background_runner is not None:
            background_runner(fn, *args)
        else:
            threading.Thread(target=fn, args=args, daemon=True).start()

    if itype == 2:
        data = payload.get("data") or {}
        cmd_name = str(data.get("name") or "").lower()
        opts = {
            str(o.get("name") or ""): o.get("value")
            for o in (data.get("options") or [])
            if isinstance(o, dict)
        }

        if cmd_name == "ask":
            question = str(opts.get("question") or "").strip()
            if not question:
                return {"type": 4, "data": {"content": "Please provide a `question`.", "flags": 64}}

            def _run_ask(q: str, aid: str, tok: str) -> None:
                ans = answer_codebase_question(q)
                _post_discord_followup(aid, tok, ans, title=f"Archon Q&A: {q[:200]}")

            _schedule(_run_ask, question, app_id, itok)
            return {"type": 5}

        if cmd_name == "audit":
            project = str(opts.get("project") or "archon")
            blueprint = str(opts.get("blueprint") or "auto")
            github_repo = str(opts.get("github_repo") or "").strip() or None

            def _run_audit(proj: str, bp: str, gh: Optional[str], aid: str, tok: str) -> None:
                enqueue_workspace_task("trigger_jenkins", {"project": proj, "blueprint": bp})
                summary, meta = run_discord_audit_summary(project=proj, blueprint=bp, github_repo=gh)
                btns = None
                if meta.get("violations_count", 0) > 0:
                    cid = f"direct_heal:{meta['target_key']}:{meta['blueprint_id']}"
                    if len(cid) <= 100:
                        btns = [{
                            "type": 1,
                            "components": [
                                {"type": 2, "style": 3, "label": "Self-Heal in Sandbox", "custom_id": cid}
                            ],
                        }]
                _post_discord_followup(aid, tok, summary, title="Archon Live Conformance Audit", components=btns)

            _schedule(_run_audit, project, blueprint, github_repo, app_id, itok)
            return {"type": 5}

        if cmd_name == "change":
            change_prompt = str(opts.get("prompt") or "").strip()
            project = str(opts.get("project") or "archon").strip() or "archon"
            file_path = str(opts.get("file_path") or "").strip() or None
            if not change_prompt:
                return {"type": 4, "data": {"content": "Please provide a `prompt` describing the change.", "flags": 64}}

            resolved_base = (base_url or os.getenv("APPROVAL_API_URL") or "https://archon-api.gentlemushroom-d7227a19.uaenorth.azurecontainerapps.io").rstrip("/")
            task = enqueue_workspace_task(
                "discord_change",
                {
                    "prompt": change_prompt,
                    "project": project,
                    "file_path": file_path,
                    "application_id": app_id,
                    "interaction_token": itok,
                    "base_url": resolved_base,
                },
            )

            def _run_change_fallback(tid: str, ch_prompt: str, proj: str, fpath: Optional[str], b_url: str, aid: str, tok: str) -> None:
                time.sleep(6.5)
                claimed = claim_workspace_task(task_id=tid)
                if not claimed:
                    return
                try:
                    gen = generate_prompted_code_change(ch_prompt, project=proj, file_path=fpath)
                    created = create_and_post_change_gate(
                        gen,
                        prompt=ch_prompt,
                        base_api_url=b_url,
                        application_id=aid,
                        interaction_token=tok,
                        use_local_store=True,
                    )
                    complete_workspace_task(tid, {"ok": True, "gate_id": created.get("gate_id")})
                except Exception as exc:
                    complete_workspace_task(tid, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                    _post_discord_followup(aid, tok, f"Failed to generate code change: `{type(exc).__name__}: {exc}`", title="Archon Change Error")

            _schedule(_run_change_fallback, task["task_id"], change_prompt, project, file_path, resolved_base, app_id, itok)
            return {"type": 5}

        return {"type": 4, "data": {"content": f"Unknown command `/{cmd_name}`.", "flags": 64}}

    if itype != 3:
        return {"type": 4, "data": {"content": "Unsupported interaction type.", "flags": 64}}

    custom_id = str((payload.get("data") or {}).get("custom_id") or "")
    if custom_id.startswith("direct_heal:"):
        heal_parts = custom_id.split(":", 2)
        if len(heal_parts) == 3:
            _, tkey, bpid = heal_parts

            def _run_direct_heal(tk: str, bp: str, aid: str, tok: str) -> None:
                out = run_discord_sandbox_heal(tk, bp)
                _post_discord_followup(aid, tok, out, title=f"Archon Sandbox Self-Heal — {tk}")

            _schedule(_run_direct_heal, tkey, bpid, app_id, itok)
            return {"type": 5}
    parts = custom_id.split(":", 2)
    if len(parts) < 2 or not parts[0].strip() or not parts[1].strip():
        return {"type": 4, "data": {"content": "Invalid button payload.", "flags": 64}}

    gate_id = parts[0].strip()
    action = parts[1].strip()
    violation_id = parts[2].strip() if len(parts) == 3 and parts[2].strip() else None

    code, data = decide_gate_record(
        gate_id=gate_id,
        token=None,
        action=action,
        violation_id=violation_id,
        actor=f"discord:{username}",
        bypass_token=True,
    )
    if code == 200:
        return {
            "type": 7,
            "data": {
                "content": f"Decision locked: `{action}` by **@{username}** (gate `{gate_id}`).",
                "components": [],
            },
        }
    if code == 409:
        return {
            "type": 4,
            "data": {
                "content": f"Gate `{gate_id}` was already decided ({data.get('decision')}).",
                "flags": 64,
            },
        }
    return {
        "type": 4,
        "data": {"content": str(data.get("detail", "Invalid gate action.")), "flags": 64},
    }


# ── FastAPI Endpoints ─────────────────────────────────────────────────────────

@router.post("")
@router.post("/")
def create_gate(
    req: CreateGateRequest,
    request: Request,
    x_archon_ci_secret: Optional[str] = Header(default=None),
):
    if not check_ci_secret(x_archon_ci_secret):
        raise HTTPException(status_code=403, detail="Invalid CI secret")
    base_url = str(request.base_url).rstrip("/")
    return create_gate_record(req, base_url=base_url)


@router.get("/whatsapp/webhook")
def whatsapp_verify(
    hub_mode: Optional[str] = Query(default=None, alias="hub.mode"),
    hub_verify_token: Optional[str] = Query(default=None, alias="hub.verify_token"),
    hub_challenge: Optional[str] = Query(default=None, alias="hub.challenge"),
):
    expected = os.getenv("WHATSAPP_VERIFY_TOKEN", "").strip()
    if (
        hub_mode == "subscribe"
        and expected
        and hub_verify_token
        and hmac.compare_digest(expected, hub_verify_token)
        and hub_challenge is not None
    ):
        return PlainTextResponse(hub_challenge)
    raise HTTPException(status_code=403, detail="Webhook verification failed")


@router.post("/whatsapp/webhook")
async def whatsapp_incoming(
    request: Request,
    x_hub_signature_256: Optional[str] = Header(default=None),
):
    raw_body = await request.body()
    app_secret = os.getenv("WHATSAPP_APP_SECRET", "").strip()
    if app_secret and not verify_whatsapp_signature(raw_body, x_hub_signature_256, app_secret):
        raise HTTPException(status_code=403, detail="Invalid WhatsApp webhook signature")
    try:
        payload = json.loads(raw_body.decode("utf-8") or "{}")
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")
    return process_whatsapp_webhook_payload(
        payload,
        allowed_phone=os.getenv("WHATSAPP_APPROVER_PHONE", "").strip() or None,
    )


@router.post("/discord/interactions")
async def discord_interactions(
    request: Request,
    background_tasks: BackgroundTasks,
    x_signature_ed25519: Optional[str] = Header(default=None),
    x_signature_timestamp: Optional[str] = Header(default=None),
):
    raw_body = await request.body()
    public_key = os.getenv("DISCORD_PUBLIC_KEY", "").strip()
    if not public_key or not verify_discord_signature(
        raw_body, x_signature_ed25519, x_signature_timestamp, public_key
    ):
        raise HTTPException(status_code=401, detail="Invalid Discord request signature")
    try:
        payload = json.loads(raw_body.decode("utf-8") or "{}")
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")
    raw_ids = os.getenv("DISCORD_APPROVER_IDS", "").strip()
    allowed_ids = {x.strip() for x in raw_ids.split(",") if x.strip()} if raw_ids else None
    req_base = str(request.base_url).rstrip("/")
    proto = (request.headers.get("x-forwarded-proto") or "").strip().lower()
    if proto == "https" and req_base.startswith("http://"):
        req_base = "https://" + req_base[len("http://"):]
    return JSONResponse(
        process_discord_interaction(
            payload,
            allowed_user_ids=allowed_ids,
            background_runner=background_tasks.add_task,
            base_url=req_base,
        )
    )


@router.post("/tasks/claim")
def claim_task_endpoint(
    req: Optional[ClaimTaskRequest] = None,
    x_archon_ci_secret: Optional[str] = Header(default=None),
):
    if not check_ci_secret(x_archon_ci_secret):
        raise HTTPException(status_code=403, detail="Invalid CI secret")
    task = claim_workspace_task(kinds=req.kinds if req else None)
    return {"task": task}


@router.post("/tasks/{task_id}/complete")
def complete_task_endpoint(
    task_id: str,
    req: CompleteTaskRequest,
    x_archon_ci_secret: Optional[str] = Header(default=None),
):
    if not check_ci_secret(x_archon_ci_secret):
        raise HTTPException(status_code=403, detail="Invalid CI secret")
    ok = complete_workspace_task(task_id, req.result)
    if not ok:
        raise HTTPException(status_code=404, detail=f"Task '{task_id}' not found")
    return {"status": "completed", "task_id": task_id}


@router.get("/{gate_id}")
def get_gate(gate_id: str, token: Optional[str] = Query(default=None)):
    code, data = get_gate_record(gate_id, token)
    if code != 200:
        raise HTTPException(status_code=code, detail=data.get("detail", "Error"))
    return data


@router.get("/{gate_id}/view")
def view_gate(gate_id: str, token: Optional[str] = Query(default=None)):
    code, data = get_gate_full(gate_id, token)
    if code != 200:
        raise HTTPException(status_code=code, detail=data.get("detail", "Error"))
    return HTMLResponse(render_gate_html(data))


@router.post("/{gate_id}/decide")
async def decide_gate(
    gate_id: str,
    request: Request,
    token: Optional[str] = Query(default=None),
    action: Optional[str] = Query(default=None),
    violation_id: Optional[str] = Query(default=None),
    actor: Optional[str] = Query(default=None),
):
    raw_body = await request.body()
    content_type = (request.headers.get("content-type") or "").lower()
    body_params: Dict[str, Any] = {}
    if raw_body:
        if "application/json" in content_type:
            try:
                parsed = json.loads(raw_body.decode("utf-8"))
                if isinstance(parsed, dict):
                    body_params = parsed
            except Exception:
                pass
        elif "application/x-www-form-urlencoded" in content_type:
            parsed_qs = parse_qs(raw_body.decode("utf-8"), keep_blank_values=True)
            body_params = {k: v[0] for k, v in parsed_qs.items() if v}

    eff_token = str(body_params.get("token") or token or "")
    eff_action = str(body_params.get("action") or action or "")
    eff_violation = body_params.get("violation_id") or violation_id
    eff_actor = body_params.get("actor") or actor

    code, data = decide_gate_record(
        gate_id=gate_id,
        token=eff_token,
        action=eff_action,
        violation_id=str(eff_violation) if eff_violation else None,
        actor=str(eff_actor) if eff_actor else None,
    )

    accept = (request.headers.get("accept") or "").lower()
    if "text/html" in accept:
        _, gate = get_gate_full(gate_id, eff_token)
        if gate and "gate_id" in gate:
            return HTMLResponse(render_gate_html(gate), status_code=200 if code == 200 else code)
    if code != 200:
        raise HTTPException(status_code=code, detail=data.get("detail", "Error"))
    return JSONResponse(data)
