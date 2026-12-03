"""FastAPI endpoints for CI/CD approval gates, WhatsApp/Discord webhooks, and workspace tasks."""

from __future__ import annotations

import hmac
import json
import os
from typing import Any, Dict, Optional
from urllib.parse import parse_qs

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse

from .discord_bot import process_discord_interaction, verify_discord_signature
from .models import ClaimTaskRequest, CompleteTaskRequest, CreateGateRequest
from .store import (
    check_ci_secret,
    claim_workspace_task,
    complete_workspace_task,
    create_gate_record,
    decide_gate_record,
    get_gate_full,
    get_gate_record,
)
from .views import render_gate_html
from .whatsapp import process_whatsapp_webhook_payload, verify_whatsapp_signature

router = APIRouter()


@router.post("")
@router.post("/")
def create_gate(
    req: CreateGateRequest,
    request: Request,
    x_archon_ci_secret: Optional[str] = Header(default=None),
):
    if not check_ci_secret(x_archon_ci_secret):
        raise HTTPException(status_code=403, detail="Invalid CI secret")
    base_url = str(request.base_url).rstrip("/")
    return create_gate_record(req, base_url=base_url)


@router.get("/whatsapp/webhook")
def whatsapp_verify(
    hub_mode: Optional[str] = Query(default=None, alias="hub.mode"),
    hub_verify_token: Optional[str] = Query(default=None, alias="hub.verify_token"),
    hub_challenge: Optional[str] = Query(default=None, alias="hub.challenge"),
):
    expected = os.getenv("WHATSAPP_VERIFY_TOKEN", "").strip()
    if (
        hub_mode == "subscribe"
        and expected
        and hub_verify_token
        and hmac.compare_digest(expected, hub_verify_token)
        and hub_challenge is not None
    ):
        return PlainTextResponse(hub_challenge)
    raise HTTPException(status_code=403, detail="Webhook verification failed")


@router.post("/whatsapp/webhook")
async def whatsapp_incoming(
    request: Request,
    x_hub_signature_256: Optional[str] = Header(default=None),
):
    raw_body = await request.body()
    app_secret = os.getenv("WHATSAPP_APP_SECRET", "").strip()
    if app_secret and not verify_whatsapp_signature(raw_body, x_hub_signature_256, app_secret):
        raise HTTPException(status_code=403, detail="Invalid WhatsApp webhook signature")
    try:
        payload = json.loads(raw_body.decode("utf-8") or "{}")
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")
    return process_whatsapp_webhook_payload(
        payload,
        allowed_phone=os.getenv("WHATSAPP_APPROVER_PHONE", "").strip() or None,
    )


@router.post("/discord/interactions")
async def discord_interactions(
    request: Request,
    background_tasks: BackgroundTasks,
    x_signature_ed25519: Optional[str] = Header(default=None),
    x_signature_timestamp: Optional[str] = Header(default=None),
):
    raw_body = await request.body()
    public_key = os.getenv("DISCORD_PUBLIC_KEY", "").strip()
    raw_ids = os.getenv("DISCORD_APPROVER_IDS", "").strip()
    if not public_key or not raw_ids:
        try:
            from conformance.discord_bridge import resolve_discord_settings

            ds = resolve_discord_settings()
            if not public_key:
                public_key = str(ds.get("public_key") or "").strip()
            if not raw_ids:
                raw_ids = str(ds.get("approver_ids") or "").strip()
        except Exception:
            pass
    if not public_key or not verify_discord_signature(
        raw_body, x_signature_ed25519, x_signature_timestamp, public_key
    ):
        raise HTTPException(status_code=401, detail="Invalid Discord request signature")
    try:
        payload = json.loads(raw_body.decode("utf-8") or "{}")
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")
    allowed_ids = {x.strip() for x in raw_ids.split(",") if x.strip()} if raw_ids else None
    req_base = str(request.base_url).rstrip("/")
    proto = (request.headers.get("x-forwarded-proto") or "").strip().lower()
    if proto == "https" and req_base.startswith("http://"):
        req_base = "https://" + req_base[len("http://") :]
    return JSONResponse(
        process_discord_interaction(
            payload,
            allowed_user_ids=allowed_ids,
            background_runner=background_tasks.add_task,
            base_url=req_base,
        )
    )


@router.post("/tasks/claim")
def claim_task_endpoint(
    req: Optional[ClaimTaskRequest] = None,
    x_archon_ci_secret: Optional[str] = Header(default=None),
):
    if not check_ci_secret(x_archon_ci_secret):
        raise HTTPException(status_code=403, detail="Invalid CI secret")
    task = claim_workspace_task(kinds=req.kinds if req else None)
    return {"task": task}


@router.post("/tasks/{task_id}/complete")
def complete_task_endpoint(
    task_id: str,
    req: CompleteTaskRequest,
    x_archon_ci_secret: Optional[str] = Header(default=None),
):
    if not check_ci_secret(x_archon_ci_secret):
        raise HTTPException(status_code=403, detail="Invalid CI secret")
    ok = complete_workspace_task(task_id, req.result)
    if not ok:
        raise HTTPException(status_code=404, detail=f"Task '{task_id}' not found")
    return {"status": "completed", "task_id": task_id}


@router.get("/{gate_id}")
def get_gate(gate_id: str, token: Optional[str] = Query(default=None)):
    code, data = get_gate_record(gate_id, token)
    if code != 200:
        raise HTTPException(status_code=code, detail=data.get("detail", "Error"))
    return data


@router.get("/{gate_id}/view")
def view_gate(gate_id: str, token: Optional[str] = Query(default=None)):
    code, data = get_gate_full(gate_id, token)
    if code != 200:
        raise HTTPException(status_code=code, detail=data.get("detail", "Error"))
    return HTMLResponse(render_gate_html(data))


@router.post("/{gate_id}/decide")
async def decide_gate(
    gate_id: str,
    request: Request,
    token: Optional[str] = Query(default=None),
    action: Optional[str] = Query(default=None),
    violation_id: Optional[str] = Query(default=None),
    actor: Optional[str] = Query(default=None),
):
    raw_body = await request.body()
    content_type = (request.headers.get("content-type") or "").lower()
    body_params: Dict[str, Any] = {}
    if raw_body:
        if "application/json" in content_type:
            try:
                parsed = json.loads(raw_body.decode("utf-8"))
                if isinstance(parsed, dict):
                    body_params = parsed
            except Exception:
                pass
        elif "application/x-www-form-urlencoded" in content_type:
            parsed_qs = parse_qs(raw_body.decode("utf-8"), keep_blank_values=True)
            body_params = {k: v[0] for k, v in parsed_qs.items() if v}

    eff_token = str(body_params.get("token") or token or "")
    eff_action = str(body_params.get("action") or action or "")
    eff_violation = body_params.get("violation_id") or violation_id
    eff_actor = body_params.get("actor") or actor

    code, data = decide_gate_record(
        gate_id=gate_id,
        token=eff_token,
        action=eff_action,
        violation_id=str(eff_violation) if eff_violation else None,
        actor=str(eff_actor) if eff_actor else None,
    )

    accept = (request.headers.get("accept") or "").lower()
    if "text/html" in accept:
        _, gate = get_gate_full(gate_id, eff_token)
        if gate and "gate_id" in gate:
            return HTMLResponse(render_gate_html(gate), status_code=200 if code == 200 else code)
    if code != 200:
        raise HTTPException(status_code=code, detail=data.get("detail", "Error"))
    return JSONResponse(data)
