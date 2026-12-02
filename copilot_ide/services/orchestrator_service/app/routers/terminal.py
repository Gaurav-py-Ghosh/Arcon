"""Container fallback shell execution route."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel

from ..services.workspace_paths import (
    add_recent_project,
    get_active_git_branch,
    get_active_workspace_root,
    normalize_workspace_path,
    set_active_workspace_root,
)

router = APIRouter(prefix="/api/terminal", tags=["terminal"])


class TerminalExecRequest(BaseModel):
    command: str
    cwd: Optional[str] = None
    terminal_id: Optional[str] = "term-1"


@router.post("/exec")
async def terminal_exec(req: TerminalExecRequest):
    """Execute a shell command in the active workspace directory context."""
    active_root = get_active_workspace_root()
    raw_cmd = req.command.strip()
    cwd_str = str(active_root).replace("\\", "/")

    if not raw_cmd:
        return {"stdout": "", "stderr": "", "exit_code": 0, "cwd": cwd_str}

    if raw_cmd == "cd" or raw_cmd.startswith("cd "):
        parts = raw_cmd.split(maxsplit=1)
        target_dir_str = parts[1].strip() if len(parts) > 1 else "~"
        if target_dir_str == "~":
            new_dir = Path.home()
        elif target_dir_str.startswith("/"):
            new_dir = Path(target_dir_str).resolve()
        elif len(target_dir_str) >= 2 and target_dir_str[1] == ":":
            new_dir = normalize_workspace_path(target_dir_str)
        else:
            new_dir = (active_root / target_dir_str).resolve()

        if new_dir.exists() and new_dir.is_dir():
            set_active_workspace_root(new_dir)
            new_cwd = str(new_dir).replace("\\", "/")
            add_recent_project(new_cwd)
            return {
                "stdout": f"Changed working directory to {new_dir}\n",
                "stderr": "",
                "exit_code": 0,
                "cwd": new_cwd,
                "project_name": new_dir.name,
                "git_branch": get_active_git_branch(new_dir),
            }
        return {
            "stdout": "",
            "stderr": f"cd: no such file or directory: {target_dir_str}\n",
            "exit_code": 1,
            "cwd": cwd_str,
        }

    try:
        shell_cmd = ["bash", "-c", raw_cmd] if os.name != "nt" else ["cmd.exe", "/c", raw_cmd]
        process = await asyncio.create_subprocess_exec(
            *shell_cmd,
            cwd=str(active_root),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(process.communicate(), timeout=45.0)
            stdout_str = stdout_bytes.decode("utf-8", errors="replace")
            stderr_str = stderr_bytes.decode("utf-8", errors="replace")
            return {
                "stdout": stdout_str,
                "stderr": stderr_str,
                "exit_code": process.returncode if process.returncode is not None else 0,
                "cwd": str(active_root).replace("\\", "/"),
            }
        except asyncio.TimeoutError:
            try:
                process.kill()
            except Exception:
                pass
            return {
                "stdout": "",
                "stderr": "Command execution timed out (45s limit)\n",
                "exit_code": 124,
                "cwd": cwd_str,
            }
    except Exception as e:
        return {
            "stdout": "",
            "stderr": f"Execution error: {str(e)}\n",
            "exit_code": 1,
            "cwd": cwd_str,
        }
