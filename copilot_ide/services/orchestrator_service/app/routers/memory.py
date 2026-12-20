"""Per-user persistent memory routes: workspace state, recent repos, tabs, chats, and studio snapshots."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from ..services.auth_deps import require_user
from ..services.memory_db import (
    clear_user_memory,
    delete_chat_thread,
    delete_recent_project,
    delete_studio_snapshot,
    get_chat_thread,
    get_memory_summary,
    get_studio_snapshot,
    get_user_memory,
    list_chat_threads,
    list_recent_projects,
    list_studio_snapshots,
    patch_user_memory,
    save_studio_snapshot,
    update_project_tabs,
    upsert_chat_thread,
    upsert_recent_project,
)

router = APIRouter(prefix="/api/memory", tags=["memory"])

_VALID_STUDIOS = {"architect", "conformance"}


class MemoryStatePatchRequest(BaseModel):
    last_project_path: Optional[str] = None
    last_project_name: Optional[str] = None
    last_project_kind: Optional[str] = None
    last_github_repo: Optional[Dict[str, Any]] = None
    last_studio_route: Optional[str] = None
    selected_model: Optional[str] = None
    permission_mode: Optional[str] = None
    editor_prefs: Optional[Dict[str, Any]] = None
    ui_prefs: Optional[Dict[str, Any]] = None


class UpsertRecentProjectRequest(BaseModel):
    project_key: str
    project_path: str
    project_name: str = ""
    kind: str = "local"
    git_branch: str = "main"
    github_meta: Optional[Dict[str, Any]] = None
    open_tabs: Optional[List[str]] = None
    active_tab_path: Optional[str] = None
    set_as_last: bool = True


class UpdateProjectTabsRequest(BaseModel):
    project_key: str
    open_tabs: List[str] = Field(default_factory=list)
    active_tab_path: str = ""


class UpsertChatThreadRequest(BaseModel):
    project_key: str
    title: str = ""
    messages: List[Dict[str, Any]] = Field(default_factory=list)


class SaveStudioSnapshotRequest(BaseModel):
    snapshot_key: str = "latest"
    title: str = ""
    payload: Dict[str, Any] = Field(default_factory=dict)


def _validate_studio(studio: str) -> str:
    clean = (studio or "").strip().lower()
    if clean not in _VALID_STUDIOS:
        raise HTTPException(status_code=400, detail=f"Unsupported studio '{studio}'.")
    return clean


@router.get("/bootstrap")
def get_memory_bootstrap(user: dict = Depends(require_user)):
    uid = user["id"]
    return {
        "memory": get_user_memory(uid),
        "recent_projects": list_recent_projects(uid),
        "summary": get_memory_summary(uid),
    }


@router.patch("/state")
def update_memory_state(req: MemoryStatePatchRequest, user: dict = Depends(require_user)):
    patch = req.model_dump(exclude_unset=True)
    updated = patch_user_memory(user["id"], patch)
    return {"memory": updated}


@router.get("/projects")
def get_user_recent_projects(user: dict = Depends(require_user)):
    return {"recent_projects": list_recent_projects(user["id"])}


@router.put("/projects")
def put_user_recent_project(req: UpsertRecentProjectRequest, user: dict = Depends(require_user)):
    if not req.project_key.strip() or not req.project_path.strip():
        raise HTTPException(status_code=400, detail="project_key and project_path are required.")
    saved = upsert_recent_project(
        user["id"],
        project_key=req.project_key,
        project_path=req.project_path,
        project_name=req.project_name,
        kind=req.kind,
        git_branch=req.git_branch,
        github_meta=req.github_meta,
        open_tabs=req.open_tabs,
        active_tab_path=req.active_tab_path,
        set_as_last=req.set_as_last,
    )
    return {
        "project": saved,
        "recent_projects": list_recent_projects(user["id"]),
        "memory": get_user_memory(user["id"]),
    }


@router.put("/projects/tabs")
def put_project_tabs(req: UpdateProjectTabsRequest, user: dict = Depends(require_user)):
    if not req.project_key.strip():
        raise HTTPException(status_code=400, detail="project_key is required.")
    updated = update_project_tabs(user["id"], req.project_key, req.open_tabs, req.active_tab_path)
    if updated is None:
        raise HTTPException(status_code=404, detail="Project not found in recent projects.")
    return {"project": updated}


@router.delete("/projects")
def remove_user_recent_project(
    project_key: str = Query(..., min_length=1),
    user: dict = Depends(require_user),
):
    deleted = delete_recent_project(user["id"], project_key)
    if not deleted:
        raise HTTPException(status_code=404, detail="Project not found.")
    return {"status": "deleted", "recent_projects": list_recent_projects(user["id"])}


@router.get("/chats")
def get_user_chat_threads(
    project_key: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    user: dict = Depends(require_user),
):
    return {"threads": list_chat_threads(user["id"], project_key=project_key, limit=limit)}


@router.get("/chats/{thread_id}")
def get_user_chat_thread(thread_id: str, user: dict = Depends(require_user)):
    thread = get_chat_thread(user["id"], thread_id)
    if thread is None:
        raise HTTPException(status_code=404, detail="Chat thread not found.")
    return {"thread": thread}


@router.put("/chats/{thread_id}")
def put_user_chat_thread(
    thread_id: str,
    req: UpsertChatThreadRequest,
    user: dict = Depends(require_user),
):
    try:
        thread = upsert_chat_thread(
            user["id"],
            thread_id,
            project_key=req.project_key,
            title=req.title,
            messages=req.messages,
        )
    except PermissionError:
        raise HTTPException(status_code=403, detail="Access denied.")
    return {"thread": thread}


@router.delete("/chats/{thread_id}")
def remove_user_chat_thread(thread_id: str, user: dict = Depends(require_user)):
    deleted = delete_chat_thread(user["id"], thread_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Chat thread not found.")
    return {"status": "deleted"}


@router.get("/studio/{studio}")
def get_user_studio_memory(studio: str, user: dict = Depends(require_user)):
    clean = _validate_studio(studio)
    return {
        "latest": get_studio_snapshot(user["id"], clean, "latest"),
        "history": list_studio_snapshots(user["id"], clean),
    }


@router.put("/studio/{studio}")
def put_user_studio_memory(
    studio: str,
    req: SaveStudioSnapshotRequest,
    user: dict = Depends(require_user),
):
    clean = _validate_studio(studio)
    snap = save_studio_snapshot(
        user["id"],
        clean,
        payload=req.payload,
        snapshot_key=req.snapshot_key or "latest",
        title=req.title or "",
    )
    return {"snapshot": snap}


@router.delete("/studio/{studio}/{snapshot_key}")
def remove_user_studio_memory(
    studio: str,
    snapshot_key: str,
    user: dict = Depends(require_user),
):
    clean = _validate_studio(studio)
    deleted = delete_studio_snapshot(user["id"], clean, snapshot_key)
    if not deleted:
        raise HTTPException(status_code=404, detail="Snapshot not found.")
    return {"status": "deleted"}


@router.delete("/all")
def wipe_user_memory(user: dict = Depends(require_user)):
    return clear_user_memory(user["id"])
