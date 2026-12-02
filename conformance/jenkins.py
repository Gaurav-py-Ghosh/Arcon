"""Lightweight Jenkins CI/CD build trigger helpers shared by CLI and API routers."""
from __future__ import annotations

import http.cookiejar
import json
import os
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Dict, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent


def should_auto_trigger_jenkins() -> bool:
    """Return True when audit commands should auto-trigger Jenkins + Discord approval gates."""
    if os.getenv("ARCHON_SKIP_JENKINS_TRIGGER") == "1" or os.getenv("ARCHON_AUTO_JENKINS") == "0":
        return False
    if any(os.getenv(v) for v in ("BUILD_NUMBER", "JENKINS_HOME", "JENKINS_URL", "PYTEST_CURRENT_TEST")):
        return False
    if "unittest" in sys.modules:
        return False
    return True


def normalize_jenkins_ruleset(blueprint_id: Optional[str]) -> str:
    """Map Studio blueprint IDs or short names to Jenkins RULESET parameter choices."""
    bp_map = {
        "clean_architecture": "clean",
        "archon_architecture": "archon",
        "mvc_architecture": "mvc",
        "layered_architecture": "layered",
    }
    raw = (blueprint_id or "clean").lower().strip()
    mapped = bp_map.get(raw, raw)
    return mapped if mapped in ("archon", "clean", "mvc", "layered") else "clean"


def _resolve_jenkins_target(target_path: str) -> str:
    p = Path(target_path or ".").resolve()
    for base in (REPO_ROOT.resolve(), Path("/archon_workspace"), Path("/archon_repo")):
        try:
            rel = p.relative_to(base.resolve()).as_posix()
            return rel or "."
        except ValueError:
            continue
    return str(p)


def trigger_jenkins_build(
    jenkins_url: str,
    target_path: str,
    ruleset: str,
    http_post: Optional[Callable[[str, bytes, Dict[str, str]], Tuple[int, str]]] = None,
) -> Tuple[bool, str]:
    """Trigger local `archon-audit-heal` Jenkins job with active target & blueprint."""
    jenkins_target = _resolve_jenkins_target(target_path)
    bp = normalize_jenkins_ruleset(ruleset)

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
            return (
                200 <= int(resp.status) < 400,
                f"Queued Jenkins build (HTTP {resp.status}) for {jenkins_target} ({bp}). Check Discord #general / {base_url}/job/archon-audit-heal/",
            )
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
                    return (
                        200 <= int(resp2.status) < 400,
                        f"Queued Jenkins build (HTTP {resp2.status}) for {jenkins_target} ({bp}).",
                    )
            except Exception as exc2:
                return False, f"Jenkins trigger fallback failed: {exc2}"
        return False, f"Jenkins returned HTTP {exc.code}"
    except Exception as exc:
        return False, f"Could not reach Jenkins at {jenkins_url}: {exc}"


def default_jenkins_url() -> str:
    default_url = "http://host.docker.internal:8088" if Path("/.dockerenv").exists() else "http://127.0.0.1:8088"
    return (os.getenv("ARCHON_JENKINS_URL") or default_url).strip().rstrip("/")


def auto_trigger_jenkins_after_audit(target_path: str, ruleset: str) -> Tuple[bool, str]:
    """Trigger local Jenkins pipeline after an audit if not running inside CI or tests."""
    if not should_auto_trigger_jenkins():
        return False, "Auto-trigger suppressed in current environment"
    return trigger_jenkins_build(default_jenkins_url(), target_path, ruleset)


def auto_trigger_jenkins_async(target_path: str, blueprint_id: Optional[str]) -> None:
    """Fire-and-forget Jenkins pipeline trigger for HTTP audit endpoints."""
    if not should_auto_trigger_jenkins():
        return
    threading.Thread(
        target=trigger_jenkins_build,
        args=(default_jenkins_url(), target_path or ".", blueprint_id or "clean"),
        daemon=True,
    ).start()
