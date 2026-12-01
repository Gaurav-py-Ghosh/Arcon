"""Zero-dependency remote CI approval gate & mobile/WhatsApp/ntfy/Discord dispatchers."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

DEFAULT_APPROVAL_API_URL = "https://archon-api.gentlemushroom-d7227a19.uaenorth.azurecontainerapps.io"
HttpFn = Callable[[str, str, Optional[bytes], Dict[str, str], int], Tuple[int, bytes]]


def default_http(
    url: str,
    method: str = "GET",
    body: Optional[bytes] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 20,
) -> Tuple[int, bytes]:
    """Stdlib HTTP transport returning (status_code, response_bytes) without leaking tokens."""
    req = urllib.request.Request(url, data=body, headers=headers or {}, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status), resp.read()
    except urllib.error.HTTPError as exc:
        err_body = exc.read() if exc.fp else b""
        return int(exc.code), err_body
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Network request failed: {exc.reason}") from None


def _post_json(
    http_fn: HttpFn,
    url: str,
    payload: Dict[str, Any],
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 20,
) -> Tuple[int, Dict[str, Any]]:
    req_headers = {"Content-Type": "application/json", **(headers or {})}
    status, raw = http_fn(url, "POST", json.dumps(payload).encode("utf-8"), req_headers, timeout)
    try:
        parsed = json.loads(raw.decode("utf-8")) if raw else {}
    except Exception:
        parsed = {"raw": raw.decode("utf-8", errors="replace")[:300]}
    return status, parsed if isinstance(parsed, dict) else {"data": parsed}


def _extract_audit_summary(audit_data: Dict[str, Any]) -> Tuple[float, List[Dict[str, Any]]]:
    """Normalize both ConformanceReport JSON and ConformanceService dict."""
    if "metrics" in audit_data and isinstance(audit_data["metrics"], dict):
        score = float(audit_data["metrics"].get("healthScore", 0.0))
    else:
        score = float(audit_data.get("score", 0.0))
    violations = list(audit_data.get("violations") or [])
    norm_v: List[Dict[str, Any]] = []
    for v in violations:
        vid = v.get("id") or f"{v.get('source_module', '')}->{v.get('target_module', '')}"
        norm_v.append({
            "id": vid,
            "source_module": v.get("source_module", ""),
            "target_module": v.get("target_module", ""),
            "source_layer": v.get("source_layer", "?"),
            "target_layer": v.get("target_layer", "?"),
            "severity": v.get("severity", "major"),
        })
    return score, norm_v


def _extract_heal_summary(heal_report: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    ver = heal_report.get("verification") or {}
    previews = list(heal_report.get("previews") or [])
    summary = {
        "status": heal_report.get("status", "unknown"),
        "health_before": ver.get("health_before", 0.0),
        "health_after": ver.get("health_after", 0.0),
        "violations_before": ver.get("violations_before", 0),
        "violations_after": ver.get("violations_after", 0),
        "tests_passed": ver.get("tests_passed"),
        "resolved_count": len(ver.get("resolved_violation_ids") or []),
    }
    norm_p = [
        {"path": p.get("path", ""), "operation": p.get("operation", "modify"), "summary": p.get("summary", "")}
        for p in previews
    ]
    return summary, norm_p


def send_whatsapp_interactive(
    whatsapp_token: str,
    phone_number_id: str,
    whatsapp_to: str,
    stage: str,
    gate_id: str,
    view_url: str,
    summary: Dict[str, Any],
    build_id: str = "",
    target: str = ".",
    http_fn: Optional[HttpFn] = None,
) -> bool:
    """Send clickable Meta WhatsApp Cloud API reply buttons for Gate 1 or Gate 2."""
    transport = http_fn or default_http
    url = f"https://graph.facebook.com/v21.0/{phone_number_id}/messages"
    headers = {"Authorization": f"Bearer {whatsapp_token}"}

    if stage == "heal-control":
        header_txt = f"Archon Audit #{build_id or 'CI'}"
        body_txt = (
            f"Target: {target}\n"
            f"Health Score: {summary.get('score', 0):.1f}%\n"
            f"Violations: {summary.get('violations_count', 0)}\n\n"
            f"Pick 1 violation or view full list:\n{view_url}"
        )
        buttons = [
            {"type": "reply", "reply": {"id": f"{gate_id}:heal_all", "title": "Self-Heal All"}},
            {"type": "reply", "reply": {"id": f"{gate_id}:skip_fail", "title": "Skip & Fail"}},
            {"type": "reply", "reply": {"id": f"{gate_id}:override_pass", "title": "Override & Pass"}},
        ]
    elif stage == "audit-pass":
        header_txt = f"Archon Audit #{build_id or 'CI'} Passed"
        body_txt = (
            f"Target: {target}\n"
            f"Health Score: {summary.get('score', 100):.1f}%\n"
            f"Violations: {summary.get('violations_count', 0)}\n\n"
            f"Approve build or inspect report:\n{view_url}"
        )
        buttons = [
            {"type": "reply", "reply": {"id": f"{gate_id}:approve_pass", "title": "Approve Build"}},
            {"type": "reply", "reply": {"id": f"{gate_id}:skip_fail", "title": "Reject / Stop"}},
        ]
    else:
        header_txt = f"Archon Self-Heal #{build_id or 'CI'}"
        body_txt = (
            f"Target: {target}\n"
            f"Health: {summary.get('health_before', 0):.1f}% -> {summary.get('health_after', 0):.1f}%\n"
            f"Violations: {summary.get('violations_before', 0)} -> {summary.get('violations_after', 0)}\n"
            f"Tests: {'PASS' if summary.get('tests_passed') else 'CHECK'}\n\n"
            f"Inspect color-coded diff:\n{view_url}"
        )
        buttons = [
            {"type": "reply", "reply": {"id": f"{gate_id}:accept_apply", "title": "Accept & Apply"}},
            {"type": "reply", "reply": {"id": f"{gate_id}:accept_push", "title": "Accept & Push"}},
            {"type": "reply", "reply": {"id": f"{gate_id}:reject", "title": "Reject Changes"}},
        ]

    payload = {
        "messaging_product": "whatsapp",
        "to": whatsapp_to,
        "type": "interactive",
        "interactive": {
            "type": "button",
            "header": {"type": "text", "text": header_txt[:60]},
            "body": {"text": body_txt[:1024]},
            "action": {"buttons": buttons},
        },
    }
    status, _ = _post_json(transport, url, payload, headers=headers)
    return 200 <= status < 300


def send_ntfy_notification(
    ntfy_topic: str,
    ntfy_server: str,
    stage: str,
    view_url: str,
    decide_url: str,
    action_token: str,
    summary: Dict[str, Any],
    build_id: str = "",
    target: str = ".",
    http_fn: Optional[HttpFn] = None,
) -> bool:
    """Send free ntfy.sh push notification with clickable phone action buttons."""
    transport = http_fn or default_http
    server = (ntfy_server or "https://ntfy.sh").rstrip("/")
    tok_q = urllib.parse.quote(action_token, safe="")

    if stage == "heal-control":
        title = f"Archon Audit #{build_id or 'CI'}: Violations Found"
        message = (
            f"Target: {target} | Health: {summary.get('score', 0):.1f}% | "
            f"Violations: {summary.get('violations_count', 0)}"
        )
        actions = [
            {"action": "view", "label": "Open Controls", "url": view_url, "clear": False},
            {
                "action": "http",
                "label": "Self-Heal All",
                "url": f"{decide_url}?token={tok_q}&action=heal_all&actor=ntfy",
                "method": "POST",
                "clear": True,
            },
            {
                "action": "http",
                "label": "Skip & Fail",
                "url": f"{decide_url}?token={tok_q}&action=skip_fail&actor=ntfy",
                "method": "POST",
                "clear": True,
            },
        ]
        tags = ["warning", "shield"]
    elif stage == "audit-pass":
        title = f"Archon Audit #{build_id or 'CI'}: Passed ({summary.get('score', 100):.1f}%)"
        message = (
            f"Target: {target} | Health: {summary.get('score', 100):.1f}% | "
            f"Violations: {summary.get('violations_count', 0)}"
        )
        actions = [
            {"action": "view", "label": "Open Audit View", "url": view_url, "clear": False},
            {
                "action": "http",
                "label": "Approve Build",
                "url": f"{decide_url}?token={tok_q}&action=approve_pass&actor=ntfy",
                "method": "POST",
                "clear": True,
            },
            {
                "action": "http",
                "label": "Reject / Stop",
                "url": f"{decide_url}?token={tok_q}&action=skip_fail&actor=ntfy",
                "method": "POST",
                "clear": True,
            },
        ]
        tags = ["white_check_mark", "shield"]
    else:
        title = f"Archon Self-Heal #{build_id or 'CI'} Ready"
        message = (
            f"Target: {target} | Health: {summary.get('health_before', 0):.1f}% -> "
            f"{summary.get('health_after', 0):.1f}% | "
            f"Violations: {summary.get('violations_before', 0)} -> {summary.get('violations_after', 0)}"
        )
        actions = [
            {"action": "view", "label": "Inspect Diff", "url": view_url, "clear": False},
            {
                "action": "http",
                "label": "Accept & Apply",
                "url": f"{decide_url}?token={tok_q}&action=accept_apply&actor=ntfy",
                "method": "POST",
                "clear": True,
            },
            {
                "action": "http",
                "label": "Reject",
                "url": f"{decide_url}?token={tok_q}&action=reject&actor=ntfy",
                "method": "POST",
                "clear": True,
            },
        ]
        tags = ["wrench", "white_check_mark"]

    payload = {
        "topic": ntfy_topic,
        "title": title,
        "message": message,
        "priority": 4,
        "tags": tags,
        "click": view_url,
        "actions": actions,
    }
    status, _ = _post_json(transport, server, payload)
    return 200 <= status < 300


def _build_discord_embed(
    stage: str,
    view_url: str,
    summary: Dict[str, Any],
    violations: Optional[List[Dict[str, Any]]] = None,
    previews: Optional[List[Dict[str, Any]]] = None,
    diff_text: str = "",
    build_id: str = "",
    target: str = ".",
) -> Dict[str, Any]:
    """Build a rich Discord embed with violation list or inline unified diff preview."""
    if stage == "heal-control":
        title = f"Archon Audit #{build_id or 'CI'} — Self-Heal Approval Needed"
        desc = "Conformance drift detected. Choose an action below or open the mobile UI to pick a single violation."
        color = 15158332
        fields = [
            {"name": "Target", "value": f"`{target}`", "inline": True},
            {"name": "Health Score", "value": f"`{summary.get('score', 0):.1f}%`", "inline": True},
            {"name": "Violations", "value": f"`{summary.get('violations_count', 0)}`", "inline": True},
        ]
        v_list = list(violations or [])
        if v_list:
            top_lines = [
                f"- `{v.get('id') or v.get('source_module', '') + '->' + v.get('target_module', '')}`"
                for v in v_list[:8]
            ]
            if len(v_list) > 8:
                top_lines.append(f"... and {len(v_list) - 8} more")
            fields.append({"name": "Top Violations", "value": "\n".join(top_lines)[:1024], "inline": False})
    elif stage == "audit-pass":
        title = f"Archon Audit #{build_id or 'CI'} — Passed ({summary.get('score', 100):.1f}%) — Approve?"
        desc = "Conformance audit passed with zero blocking violations. Approve this build or inspect the full report."
        color = 3066993
        fields = [
            {"name": "Target", "value": f"`{target}`", "inline": True},
            {"name": "Health Score", "value": f"`{summary.get('score', 100):.1f}%`", "inline": True},
            {"name": "Violations", "value": f"`{summary.get('violations_count', 0)}`", "inline": True},
        ]
    else:
        title = f"Archon Self-Heal #{build_id or 'CI'} — Review Diff & Accept"
        desc = "Verified sandbox patches are ready. Review the diff below and choose Accept or Reject."
        color = 3066993
        fields = [
            {"name": "Target", "value": f"`{target}`", "inline": True},
            {
                "name": "Health",
                "value": f"`{summary.get('health_before', 0):.1f}% -> {summary.get('health_after', 0):.1f}%`",
                "inline": True,
            },
            {
                "name": "Violations",
                "value": f"`{summary.get('violations_before', 0)} -> {summary.get('violations_after', 0)}`",
                "inline": True,
            },
        ]
        p_list = list(previews or [])
        if p_list:
            files_txt = "\n".join(f"- `{p.get('path', '')}` ({p.get('operation', 'modify')})" for p in p_list[:10])
            fields.append({"name": "Changed Files", "value": files_txt[:1024], "inline": False})
        if diff_text.strip():
            snippet = diff_text.strip()
            if len(snippet) > 1200:
                snippet = snippet[:1180] + "\n... (truncated; open Full Diff)"
            desc = f"{desc}\n```diff\n{snippet}\n```"

    return {
        "title": title,
        "description": f"{desc}\n\n[Open Interactive Approval & Diff Viewer]({view_url})",
        "url": view_url,
        "color": color,
        "fields": fields,
    }


def send_discord_notification(
    webhook_url: str,
    stage: str,
    view_url: str,
    summary: Dict[str, Any],
    violations: Optional[List[Dict[str, Any]]] = None,
    previews: Optional[List[Dict[str, Any]]] = None,
    diff_text: str = "",
    build_id: str = "",
    target: str = ".",
    http_fn: Optional[HttpFn] = None,
) -> bool:
    """Send rich Discord webhook embed linking directly to the interactive approval/diff UI."""
    transport = http_fn or default_http
    embed = _build_discord_embed(
        stage=stage,
        view_url=view_url,
        summary=summary,
        violations=violations,
        previews=previews,
        diff_text=diff_text,
        build_id=build_id,
        target=target,
    )
    status, _ = _post_json(transport, webhook_url, {"embeds": [embed]})
    return 200 <= status < 300


def send_discord_bot_interactive(
    bot_token: str,
    channel_id: str,
    stage: str,
    gate_id: str,
    view_url: str,
    summary: Dict[str, Any],
    violations: Optional[List[Dict[str, Any]]] = None,
    previews: Optional[List[Dict[str, Any]]] = None,
    diff_text: str = "",
    build_id: str = "",
    target: str = ".",
    http_fn: Optional[HttpFn] = None,
) -> bool:
    """Send a Discord message with native clickable action buttons via Discord Bot API."""
    transport = http_fn or default_http
    embed = _build_discord_embed(
        stage=stage,
        view_url=view_url,
        summary=summary,
        violations=violations,
        previews=previews,
        diff_text=diff_text,
        build_id=build_id,
        target=target,
    )
    if stage == "heal-control":
        row1 = [
            {"type": 2, "style": 3, "label": "Self-Heal All", "custom_id": f"{gate_id}:heal_all"},
            {"type": 2, "style": 1, "label": "Override & Pass", "custom_id": f"{gate_id}:override_pass"},
            {"type": 2, "style": 4, "label": "Skip & Fail", "custom_id": f"{gate_id}:skip_fail"},
        ]
        row2 = [
            {"type": 2, "style": 5, "label": "Pick 1 Violation / Full View", "url": view_url},
        ]
    elif stage == "audit-pass":
        row1 = [
            {"type": 2, "style": 3, "label": "Approve Build", "custom_id": f"{gate_id}:approve_pass"},
            {"type": 2, "style": 4, "label": "Reject / Stop", "custom_id": f"{gate_id}:skip_fail"},
        ]
        row2 = [
            {"type": 2, "style": 5, "label": "Open Full Audit View", "url": view_url},
        ]
    else:
        row1 = [
            {"type": 2, "style": 3, "label": "Accept & Apply", "custom_id": f"{gate_id}:accept_apply"},
            {"type": 2, "style": 1, "label": "Accept & Push", "custom_id": f"{gate_id}:accept_push"},
            {"type": 2, "style": 4, "label": "Reject Changes", "custom_id": f"{gate_id}:reject"},
        ]
        row2 = [
            {"type": 2, "style": 5, "label": "Inspect Full Diff", "url": view_url},
        ]

    payload = {
        "embeds": [embed],
        "components": [
            {"type": 1, "components": row1},
            {"type": 1, "components": row2},
        ],
    }
    url = f"https://discord.com/api/v10/channels/{channel_id}/messages"
    headers = {
        "Authorization": f"Bot {bot_token}",
        "User-Agent": "ArchonCI (https://github.com, 1.0)",
    }
    status, _ = _post_json(transport, url, payload, headers=headers)
    return 200 <= status < 300


def register_discord_slash_commands(
    bot_token: str,
    application_id: str,
    guild_id: Optional[str] = None,
    http_fn: Optional[HttpFn] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Register `/ask` and `/audit` slash commands on a Discord guild or globally."""
    transport = http_fn or default_http
    commands = [
        {
            "name": "ask",
            "description": "Ask anything about the Archon codebase",
            "options": [
                {
                    "name": "question",
                    "description": "Your question about Archon modules, architecture, or flows",
                    "type": 3,
                    "required": True,
                }
            ],
        },
        {
            "name": "audit",
            "description": "Run a live Archon architecture conformance audit",
            "options": [
                {
                    "name": "project",
                    "description": "Built-in project to audit",
                    "type": 3,
                    "required": False,
                    "choices": [
                        {"name": "Archon Core (self-check)", "value": "archon"},
                        {"name": "Demo: ecommerce_platform", "value": "ecommerce_platform"},
                    ],
                },
                {
                    "name": "github_repo",
                    "description": "Optional GitHub repo (owner/repo or URL) to clone & audit",
                    "type": 3,
                    "required": False,
                },
                {
                    "name": "blueprint",
                    "description": "Architecture ruleset to check against",
                    "type": 3,
                    "required": False,
                    "choices": [
                        {"name": "Auto", "value": "auto"},
                        {"name": "Clean Architecture", "value": "clean"},
                        {"name": "Archon System", "value": "archon"},
                        {"name": "MVC", "value": "mvc"},
                        {"name": "3-Tier Layered", "value": "layered"},
                    ],
                },
            ],
        },
        {
            "name": "change",
            "description": "Prompt Archon to modify code in the codebase and send a diff for approval",
            "options": [
                {
                    "name": "prompt",
                    "description": "Describe the code change you want to make",
                    "type": 3,
                    "required": True,
                },
                {
                    "name": "project",
                    "description": "Target project to edit",
                    "type": 3,
                    "required": False,
                    "choices": [
                        {"name": "Archon Core", "value": "archon"},
                        {"name": "Demo: ecommerce_platform", "value": "ecommerce_platform"},
                    ],
                },
                {
                    "name": "file_path",
                    "description": "Optional relative file path to focus on (e.g. shared/cli/tui.py)",
                    "type": 3,
                    "required": False,
                },
            ],
        },
    ]
    if guild_id:
        url = f"https://discord.com/api/v10/applications/{application_id}/guilds/{guild_id}/commands"
    else:
        url = f"https://discord.com/api/v10/applications/{application_id}/commands"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bot {bot_token}",
        "User-Agent": "ArchonCI (https://github.com, 1.0)",
    }
    status, raw = transport(url, "PUT", json.dumps(commands).encode("utf-8"), headers, 20)
    try:
        parsed = json.loads(raw.decode("utf-8")) if raw else {}
    except Exception:
        parsed = {"raw": raw.decode("utf-8", errors="replace")[:300]}
    return status, parsed if isinstance(parsed, dict) else {"commands": parsed}


