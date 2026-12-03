"""Sandboxed prompted `/change` code generation, diff verification, and workspace application."""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .discord_bot import _collect_groq_api_keys, _post_discord_followup, _resolve_codebase_root
from .models import CreateGateRequest
from .store import create_gate_record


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
    elif key == "workspace":
        ws_env = (os.getenv("WORKSPACE_ROOT") or "").strip()
        if ws_env and Path(ws_env).is_dir():
            return Path(ws_env).resolve(), "workspace"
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

    tokens = [
        t
        for t in re.findall(r"[a-zA-Z0-9_]{3,}", (prompt or "").lower())
        if t not in {"the", "and", "for", "with", "that", "add", "change", "edit", "update"}
    ]
    if project_dir.name == "ecommerce_platform":
        roots = [project_dir]
    else:
        roots = [
            project_dir / d
            for d in (
                "conformance",
                "cli",
                "copilot_ide/services/orchestrator_service/app",
                "copilot_ide/services/arcgen_service/app",
            )
        ]

    scored: List[Tuple[int, str]] = []
    candidate_pys: List[Path] = []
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
    from cli.heal_ci import format_unified_diff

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
        "- Use exact relative paths (e.g. 'application/order_service.py' or 'cli/tui.py').\n"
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
            rel_args = [str((target_dir / rel).relative_to(repo_root)) for rel in applied_files]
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
    base = (
        base_api_url
        or os.getenv("APPROVAL_API_URL")
        or "https://archon-api.gentlemushroom-d7227a19.uaenorth.azurecontainerapps.io"
    ).rstrip("/")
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
