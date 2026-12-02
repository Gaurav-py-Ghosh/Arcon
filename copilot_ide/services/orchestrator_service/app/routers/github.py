"""Remote GitHub workspace exploration, direct file saving, and 1-click forking routes."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..config import WORKSPACE_ROOT
from ..services.github_workspace import GitHubWorkspaceClient
from ..services.workspace_paths import add_recent_project, set_active_workspace_root

router = APIRouter(prefix="/api/github", tags=["github"])


class GitHubOpenRequest(BaseModel):
    repo_url: str
    token: Optional[str] = None
    branch: Optional[str] = None


class GitHubSaveRequest(BaseModel):
    owner: str
    repo: str
    path: str
    content: str
    commit_message: Optional[str] = "Update via Archon Copilot"
    branch: str = "main"
    sha: Optional[str] = None
    token: Optional[str] = None


class GitHubForkRequest(BaseModel):
    owner: str
    repo: str
    token: str


@router.post("/open-repo")
async def github_open_repo(req: GitHubOpenRequest):
    """Open a remote GitHub repository and shallow-clone locally for AST conformance."""
    raw_url = req.repo_url.strip()
    if "github.com/" in raw_url:
        parts = raw_url.split("github.com/")[-1].strip("/").split("/")
    else:
        parts = raw_url.strip("/").split("/")

    if len(parts) < 2:
        raise HTTPException(
            status_code=400,
            detail="Invalid GitHub repository format. Use 'owner/repo' or full GitHub URL.",
        )

    owner = parts[0]
    repo = parts[1].replace(".git", "")

    client = GitHubWorkspaceClient(token=req.token)
    try:
        repo_info = await client.get_repo_info(owner, repo, token=req.token)
        branch = req.branch or repo_info.get("default_branch", "main")
        tree = await client.get_tree(owner, repo, branch=branch, token=req.token)

        cloned_path_str = None
        try:
            from conformance.studio.github_import import import_github_repo

            slug = f"{owner}/{repo}"
            cloned_dir = import_github_repo(slug, WORKSPACE_ROOT, branch=branch)
            set_active_workspace_root(cloned_dir)
            cloned_path_str = str(cloned_dir).replace("\\", "/")
            add_recent_project(cloned_path_str)
        except Exception as e:
            print(f"Warning: Local cloning of {owner}/{repo} failed: {e}")

        return {
            "status": "success",
            "repo_info": repo_info,
            "branch": branch,
            "tree": tree,
            "cloned_path": cloned_path_str,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/file")
async def github_get_file(
    owner: str,
    repo: str,
    path: str,
    branch: str = "main",
    token: Optional[str] = None,
):
    """Read a single file blob from GitHub without cloning."""
    client = GitHubWorkspaceClient(token=token)
    try:
        return await client.get_file_content(owner, repo, path, branch, token=token)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/save")
async def github_save_file(req: GitHubSaveRequest):
    """Commit updated file content directly to GitHub repository."""
    client = GitHubWorkspaceClient(token=req.token)
    try:
        return await client.save_file_content(
            owner=req.owner,
            repo=req.repo,
            path=req.path,
            content=req.content,
            commit_message=req.commit_message or f"Update {req.path} via Archon Copilot",
            branch=req.branch,
            sha=req.sha or "",
            token=req.token,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/fork")
async def github_fork_repo(req: GitHubForkRequest):
    """Fork a read-only repository to the authenticated user's account."""
    client = GitHubWorkspaceClient(token=req.token)
    try:
        return await client.fork_repo(owner=req.owner, repo=req.repo, token=req.token)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
