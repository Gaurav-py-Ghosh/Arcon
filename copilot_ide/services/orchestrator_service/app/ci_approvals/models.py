"""Pydantic request schemas for CI/CD approval gates and workspace tasks."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class CreateGateRequest(BaseModel):
    """Payload sent by Jenkins / `archon ci-gate` to register an approval gate."""

    stage: Literal["heal-control", "audit-pass", "accept-changes"]
    build_id: str = ""
    build_url: str = ""
    target: str = ""
    summary: Dict[str, Any] = Field(default_factory=dict)
    violations: List[Dict[str, Any]] = Field(default_factory=list)
    previews: List[Dict[str, Any]] = Field(default_factory=list)
    patches: List[Dict[str, Any]] = Field(default_factory=list)
    diff_text: str = ""
    public_base_url: Optional[str] = None
    source: str = "ci"
    project: str = "archon"


class ClaimTaskRequest(BaseModel):
    """Optional filter when local workspace worker polls for queued tasks."""

    kinds: Optional[List[str]] = None


class CompleteTaskRequest(BaseModel):
    """Completion payload reported by the local workspace worker."""

    result: Dict[str, Any] = Field(default_factory=dict)
