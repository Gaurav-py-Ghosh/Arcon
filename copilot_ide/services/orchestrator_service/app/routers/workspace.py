"""Workspace project explorer, file CRUD, and SCIP Knowledge Graph indexing routes."""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..config import IGNORED_DIRS, RAG_SERVICE_URL, WORKSPACE_ROOT
from ..services.github_workspace import GitHubWorkspaceClient
from ..services.knowledge_graph import (
    collect_workspace_code_files,
    extract_scip_with_fallback,
    get_active_knowledge_graph,
    set_active_knowledge_graph,
    set_active_scip_chunks,
)
from ..services.memory_db import list_recent_projects as db_list_recent_projects
from ..services.memory_db import upsert_recent_project as db_upsert_recent_project
from ..services.workspace_paths import (
    _find_folder_by_name,
    add_recent_project,
    get_active_git_branch,
    get_active_workspace_root,
    get_recent_projects,
    normalize_workspace_path,
    resolve_file_or_workspace_path,
    set_active_workspace_root,
)

router = APIRouter(prefix="/api/workspace", tags=["workspace"])

_HIDDEN_SECRET_FILES = {
    ".DS_Store",
    "Thumbs.db",
    "id_rsa",
    "id_rsa.pub",
    "id_ed25519",
    "id_ed25519.pub",
    ".env",
    ".env.local",
}
_HIDDEN_SUFFIXES = (".pyc", ".tmp", ".swp", ".pem", ".key")


class OpenProjectRequest(BaseModel):
    path: str
    create_if_missing: Optional[bool] = False


class UploadFolderFileItem(BaseModel):
    path: str
    content: str


class UploadFolderRequest(BaseModel):
    project_name: str
    files: List[UploadFolderFileItem] = Field(default_factory=list)


class IndexCodebaseRequest(BaseModel):
    workspace_path: Optional[str] = None
    is_github: Optional[bool] = False
    github_owner: Optional[str] = None
    github_repo: Optional[str] = None
    github_branch: Optional[str] = "main"
    github_token: Optional[str] = None


class FileContentRequest(BaseModel):
    path: str
    content: Optional[str] = None


class CreateFileRequest(BaseModel):
    path: str
    is_directory: bool = False


class DeleteItemRequest(BaseModel):
    path: str


class RenameItemRequest(BaseModel):
    old_path: str
    new_path: str


@router.get("/projects")
def get_workspace_projects(request: Request):
    """Return current active project, recent projects list, and live git branch."""
    active = get_active_workspace_root()
    server_recent = get_recent_projects()
    user = getattr(request.state, "user", None)
    if user:
        try:
            user_rows = db_list_recent_projects(user["id"], limit=20)
            user_paths = [
                str(r.get("project_path") or "").replace("\\", "/")
                for r in user_rows
                if r.get("kind") in ("local", "uploaded") and r.get("project_path")
            ]
            merged_recent = list(dict.fromkeys(user_paths + server_recent))[:20]
        except Exception:
            merged_recent = server_recent
    else:
        merged_recent = server_recent

    return {
        "current_project": active.name,
        "project_path": str(active).replace("\\", "/"),
        "git_branch": get_active_git_branch(active),
        "recent_projects": merged_recent,
    }


