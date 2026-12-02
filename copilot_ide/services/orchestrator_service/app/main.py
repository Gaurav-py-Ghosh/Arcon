"""Archon Copilot Orchestrator Gateway entry point."""

import subprocess

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .ci_approvals import router as ci_approval_router, start_ci_workspace_worker
from .routers.agent import router as agent_router
from .routers.cloud_models import router as cloud_models_router
from .routers.conformance import router as conformance_router
from .routers.github import router as github_router
from .routers.health_rag import router as health_rag_router
from .routers.terminal import router as terminal_router
from .routers.workspace import router as workspace_router

app = FastAPI(
    title="Archon Copilot Orchestrator Gateway",
    version="1.0.0",
    description="Smart multi-model routing, prompt synthesis, workspace explorer, and IDE Archon Copilot Agent",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def ensure_git_safe_directory():
    """Ensure Git safe.directory '*' is configured and start remote CI task worker."""
    try:
        subprocess.run(["git", "config", "--global", "--add", "safe.directory", "*"], check=False)
    except Exception:
        pass
    start_ci_workspace_worker()


app.include_router(conformance_router, prefix="/api/conformance", tags=["conformance"])
app.include_router(ci_approval_router, prefix="/api/ci/approvals", tags=["ci-approvals"])
app.include_router(health_rag_router)
app.include_router(workspace_router)
app.include_router(terminal_router)
app.include_router(github_router)
app.include_router(agent_router)
app.include_router(cloud_models_router)
