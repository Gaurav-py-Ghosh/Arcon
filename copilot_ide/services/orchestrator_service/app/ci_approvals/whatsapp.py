"""Meta WhatsApp Cloud API signature verification and webhook command handling."""

from __future__ import annotations

import hashlib
import hmac
from typing import Any, Dict, List, Optional, Tuple

from .store import decide_gate_record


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