def send_status_notification(
    title: str,
    message: str,
    ntfy_topic: Optional[str] = None,
    ntfy_server: str = "https://ntfy.sh",
    discord_webhook_url: Optional[str] = None,
    discord_bot_token: Optional[str] = None,
    discord_channel_id: Optional[str] = None,
    whatsapp_token: Optional[str] = None,
    whatsapp_phone_id: Optional[str] = None,
    whatsapp_to: Optional[str] = None,
    http_fn: Optional[HttpFn] = None,
) -> Dict[str, bool]:
    """Send a one-way CI/CD completion or failure alert across configured channels."""
    transport = http_fn or default_http
    sent = {"ntfy": False, "discord": False, "whatsapp": False}

    if ntfy_topic:
        try:
            st, _ = _post_json(
                transport,
                (ntfy_server or "https://ntfy.sh").rstrip("/"),
                {"topic": ntfy_topic, "title": title, "message": message, "priority": 3},
            )
            sent["ntfy"] = 200 <= st < 300
        except Exception:
            pass

    if discord_bot_token and discord_channel_id:
        try:
            st, _ = _post_json(
                transport,
                f"https://discord.com/api/v10/channels/{discord_channel_id}/messages",
                {"embeds": [{"title": title, "description": message, "color": 3447003}]},
                headers={
                    "Authorization": f"Bot {discord_bot_token}",
                    "User-Agent": "ArchonCI (https://github.com, 1.0)",
                },
            )
            sent["discord"] = 200 <= st < 300
        except Exception:
            pass
    elif discord_webhook_url:
        try:
            st, _ = _post_json(
                transport,
                discord_webhook_url,
                {"embeds": [{"title": title, "description": message, "color": 3447003}]},
            )
            sent["discord"] = 200 <= st < 300
        except Exception:
            pass

    if whatsapp_token and whatsapp_phone_id and whatsapp_to:
        try:
            st, _ = _post_json(
                transport,
                f"https://graph.facebook.com/v21.0/{whatsapp_phone_id}/messages",
                {
                    "messaging_product": "whatsapp",
                    "to": whatsapp_to,
                    "type": "text",
                    "text": {"body": f"*{title}*\n{message}"[:1024]},
                },
                headers={"Authorization": f"Bearer {whatsapp_token}"},
            )
            sent["whatsapp"] = 200 <= st < 300
        except Exception:
            pass

    return sent


