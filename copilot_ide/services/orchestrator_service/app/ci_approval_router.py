"""Interactive CI/CD Approval Gate, Mobile Diff Viewer, and WhatsApp Cloud API Webhook."""
from __future__ import annotations

import hashlib
import hmac
import html
import json
import os
import secrets
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple
from urllib.parse import parse_qs

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

router = APIRouter()

GATES_FILE = Path(os.getenv("ARCHON_CI_GATES_FILE", str(Path(tempfile.gettempdir()) / "archon_ci_gates.json")))
GATE_TTL_S = 24 * 3600
_gates_lock = threading.Lock()
_gates_cache: Optional[Dict[str, Dict[str, Any]]] = None

STAGE_ACTIONS: Dict[str, set[str]] = {
    "heal-control": {"heal_all", "heal_single", "skip_fail", "override_pass"},
    "accept-changes": {"accept_apply", "accept_push", "reject"},
}


class CreateGateRequest(BaseModel):
    """Payload sent by Jenkins / `archon ci-gate` to register an approval gate."""

    stage: Literal["heal-control", "accept-changes"]
    build_id: str = ""
    build_url: str = ""
    target: str = ""
    summary: Dict[str, Any] = Field(default_factory=dict)
    violations: List[Dict[str, Any]] = Field(default_factory=list)
    previews: List[Dict[str, Any]] = Field(default_factory=list)
    diff_text: str = ""
    public_base_url: Optional[str] = None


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


def reset_gates_for_testing() -> None:
    """Clear in-memory and on-disk gate state (for unit tests)."""
    global _gates_cache
    with _gates_lock:
        _gates_cache = {}
        if GATES_FILE.exists():
            try:
                GATES_FILE.unlink()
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
        "diff_text": req.diff_text,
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

    if stage == "heal-control":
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

    title = "Gate 1: Control Self-Heal" if stage == "heal-control" else "Gate 2: Review Diff & Accept Changes"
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


def process_discord_interaction(
    payload: Dict[str, Any],
    allowed_user_ids: Optional[set[str]] = None,
) -> Dict[str, Any]:
    """Process Discord Interactions endpoint payloads (PING and button MESSAGE_COMPONENT)."""
    itype = payload.get("type")
    if itype == 1:
        return {"type": 1}

    if itype != 3:
        return {"type": 4, "data": {"content": "Unsupported interaction type.", "flags": 64}}

    user = (payload.get("member") or {}).get("user") or payload.get("user") or {}
    user_id = str(user.get("id") or "")
    username = str(user.get("username") or user_id or "discord")

    if allowed_user_ids and user_id not in allowed_user_ids:
        return {
            "type": 4,
            "data": {"content": "You are not authorized to approve Archon CI gates.", "flags": 64},
        }

    custom_id = str((payload.get("data") or {}).get("custom_id") or "")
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
    return JSONResponse(process_discord_interaction(payload, allowed_user_ids=allowed_ids))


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