@router.post("/open-project")
def open_workspace_project(req: OpenProjectRequest, request: Request):
    """Open any folder/directory or GitHub URL as the active IDE project root."""
    raw_p = req.path.strip()
    slug = None
    if "github.com/" in raw_p:
        parts = raw_p.split("github.com/")[-1].strip("/").split("/")
        if len(parts) >= 2:
            slug = f"{parts[0]}/{parts[1].replace('.git', '')}"
    elif raw_p.startswith("gh:"):
        slug = raw_p[3:].strip("/")

    user = getattr(request.state, "user", None)

    if slug:
        from conformance.studio.github_import import import_github_repo

        cloned_dir = import_github_repo(slug, WORKSPACE_ROOT)
        set_active_workspace_root(cloned_dir)
        normalized_path = str(cloned_dir).replace("\\", "/")
        branch = get_active_git_branch(cloned_dir)
        add_recent_project(normalized_path)
        if user:
            try:
                db_upsert_recent_project(
                    user["id"],
                    project_key=f"github:{slug}",
                    project_path=normalized_path,
                    project_name=slug,
                    kind="github",
                    git_branch=branch,
                    set_as_last=True,
                )
            except Exception:
                pass
        return {
            "status": "success",
            "current_project": slug,
            "project_path": normalized_path,
            "git_branch": branch,
            "recent_projects": get_recent_projects(),
        }

    target_path = normalize_workspace_path(req.path)
    if not target_path.exists():
        if req.create_if_missing:
            target_path.mkdir(parents=True, exist_ok=True)
            readme_file = target_path / "README.md"
            if not readme_file.exists():
                readme_file.write_text(
                    f"# {target_path.name}\n\nInitialized with Archon Copilot.\n",
                    encoding="utf-8",
                )
        else:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Directory not found on server: {req.path}. "
                    "On the hosted cloud deployment, click Browse to upload a folder from your computer, "
                    "paste a GitHub URL, or run 'archon ui' locally."
                ),
            )
    elif not target_path.is_dir():
        raise HTTPException(status_code=400, detail=f"Path is not a directory: {req.path}")

    set_active_workspace_root(target_path)
    normalized_path = str(target_path).replace("\\", "/")
    branch = get_active_git_branch(target_path)
    add_recent_project(normalized_path)
    if user:
        try:
            db_upsert_recent_project(
                user["id"],
                project_key=normalized_path,
                project_path=normalized_path,
                project_name=target_path.name,
                kind="local",
                git_branch=branch,
                set_as_last=True,
            )
        except Exception:
            pass

    try:
        subprocess.run(["git", "config", "--global", "--add", "safe.directory", "*"], check=False)
    except Exception:
        pass

    return {
        "status": "success",
        "current_project": target_path.name,
        "project_path": normalized_path,
        "git_branch": branch,
        "recent_projects": get_recent_projects(),
    }


@router.post("/upload-folder")
def upload_workspace_folder(req: UploadFolderRequest, request: Request):
    """Upload a local project folder from the browser onto the hosted server as the active workspace."""
    if not req.files:
        raise HTTPException(status_code=400, detail="No text files were provided in the uploaded folder.")
    if len(req.files) > 500:
        raise HTTPException(status_code=400, detail="Too many files (max 500 text files per upload).")

    raw_name = (req.project_name or "").strip()
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "_", raw_name).strip("._-") or "uploaded_project"
    dest_dir = (WORKSPACE_ROOT / "test_codebases" / "uploaded" / slug).resolve()
    base_dir = (WORKSPACE_ROOT / "test_codebases" / "uploaded").resolve()
    try:
        dest_dir.relative_to(base_dir)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid project name.")

    max_file_bytes = 1024 * 1024
    max_total_bytes = 20 * 1024 * 1024
    total_bytes = 0
    valid_entries: List[tuple[Path, bytes]] = []

    for item in req.files:
        rel = (item.path or "").replace("\\", "/").lstrip("/")
        if not rel:
            continue
        parts = [p for p in rel.split("/") if p]
        if not parts:
            continue
        if any(p == ".." or p in IGNORED_DIRS or p == ".git" or p.startswith(".git") for p in parts):
            continue
        filename = parts[-1]
        if (
            filename in _HIDDEN_SECRET_FILES
            or filename.startswith(".env")
            or filename.endswith(_HIDDEN_SUFFIXES)
        ):
            continue
        encoded = (item.content or "").encode("utf-8", errors="replace")
        if len(encoded) > max_file_bytes:
            continue
        total_bytes += len(encoded)
        if total_bytes > max_total_bytes:
            raise HTTPException(status_code=413, detail="Uploaded folder exceeds the 20 MB text limit.")
        target_file = (dest_dir / Path(*parts)).resolve()
        try:
            target_file.relative_to(dest_dir)
        except ValueError:
            continue
        valid_entries.append((target_file, encoded))

    if not valid_entries:
        raise HTTPException(status_code=400, detail="No valid text/code files remained after filtering ignored files.")

    if dest_dir.exists():
        shutil.rmtree(dest_dir, ignore_errors=True)
    dest_dir.mkdir(parents=True, exist_ok=True)

    for target_file, encoded in valid_entries:
        target_file.parent.mkdir(parents=True, exist_ok=True)
        target_file.write_bytes(encoded)

    set_active_workspace_root(dest_dir)
    normalized_path = str(dest_dir).replace("\\", "/")
    branch = get_active_git_branch(dest_dir)
    add_recent_project(normalized_path)
    user = getattr(request.state, "user", None)
    if user:
        try:
            db_upsert_recent_project(
                user["id"],
                project_key=normalized_path,
                project_path=normalized_path,
                project_name=raw_name or slug,
                kind="uploaded",
                git_branch=branch,
                set_as_last=True,
            )
        except Exception:
            pass
    return {
        "status": "success",
        "current_project": raw_name or slug,
        "project_path": normalized_path,
        "git_branch": branch,
        "recent_projects": get_recent_projects(),
        "files_uploaded": len(valid_entries),
    }


