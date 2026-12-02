"""Mobile-first dark-mode HTML diff and approval gate views."""

from __future__ import annotations

import html
from typing import Any, Dict, List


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
