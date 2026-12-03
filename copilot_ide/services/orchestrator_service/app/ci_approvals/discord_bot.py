"""Discord Interactions signature verification, `/ask`, `/audit`, `/change`, and sandbox heal."""

from __future__ import annotations

import json
import os
import re
import secrets
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .store import claim_workspace_task, complete_workspace_task, decide_gate_record, enqueue_workspace_task

_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "what", "where", "when", "which",
    "how", "does", "about", "into", "your", "have", "are", "was", "were", "can", "you",
    "code", "codebase", "archon", "file", "files", "tell", "explain", "show", "find", "work",
}

_BLUEPRINT_SHORTCUTS = {
    "workspace": "workspace",
    "clean": "clean_architecture",
    "archon": "archon_architecture",
    "mvc": "mvc_architecture",
    "layered": "layered_architecture",
}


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


def _resolve_codebase_root(root: Optional[Path] = None) -> Path:
    if root is not None:
        return Path(root).resolve()
    env_repo = (os.getenv("ARCHON_HOST_REPO") or "").strip()
    candidates: List[Path] = []
    if env_repo:
        candidates.append(Path(env_repo))
    candidates.extend([Path("/archon_workspace"), Path("/app"), Path("/workspace")])
    for cand in candidates:
        if (cand / "conformance" / "extraction.py").is_file() and (cand / "conformance" / "schemas.py").is_file():
            return cand.resolve()
    for parent in Path(__file__).resolve().parents:
        if (parent / "conformance" / "extraction.py").is_file() and (parent / "conformance" / "schemas.py").is_file():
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
        base / "cli",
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
        from conformance.layer_matching import resolve_layer_mapping
        from conformance.studio.service import ConformanceService, resolve_scan_dir

        if gh:
            target_dir = resolve_scan_dir(gh, base, fetch=True)
            target_key = gh if len(gh) <= 48 else gh[-48:]
            default_bp = "clean_architecture"
        elif proj_key == "ecommerce_platform":
            target_dir = base / "test_codebases" / "ecommerce_platform"
            target_key = "ecommerce_platform"
            default_bp = "clean_architecture"
        elif proj_key == "workspace":
            ws_env = (os.getenv("WORKSPACE_ROOT") or "").strip()
            target_dir = Path(ws_env).resolve() if ws_env and Path(ws_env).is_dir() else base
            target_key = "workspace" if target_dir != base else "archon"
            default_bp = "workspace" if (target_dir / ".archon" / "ruleset.json").is_file() else (
                "archon_architecture" if target_dir == base else "clean_architecture"
            )
        else:
            target_dir = base
            target_key = "archon"
            default_bp = "archon_architecture"

        bp_id = _BLUEPRINT_SHORTCUTS.get(bp_arg, bp_arg) if bp_arg != "auto" else default_bp
        service = ConformanceService(str(base))

        if target_dir.resolve() == base.resolve() and bp_id == "archon_architecture":
            ruleset = json.loads((base / "conformance" / "fixtures" / "archon_architecture.json").read_text(encoding="utf-8"))
            raw_deps = extract_project_dependencies(
                str(base),
                exclude_dirs=["test_codebases", "tests", "copilot_ide", "experiments", "kube-pred", "jenkins", "generation"],
            )
            G = build_dependency_graph(raw_deps)
            internal = [n for n, d in G.nodes(data=True) if d.get("node_type") == "internal" or d.get("type") == "internal"]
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
    elif target_key == "workspace":
        ws_env = (os.getenv("WORKSPACE_ROOT") or "").strip()
        target_dir = Path(ws_env).resolve() if ws_env and Path(ws_env).is_dir() else base
    elif target_key == "archon":
        target_dir = base
    else:
        from conformance.studio.service import resolve_scan_dir

        target_dir = resolve_scan_dir(target_key, base, fetch=False)

    try:
        from cli.heal_ci import run_headless_heal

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


def _default_interaction_project() -> str:
    ws_env = (os.getenv("WORKSPACE_ROOT") or "").strip()
    if ws_env and Path(ws_env).is_dir():
        if Path(ws_env).resolve() != _resolve_codebase_root(None).resolve():
            return "workspace"
    return "archon"


def process_discord_interaction(
    payload: Dict[str, Any],
    allowed_user_ids: Optional[set[str]] = None,
    background_runner: Optional[Callable[..., Any]] = None,
    base_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Process Discord Interactions endpoint payloads (PING, slash commands, and button clicks)."""
    from .prompted_changes import create_and_post_change_gate, generate_prompted_code_change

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
            project = str(opts.get("project") or _default_interaction_project())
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
            project = str(opts.get("project") or _default_interaction_project()).strip() or "archon"
            file_path = str(opts.get("file_path") or "").strip() or None
            if not change_prompt:
                return {"type": 4, "data": {"content": "Please provide a `prompt` describing the change.", "flags": 64}}

            resolved_base = (
                base_url
                or os.getenv("APPROVAL_API_URL")
                or "https://archon-api.gentlemushroom-d7227a19.uaenorth.azurecontainerapps.io"
            ).rstrip("/")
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

            def _run_change_fallback(
                tid: str, ch_prompt: str, proj: str, fpath: Optional[str], b_url: str, aid: str, tok: str
            ) -> None:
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
                    _post_discord_followup(
                        aid,
                        tok,
                        f"Failed to generate code change: `{type(exc).__name__}: {exc}`",
                        title="Archon Change Error",
                    )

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