@router.get("/resolve-folder")
def resolve_folder_path(name: str):
    """Given a folder name selected in OS Explorer, resolve its full path."""
    name_clean = name.strip().replace("\\", "/").rstrip("/").split("/")[-1]
    found = _find_folder_by_name(name_clean)
    if found is not None:
        return {"found": True, "path": str(found).replace("\\", "/")}
    return {"found": False, "path": name}


@router.get("/browse-directory")
def browse_directory(path: Optional[str] = None):
    """List subdirectories and files to allow visual folder/file selection."""
    target = normalize_workspace_path(path) if path else get_active_workspace_root()
    if not target.exists() or not target.is_dir():
        target = WORKSPACE_ROOT

    subdirs = []
    files = []
    try:
        for entry in os.scandir(str(target)):
            if entry.is_dir(follow_symlinks=False) and not entry.name.startswith("."):
                subdirs.append({
                    "name": entry.name,
                    "path": str(entry.path).replace("\\", "/"),
                })
            elif entry.is_file(follow_symlinks=False):
                if (
                    entry.name.startswith(".")
                    or entry.name in _HIDDEN_SECRET_FILES
                    or entry.name.endswith(_HIDDEN_SUFFIXES)
                ):
                    continue
                files.append({
                    "name": entry.name,
                    "path": str(entry.path).replace("\\", "/"),
                    "extension": Path(entry.name).suffix.lower().lstrip("."),
                })
    except Exception:
        pass

    subdirs.sort(key=lambda x: x["name"].lower())
    files.sort(key=lambda x: x["name"].lower())
    parent_path = str(target.parent).replace("\\", "/") if target.parent != target else None
    return {
        "current_path": str(target).replace("\\", "/"),
        "parent_path": parent_path,
        "directories": subdirs,
        "files": files,
    }


@router.get("/search")
def search_workspace_files(
    q: str,
    case_sensitive: bool = False,
    regex: bool = False,
    max_results: int = 200,
):
    """Full-text or regex search across the active workspace (VS Code Ctrl+Shift+F)."""
    limit = max(1, min(int(max_results), 500))
    if not q or not q.strip():
        return {"query": q, "total_matches": 0, "truncated": False, "results": []}

    pattern = None
    needle = q if case_sensitive else q.lower()
    if regex:
        flags = 0 if case_sensitive else re.IGNORECASE
        try:
            pattern = re.compile(q, flags)
        except re.error as exc:
            raise HTTPException(status_code=400, detail=f"Invalid regular expression: {exc}")

    active_root = get_active_workspace_root()
    results: List[Dict[str, Any]] = []
    truncated = False
    max_file_bytes = 512 * 1024

    try:
        for root, dirs, filenames in os.walk(active_root):
            dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS and not d.startswith("."))
            for fn in sorted(filenames):
                if fn in _HIDDEN_SECRET_FILES or fn.endswith(_HIDDEN_SUFFIXES):
                    continue
                full_path = Path(root) / fn
                try:
                    stat = full_path.stat()
                    if stat.st_size > max_file_bytes:
                        continue
                    with open(full_path, "rb") as fb:
                        head = fb.read(2048)
                    if b"\x00" in head:
                        continue
                    text = full_path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue

                rel_path = str(full_path.relative_to(active_root)).replace("\\", "/")
                for line_no, line_text in enumerate(text.splitlines(), start=1):
                    col: Optional[int] = None
                    if pattern is not None:
                        m = pattern.search(line_text)
                        if m is not None:
                            col = m.start() + 1
                    else:
                        hay = line_text if case_sensitive else line_text.lower()
                        idx = hay.find(needle)
                        if idx >= 0:
                            col = idx + 1
                    if col is not None:
                        results.append({
                            "path": rel_path,
                            "name": fn,
                            "line": line_no,
                            "col": col,
                            "preview": line_text[:240],
                        })
                        if len(results) >= limit:
                            truncated = True
                            break
                if truncated:
                    break
            if truncated:
                break
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    return {
        "query": q,
        "total_matches": len(results),
        "truncated": truncated,
        "results": results,
    }


@router.get("/graph")
def get_workspace_knowledge_graph():
    """Return the cached Knowledge Graph (nodes, edges, stats) for the active workspace."""
    return get_active_knowledge_graph()


