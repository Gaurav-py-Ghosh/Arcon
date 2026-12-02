"""Thread-safe JSON persistence for CI approval gates and remote workspace tasks."""

from __future__ import annotations

import hmac
import json
import os
import secrets
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .models import CreateGateRequest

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