def run_remote_approval_gate(
    api_url: str,
    stage: str,
    audit_data: Optional[Dict[str, Any]] = None,
    heal_report_data: Optional[Dict[str, Any]] = None,
    diff_text: str = "",
    build_id: str = "",
    build_url: str = "",
    target: str = ".",
    timeout_s: int = 1800,
    poll_interval_s: float = 3.0,
    ci_secret: Optional[str] = None,
    ntfy_topic: Optional[str] = None,
    ntfy_server: str = "https://ntfy.sh",
    discord_webhook_url: Optional[str] = None,
    discord_bot_token: Optional[str] = None,
    discord_channel_id: Optional[str] = None,
    whatsapp_token: Optional[str] = None,
    whatsapp_phone_id: Optional[str] = None,
    whatsapp_to: Optional[str] = None,
    echo: Callable[[str], None] = print,
    http_fn: Optional[HttpFn] = None,
) -> Dict[str, Any]:
    """Create a remote approval gate on archon-api, dispatch interactive alerts, and poll for decision."""
    transport = http_fn or default_http
    base_api = (api_url or DEFAULT_APPROVAL_API_URL).rstrip("/")

    violations: List[Dict[str, Any]] = []
    previews: List[Dict[str, Any]] = []
    if stage in ("heal-control", "audit-pass"):
        score, violations = _extract_audit_summary(audit_data or {})
        summary: Dict[str, Any] = {"score": score, "violations_count": len(violations)}
    else:
        summary, previews = _extract_heal_summary(heal_report_data or {})

    create_headers: Dict[str, str] = {}
    if ci_secret:
        create_headers["X-Archon-CI-Secret"] = ci_secret

    create_payload = {
        "stage": stage,
        "build_id": build_id,
        "build_url": build_url,
        "target": target,
        "summary": summary,
        "violations": violations,
        "previews": previews,
        "diff_text": diff_text,
        "public_base_url": base_api,
    }
    status, created = _post_json(
        transport,
        f"{base_api}/api/ci/approvals",
        create_payload,
        headers=create_headers,
    )
    if status < 200 or status >= 300 or "gate_id" not in created or "action_token" not in created:
        raise RuntimeError(f"Failed to create remote approval gate (HTTP {status})")

    gate_id = str(created["gate_id"])
    action_token = str(created["action_token"])
    view_url = str(created["view_url"])
    decide_url = str(created["decide_url"])

    echo(f"Approval gate '{gate_id}' created for stage '{stage}'.")
    echo(f"Open interactive mobile/web approval & diff viewer: {view_url}")

    dispatched: List[str] = []
    if whatsapp_token and whatsapp_phone_id and whatsapp_to:
        try:
            if send_whatsapp_interactive(
                whatsapp_token=whatsapp_token,
                phone_number_id=whatsapp_phone_id,
                whatsapp_to=whatsapp_to,
                stage=stage,
                gate_id=gate_id,
                view_url=view_url,
                summary=summary,
                build_id=build_id,
                target=target,
                http_fn=transport,
            ):
                dispatched.append("whatsapp")
        except Exception as exc:
            echo(f"Warning: WhatsApp dispatch failed ({type(exc).__name__})")

    if ntfy_topic:
        try:
            if send_ntfy_notification(
                ntfy_topic=ntfy_topic,
                ntfy_server=ntfy_server,
                stage=stage,
                view_url=view_url,
                decide_url=decide_url,
                action_token=action_token,
                summary=summary,
                build_id=build_id,
                target=target,
                http_fn=transport,
            ):
                dispatched.append("ntfy")
        except Exception as exc:
            echo(f"Warning: ntfy dispatch failed ({type(exc).__name__})")

    if discord_bot_token and discord_channel_id:
        try:
            if send_discord_bot_interactive(
                bot_token=discord_bot_token,
                channel_id=discord_channel_id,
                stage=stage,
                gate_id=gate_id,
                view_url=view_url,
                summary=summary,
                violations=violations,
                previews=previews,
                diff_text=diff_text,
                build_id=build_id,
                target=target,
                http_fn=transport,
            ):
                dispatched.append("discord-bot")
        except Exception as exc:
            echo(f"Warning: Discord Bot dispatch failed ({type(exc).__name__})")
    elif discord_webhook_url:
        try:
            if send_discord_notification(
                webhook_url=discord_webhook_url,
                stage=stage,
                view_url=view_url,
                summary=summary,
                violations=violations,
                previews=previews,
                diff_text=diff_text,
                build_id=build_id,
                target=target,
                http_fn=transport,
            ):
                dispatched.append("discord-webhook")
        except Exception as exc:
            echo(f"Warning: Discord webhook dispatch failed ({type(exc).__name__})")

    if dispatched:
        echo(f"Dispatched notifications via: {', '.join(dispatched)}")

    poll_url = f"{base_api}/api/ci/approvals/{gate_id}?token={urllib.parse.quote(action_token, safe='')}"
    deadline = time.monotonic() + max(1, int(timeout_s))

    while True:
        try:
            code, raw = transport(poll_url, "GET", None, {}, 20)
            if code in (403, 404):
                raise RuntimeError(f"Approval gate '{gate_id}' poll failed (HTTP {code})")
            if 200 <= code < 300 and raw:
                state = json.loads(raw.decode("utf-8"))
                if state.get("status") == "decided":
                    return {
                        "action": state.get("decision"),
                        "violation_id": state.get("violation_id"),
                        "actor": state.get("actor"),
                        "gate_id": gate_id,
                        "view_url": view_url,
                    }
        except RuntimeError as exc:
            if "poll failed (HTTP" in str(exc):
                raise
        if time.monotonic() >= deadline:
            return {
                "action": "timeout",
                "violation_id": None,
                "actor": None,
                "gate_id": gate_id,
                "view_url": view_url,
            }
        time.sleep(min(poll_interval_s, max(0.05, deadline - time.monotonic())))