@router.post("/index-codebase")
async def index_workspace_codebase(req: Optional[IndexCodebaseRequest] = None):
    """Extract SCIP symbols across multi-language files, build Knowledge Graph, and index into RAG."""
    start_time = time.time()
    files: List[Dict[str, str]] = []
    project_label = "workspace"
    target_root: Optional[Path] = None

    if req and req.is_github and req.github_owner and req.github_repo:
        project_label = f"{req.github_owner}/{req.github_repo}"
        client = GitHubWorkspaceClient(token=req.github_token)
        branch = req.github_branch or "main"

        try:
            tree_data = await client.get_tree(
                req.github_owner, req.github_repo, branch=branch, token=req.github_token
            )
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Failed to fetch GitHub tree: {e}")

        candidate_paths: List[str] = []

        def find_code_files(items: List[Dict[str, Any]], prefix: str = ""):
            valid_exts = {".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".json", ".yaml", ".yml", ".md"}
            for item in items:
                name = item.get("name", "")
                path = item.get("path") or f"{prefix}/{name}".lstrip("/")
                if item.get("type") in ["dir", "directory"] or item.get("is_dir") or "children" in item:
                    if name not in IGNORED_DIRS and not name.startswith("."):
                        find_code_files(item.get("children", []), path)
                else:
                    ext = os.path.splitext(name)[1].lower()
                    if ext in valid_exts and name not in [
                        ".DS_Store", "package-lock.json", "tsconfig.tsbuildinfo", "yarn.lock",
                    ]:
                        candidate_paths.append(path)

        find_code_files(tree_data)

        sem = asyncio.Semaphore(8)

        async def fetch_file(fpath: str):
            async with sem:
                try:
                    res = await client.get_file_content(
                        req.github_owner, req.github_repo, fpath, branch=branch, token=req.github_token
                    )
                    return {"path": fpath, "content": res.get("content", "")}
                except Exception:
                    return None

        fetched = await asyncio.gather(*[fetch_file(p) for p in candidate_paths[:100]])
        files = [f for f in fetched if f and f.get("content")]
    else:
        target_root = get_active_workspace_root()
        if req and req.workspace_path and req.workspace_path.strip():
            target_root = normalize_workspace_path(req.workspace_path)
            if not target_root.exists() or not target_root.is_dir():
                raise HTTPException(status_code=404, detail=f"Workspace path does not exist: {req.workspace_path}")
            set_active_workspace_root(target_root)

        project_label = target_root.name
        files = collect_workspace_code_files(target_root, max_files=150)

    if not files:
        return {
            "status": "warning",
            "message": f"No indexable code or documentation files found in {project_label}.",
            "files_scanned": 0,
            "total_chunks": 0,
            "graph": {"nodes": [], "edges": []},
        }

    try:
        scip_data = await extract_scip_with_fallback(files)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"SCIP Extraction Failed: {e}")

    chunks = scip_data.get("chunks", [])
    graph = scip_data.get("graph", {"nodes": [], "edges": []})
    stats = scip_data.get("stats", {})

    if chunks:
        set_active_scip_chunks(chunks, append=False)
        async with httpx.AsyncClient(timeout=120.0) as client:
            try:
                rag_resp = await client.post(
                    f"{RAG_SERVICE_URL}/api/ingest",
                    json={"chunks": chunks, "clear_existing": True},
                )
                if rag_resp.status_code != 200:
                    print(f"Warning: RAG ingestion responded with {rag_resp.status_code}")
            except Exception as e:
                print(f"Warning: RAG service unreachable ({e}); cached {len(chunks)} SCIP chunks locally.")

    active_graph = {
        "nodes": graph.get("nodes", []),
        "edges": graph.get("edges", []),
        "stats": stats,
        "project": project_label,
        "last_indexed": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    set_active_knowledge_graph(
        active_graph,
        target_root=None if (req and req.is_github) else target_root,
    )

    duration_ms = int((time.time() - start_time) * 1000)
    return {
        "status": "success",
        "project": project_label,
        "files_scanned": len(files),
        "endpoints_count": stats.get("endpoints", 0),
        "functions_count": stats.get("functions", 0),
        "classes_count": stats.get("classes", 0),
        "total_chunks": len(chunks),
        "graph_nodes_count": len(graph.get("nodes", [])),
        "graph_edges_count": len(graph.get("edges", [])),
        "duration_ms": duration_ms,
        "graph": active_graph,
        "stats": stats,
    }


@router.get("/tree")
def get_workspace_tree(subpath: str = ""):
    """Return a recursive file & folder tree of the active project workspace."""
    active_root = get_active_workspace_root()
    target_dir = (active_root / subpath).resolve()
    if not str(target_dir).startswith(str(active_root)):
        raise HTTPException(status_code=403, detail="Access denied")

    def build_tree(dir_path: Path, current_depth: int = 0, max_depth: int = 6):
        items = []
        if current_depth > max_depth:
            return items
        try:
            with os.scandir(dir_path) as it:
                entries = sorted(list(it), key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.lower()))
                count = 0
                for entry in entries:
                    if count >= 300:
                        break
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name in IGNORED_DIRS or entry.name.startswith("."):
                            continue
                    elif entry.is_file(follow_symlinks=False):
                        if entry.name in _HIDDEN_SECRET_FILES or entry.name.endswith(_HIDDEN_SUFFIXES):
                            continue

                    full_path = Path(entry.path)
                    rel_path = str(full_path.relative_to(active_root)).replace("\\", "/")
                    if entry.is_dir(follow_symlinks=False):
                        items.append({
                            "name": entry.name,
                            "path": rel_path,
                            "type": "directory",
                            "children": build_tree(full_path, current_depth + 1, max_depth) if current_depth < max_depth else [],
                        })
                    else:
                        ext = full_path.suffix.lower().lstrip(".")
                        items.append({
                            "name": entry.name,
                            "path": rel_path,
                            "type": "file",
                            "extension": ext,
                        })
                    count += 1
        except Exception:
            pass
        return items

    is_user_home = str(active_root).rstrip("/") in ("/mnt/c/Users", "/home") or active_root.parent == Path("/mnt/c/Users")
    return {
        "root": str(active_root.name),
        "root_path": str(active_root).replace("\\", "/"),
        "tree": build_tree(target_dir, 0, 2 if is_user_home else 6),
    }


