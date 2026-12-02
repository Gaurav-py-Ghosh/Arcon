"""CI/CD approval gates, WhatsApp/Discord webhooks, and remote workspace task orchestration."""

from . import discord_bot, models, prompted_changes, router as router_mod, store, views, whatsapp, worker
from .discord_bot import (
    _collect_groq_api_keys,
    _post_discord_followup,
    _resolve_codebase_root,
    _search_codebase_context,
    answer_codebase_question,
    process_discord_interaction,
    run_discord_audit_summary,
    run_discord_sandbox_heal,
    verify_discord_signature,
)
from .models import ClaimTaskRequest, CompleteTaskRequest, CreateGateRequest
from .prompted_changes import (
    apply_prompted_code_change,
    create_and_post_change_gate,
    generate_prompted_code_change,
)
from .router import router
from .store import (
    check_ci_secret,
    claim_workspace_task,
    complete_workspace_task,
    create_gate_record,
    decide_gate_record,
    enqueue_workspace_task,
    get_gate_full,
    get_gate_record,
    get_workspace_task,
    reset_gates_for_testing,
)
from .views import render_diff_html, render_gate_html
from .whatsapp import (
    normalize_phone,
    parse_whatsapp_command,
    process_whatsapp_webhook_payload,
    verify_whatsapp_signature,
)
from .worker import start_ci_workspace_worker

__all__ = [
    "ClaimTaskRequest",
    "CompleteTaskRequest",
    "CreateGateRequest",
    "answer_codebase_question",
    "apply_prompted_code_change",
    "check_ci_secret",
    "claim_workspace_task",
    "complete_workspace_task",
    "create_and_post_change_gate",
    "create_gate_record",
    "decide_gate_record",
    "discord_bot",
    "enqueue_workspace_task",
    "generate_prompted_code_change",
    "get_gate_full",
    "get_gate_record",
    "get_workspace_task",
    "models",
    "normalize_phone",
    "parse_whatsapp_command",
    "process_discord_interaction",
    "process_whatsapp_webhook_payload",
    "prompted_changes",
    "render_diff_html",
    "render_gate_html",
    "reset_gates_for_testing",
    "router",
    "router_mod",
    "run_discord_audit_summary",
    "run_discord_sandbox_heal",
    "start_ci_workspace_worker",
    "store",
    "verify_discord_signature",
    "verify_whatsapp_signature",
    "views",
    "whatsapp",
    "worker",
    "_collect_groq_api_keys",
    "_post_discord_followup",
    "_resolve_codebase_root",
    "_search_codebase_context",
]
