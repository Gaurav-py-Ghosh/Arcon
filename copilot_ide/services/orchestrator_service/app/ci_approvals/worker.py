"""Background worker polling Azure archon-api for remote Discord `/change`, patch apply, and Jenkins tasks."""

from __future__ import annotations

import json as json_module
import os
import threading
import time
import urllib.request
from pathlib import Path
from typing import Optional

from .discord_bot import _post_discord_followup
from .prompted_changes import (
    apply_prompted_code_change,
    create_and_post_change_gate,
    generate_prompted_code_change,
)


def start_ci_workspace_worker() -> None:
    """Poll Azure archon-api for remote Discord `/change`, patch apply, and Jenkins tasks."""
    host_repo = Path(os.getenv("ARCHON_HOST_REPO", "/archon_workspace"))
    if not host_repo.is_dir() or os.getenv("ARCHON_DISABLE_REMOTE_WORKER") == "1":
        return

    api_base = (
        os.getenv("APPROVAL_API_URL")
        or "https://archon-api.gentlemushroom-d7227a19.uaenorth.azurecontainerapps.io"
    ).rstrip("/")
    ci_secret = os.getenv("ARCHON_CI_SECRET", "").strip()
    jenkins_url = os.getenv("ARCHON_JENKINS_URL", "http://host.docker.internal:8088").rstrip("/")
    discord_bot_token = os.getenv("DISCORD_BOT_TOKEN", "").strip()
    discord_channel_id = os.getenv("DISCORD_CHANNEL_ID", "").strip()

    def _post_json(url: str, payload: dict, extra_headers: Optional[dict] = None, timeout: float = 15.0) -> dict:
        hdrs = {"Content-Type": "application/json", "User-Agent": "ArchonWorker/1.0"}
        if ci_secret:
            hdrs["X-Archon-CI-Secret"] = ci_secret
        if extra_headers:
            hdrs.update(extra_headers)
        req = urllib.request.Request(
            url,
            data=json_module.dumps(payload).encode("utf-8"),
            headers=hdrs,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json_module.loads(resp.read().decode("utf-8") or "{}")

    def _post_discord_notice(text: str) -> None:
        if not discord_bot_token or not discord_channel_id:
            return
        try:
            _post_json(
                f"https://discord.com/api/v10/channels/{discord_channel_id}/messages",
                {"content": text[:1900]},
                extra_headers={
                    "Authorization": f"Bot {discord_bot_token}",
                    "User-Agent": "ArchonCI (https://github.com, 1.0)",
                },
                timeout=10.0,
            )
        except Exception:
            pass

    def _worker_loop() -> None:
        while True:
            try:
                claimed_resp = _post_json(
                    f"{api_base}/api/ci/approvals/tasks/claim",
                    {"kinds": ["discord_change", "apply_gate_patches", "trigger_jenkins"]},
                    timeout=10.0,
                )
                task = claimed_resp.get("task")
                if not task:
                    time.sleep(2.5)
                    continue

                tid = str(task.get("task_id") or "")
                kind = str(task.get("kind") or "")
                payload = task.get("payload") or {}
                result: dict = {"ok": False}

                if kind == "discord_change":
                    app_id = str(payload.get("application_id") or "")
                    itok = str(payload.get("interaction_token") or "")
                    ch_prompt = str(payload.get("prompt") or "")
                    proj = str(payload.get("project") or "archon")
                    fpath = payload.get("file_path")
                    try:
                        gen = generate_prompted_code_change(ch_prompt, project=proj, file_path=fpath, root=host_repo)
                        created = create_and_post_change_gate(
                            gen,
                            prompt=ch_prompt,
                            base_api_url=api_base,
                            application_id=app_id,
                            interaction_token=itok,
                            ci_secret=ci_secret,
                            use_local_store=False,
                        )
                        result = {"ok": True, "gate_id": created.get("gate_id")}
                    except Exception as exc:
                        result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
                        _post_discord_followup(
                            app_id,
                            itok,
                            f"Failed to generate code change: `{type(exc).__name__}: {exc}`",
                            title="Archon Change Error",
                        )

                elif kind == "apply_gate_patches":
                    try:
                        applied = apply_prompted_code_change(
                            patches_data=list(payload.get("patches") or []),
                            project=str(payload.get("project") or "archon"),
                            action=str(payload.get("action") or "accept_apply"),
                            gate_id=str(payload.get("gate_id") or ""),
                            root=host_repo,
                        )
                        result = {"ok": True, **applied}
                        files_str = ", ".join(f"`{f}`" for f in applied.get("applied_files") or [])
                        branch_note = f" on branch `{applied['branch']}`" if applied.get("branch") else ""
                        _post_discord_notice(
                            f"✅ Applied approved `/change` ({payload.get('action')}) to local workspace{branch_note}: {files_str}"
                        )
                    except Exception as exc:
                        result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
                        _post_discord_notice(
                            f"❌ Failed to apply approved `/change` to local workspace: `{type(exc).__name__}: {exc}`"
                        )

                elif kind == "trigger_jenkins":
                    try:
                        from conformance.jenkins import trigger_jenkins_build

                        proj = str(payload.get("project") or "archon")
                        bp = str(payload.get("blueprint") or "auto")
                        tpath = (
                            str(host_repo / "test_codebases" / "ecommerce_platform")
                            if proj == "ecommerce_platform"
                            else str(host_repo)
                        )
                        rs = ("clean" if proj == "ecommerce_platform" else "archon") if bp == "auto" else bp
                        ok, msg = trigger_jenkins_build(jenkins_url, tpath, rs)
                        result = {"ok": ok, "message": msg}
                    except Exception as exc:
                        result = {"ok": False, "error": str(exc)}

                if tid:
                    try:
                        _post_json(f"{api_base}/api/ci/approvals/tasks/{tid}/complete", {"result": result}, timeout=10.0)
                    except Exception:
                        pass
            except Exception:
                time.sleep(4.0)

    threading.Thread(target=_worker_loop, daemon=True, name="archon-ci-workspace-worker").start()