@router.get("/all-files")
def get_all_workspace_files():
    """Return a flat list of all searchable file paths for Ctrl+P Quick Open."""
    active_root = get_active_workspace_root()
    files = []
    try:
        for root, dirs, filenames in os.walk(active_root):
            dirs[:] = [d for d in dirs if d not in IGNORED_DIRS and not d.startswith(".")]
            for fn in filenames:
                if fn in _HIDDEN_SECRET_FILES or fn.endswith(_HIDDEN_SUFFIXES):
                    continue
                full_path = Path(root) / fn
                rel_path = str(full_path.relative_to(active_root)).replace("\\", "/")
                files.append({
                    "name": fn,
                    "path": rel_path,
                    "extension": full_path.suffix.lower().lstrip("."),
                })
                if len(files) >= 1500:
                    break
            if len(files) >= 1500:
                break
    except Exception:
        pass
    return {"files": files}


@router.get("/file")
def read_workspace_file(path: str):
    """Read raw text content of a workspace file."""
    target_file = resolve_file_or_workspace_path(path)
    if not target_file.is_file():
        raise HTTPException(status_code=404, detail=f"File not found: {path}")
    try:
        with open(target_file, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
        return {"path": path, "content": content, "filename": target_file.name}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/file")
def save_workspace_file(req: FileContentRequest):
    """Save updated text content to a workspace file."""
    target_file = resolve_file_or_workspace_path(req.path)
    try:
        target_file.parent.mkdir(parents=True, exist_ok=True)
        with open(target_file, "w", encoding="utf-8") as f:
            f.write(req.content or "")
        return {"status": "success", "path": req.path, "bytes_written": len(req.content or "")}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/create")
def create_workspace_item(req: CreateFileRequest):
    """Create a new file or directory in workspace."""
    target_path = resolve_file_or_workspace_path(req.path)
    try:
        if req.is_directory:
            target_path.mkdir(parents=True, exist_ok=True)
        else:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            if not target_path.exists():
                target_path.touch()
        return {"status": "success", "path": req.path}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/delete")
def delete_workspace_item(req: DeleteItemRequest):
    """Delete a file or directory."""
    target_path = resolve_file_or_workspace_path(req.path)
    if not target_path.exists():
        raise HTTPException(status_code=404, detail="File or folder not found")

    if str(target_path) in ["/", "/mnt", "/mnt/c", "/mnt/d", "/workspace", "C:/", "D:/", "C:", "D:"]:
        raise HTTPException(status_code=403, detail="Cannot delete root system drive")

    try:
        if target_path.is_dir():
            shutil.rmtree(target_path)
        else:
            target_path.unlink()
        return {"status": "success", "path": req.path}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/rename")
def rename_workspace_item(req: RenameItemRequest):
    """Rename or move a file or directory."""
    old_target = resolve_file_or_workspace_path(req.old_path)
    new_target = resolve_file_or_workspace_path(req.new_path)

    if not old_target.exists():
        raise HTTPException(status_code=404, detail="Source file not found")
    if new_target.exists() and new_target != old_target:
        raise HTTPException(status_code=400, detail="Destination already exists")

    try:
        new_target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(old_target), str(new_target))
        return {"status": "success", "old_path": req.old_path, "new_path": req.new_path}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
