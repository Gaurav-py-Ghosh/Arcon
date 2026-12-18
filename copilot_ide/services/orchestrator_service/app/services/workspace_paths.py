"""Workspace root state, host/Docker path normalization, and project discovery."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import List, Optional

from ..config import IGNORED_DIRS, WORKSPACE_ROOT

_PARENTS = Path(__file__).resolve().parents
_REPO_ROOT = _PARENTS[5] if len(_PARENTS) > 5 else WORKSPACE_ROOT
_HOST_MOUNT = Path("/mnt/c/Users")
_COMMON_HOST_SUBDIRS = (
    "Projects", "projects", "Desktop", "Documents", "repos", "code", "src", "dev", "workspace", "work",
)

ACTIVE_WORKSPACE_ROOT: Path = WORKSPACE_ROOT


def _seed_demo_and_recent_projects() -> List[str]:
    """Ensure writable demo codebase exists inside gitignored test_codebases/ and pre-populate Recent Workspaces."""
    recent: List[str] = [str(WORKSPACE_ROOT).replace("\\", "/")]
    demo_dest = WORKSPACE_ROOT / "test_codebases" / "ecommerce_platform"

    if not demo_dest.exists():
        try:
            from conformance.studio.service import normalize_target_path

            demo_src = normalize_target_path("ecommerce_platform", WORKSPACE_ROOT)
            if demo_src.exists() and demo_src.is_dir() and demo_src.resolve() != demo_dest.resolve():
                demo_dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(
                    demo_src,
                    demo_dest,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".git"),
                )
        except Exception:
            pass

    if demo_dest.exists() and demo_dest.is_dir():
        recent.append(str(demo_dest).replace("\\", "/"))

    imported_dir = WORKSPACE_ROOT / "test_codebases" / "imported"
    if imported_dir.exists() and imported_dir.is_dir():
        for entry in sorted(imported_dir.iterdir(), key=lambda p: p.name.lower()):
            if entry.is_dir() and not entry.name.startswith("."):
                recent.append(str(entry).replace("\\", "/"))

    return list(dict.fromkeys(recent))


RECENT_PROJECTS: List[str] = _seed_demo_and_recent_projects()


def get_active_workspace_root() -> Path:
    return ACTIVE_WORKSPACE_ROOT


def set_active_workspace_root(path: Path) -> None:
    global ACTIVE_WORKSPACE_ROOT
    ACTIVE_WORKSPACE_ROOT = path


def get_recent_projects() -> List[str]:
    return list(dict.fromkeys(RECENT_PROJECTS))[:10]


def add_recent_project(path_str: str) -> None:
    if path_str not in RECENT_PROJECTS:
        RECENT_PROJECTS.insert(0, path_str)


def _resolve_host_linux_path(cleaned: str) -> Optional[Path]:
    if not _HOST_MOUNT.is_dir():
        return None
    env_home = (os.getenv("HOST_USERS_DIR") or "").strip().replace("\\", "/").rstrip("/")
    if env_home.startswith("/") and (cleaned == env_home or cleaned.startswith(env_home + "/")):
        rel = cleaned[len(env_home):].lstrip("/")
        return (_HOST_MOUNT / rel) if rel else _HOST_MOUNT
    if cleaned == "~" or cleaned.startswith("~/"):
        rel = cleaned[1:].lstrip("/")
        return (_HOST_MOUNT / rel) if rel else _HOST_MOUNT
    if cleaned.startswith("/home/") or cleaned.startswith("/Users/"):
        parts = cleaned.strip("/").split("/")
        if len(parts) >= 2:
            cand_home = _HOST_MOUNT / "/".join(parts[2:]) if len(parts) > 2 else _HOST_MOUNT
            cand_parent = _HOST_MOUNT / "/".join(parts[1:])
            for cand in (cand_home, cand_parent):
                if cand.exists():
                    return cand
            return cand_home
    return None


def _find_folder_by_name(name_clean: str) -> Optional[Path]:
    if not name_clean:
        return None
    home = Path.home()
    candidates: List[Path] = [
        ACTIVE_WORKSPACE_ROOT / name_clean,
        WORKSPACE_ROOT / "test_codebases" / name_clean,
        WORKSPACE_ROOT / "targets" / name_clean,
        WORKSPACE_ROOT / name_clean,
        _REPO_ROOT / "test_codebases" / name_clean,
        _REPO_ROOT / name_clean,
        home / name_clean,
        Path("/archon_repo") / name_clean,
    ]
    for sub in _COMMON_HOST_SUBDIRS:
        candidates.append(home / sub / name_clean)
    if _HOST_MOUNT.is_dir():
        candidates.append(_HOST_MOUNT / name_clean)
        for sub in _COMMON_HOST_SUBDIRS:
            candidates.append(_HOST_MOUNT / sub / name_clean)
    for c in candidates:
        if c.exists() and c.is_dir():
            return c.resolve()

    walk_roots = [WORKSPACE_ROOT]
    if _HOST_MOUNT.is_dir():
        walk_roots.append(_HOST_MOUNT)
    home_projects = home / "Projects"
    if home_projects.is_dir() and home_projects.resolve() != WORKSPACE_ROOT.resolve():
        walk_roots.append(home_projects)
    for base in walk_roots:
        base_str = str(base)
        for root, dirs, _ in os.walk(base_str):
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in IGNORED_DIRS)
            depth = root[len(base_str):].count(os.sep)
            if depth > 2:
                dirs.clear()
                continue
            if name_clean in dirs:
                found_p = Path(root) / name_clean
                if found_p.is_dir():
                    return found_p.resolve()
    return None


def normalize_workspace_path(p_str: str) -> Path:
    cleaned = p_str.strip().replace("\\", "/")

    if cleaned.lower().startswith("/mnt/") and len(cleaned) >= 7 and cleaned[6] == ":":
        drive = cleaned[5].lower()
        rest = cleaned[7:].lstrip("/")
        cleaned = f"{drive}:/{rest}"
    elif cleaned.lower().startswith("/mnt/") and len(cleaned) >= 6 and cleaned[5] == "/":
        drive = cleaned[4].lower()
        rest = cleaned[6:].lstrip("/")
        cleaned = f"/mnt/{drive}/{rest}"

    clean_lower = cleaned.lower().rstrip("/")

    if len(cleaned) >= 2 and cleaned[1] == ":":
        drive = cleaned[0].lower()
        rest = cleaned[2:].lstrip("/")
        if os.name != "nt":
            if os.path.exists(f"/mnt/{drive}"):
                return Path(f"/mnt/{drive}/{rest}").resolve() if rest else Path(f"/mnt/{drive}").resolve()
            if os.path.exists("/workspace"):
                if not rest or rest.lower() == "aidev":
                    return Path("/workspace").resolve()
                return (Path("/workspace") / rest).resolve()
        return Path(cleaned).resolve()

    if os.path.exists("/workspace"):
        if clean_lower in ["", ".", "./", "/workspace", "d:/aidev", "/mnt/d/aidev", "aidev"]:
            return Path("/workspace").resolve()
        if clean_lower.startswith("/mnt/d/aidev/"):
            sub = cleaned[13:].lstrip("/")
            return (Path("/workspace") / sub).resolve()
        if clean_lower.startswith("d:/aidev/"):
            sub = cleaned[9:].lstrip("/")
            return (Path("/workspace") / sub).resolve()
        if clean_lower.startswith("/workspace/"):
            sub = cleaned[11:].lstrip("/")
            return (Path("/workspace") / sub).resolve()

    if os.name != "nt" and clean_lower.startswith("/mnt/"):
        if os.path.exists(cleaned):
            return Path(cleaned).resolve()
        if os.path.exists("/workspace") and "aidev" in clean_lower:
            idx = clean_lower.find("aidev")
            sub = cleaned[idx + 5:].lstrip("/")
            return (Path("/workspace") / sub).resolve() if sub else Path("/workspace").resolve()

    if cleaned == "~" or cleaned.startswith("~/"):
        if _HOST_MOUNT.is_dir():
            host_resolved = _resolve_host_linux_path(cleaned)
            if host_resolved is not None and host_resolved.exists():
                return host_resolved.resolve()
        return Path(cleaned).expanduser().resolve()

    if not Path(cleaned).exists():
        host_resolved = _resolve_host_linux_path(cleaned)
        if host_resolved is not None and host_resolved.exists():
            return host_resolved.resolve()

    p = Path(cleaned)
    if not p.is_absolute() and not cleaned.startswith("/"):
        cand = (ACTIVE_WORKSPACE_ROOT / cleaned).resolve()
        if cand.exists():
            return cand
        fallback_roots: List[Path] = [WORKSPACE_ROOT, _REPO_ROOT, Path("/archon_repo"), WORKSPACE_ROOT.parent]
        if _HOST_MOUNT.is_dir():
            fallback_roots.append(_HOST_MOUNT)
        for fallback_root in fallback_roots:
            if (fallback_root / cleaned).exists():
                return (fallback_root / cleaned).resolve()
        if "/" not in cleaned and cleaned not in (".", ".."):
            found = _find_folder_by_name(cleaned)
            if found is not None:
                return found
        return cand
    return p.resolve()


def resolve_file_or_workspace_path(path_str: str) -> Path:
    """Resolve a relative or absolute file path anywhere on mounted drives or workspace root."""
    cleaned = path_str.strip().replace("\\", "/")
    if (len(cleaned) >= 2 and cleaned[1] == ":") or cleaned.startswith("/mnt/") or cleaned.startswith("/workspace"):
        return normalize_workspace_path(cleaned)
    return (ACTIVE_WORKSPACE_ROOT / cleaned).resolve()


def get_active_git_branch(directory: Path) -> str:
    """Return the live git branch of the directory or 'main' if unavailable."""
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=str(directory),
            capture_output=True,
            text=True,
            timeout=2.0,
        )
        if res.returncode == 0:
            branch = res.stdout.strip()
            if branch:
                return branch
    except Exception:
        pass
    return "main"
