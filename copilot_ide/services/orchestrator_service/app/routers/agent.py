"""IDE Pair-Programming Agent routes (suggest-files, multi-turn streaming chat, apply-edit)."""

from __future__ import annotations

import asyncio
import json as json_module
import re
from typing import List, Optional

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ..config import DEFAULT_MODEL, RAG_SERVICE_URL, get_ollama_url
from ..services.context_suggester import suggest_context_files
from ..services.flow_tracer import FlowTracer, is_flow_query
from ..services.knowledge_graph import get_active_knowledge_graph, local_fallback_search
from ..services.llm_providers import (
    CLOUD_MODELS,
    _GROQ_LIVE_MODELS,
    _extract_provider_error,
    _gemini_endpoints,
    _gemini_key_id,
    _get_freellmapi_config,
    _get_groq_key,
    _get_omnikey_config,
    _remember_gemini_route,
    _select_gemini_error,
    _stream_openai_compatible,
    load_api_keys,
)
from ..services.workspace_paths import get_active_workspace_root, resolve_file_or_workspace_path
from .workspace import FileContentRequest

router = APIRouter(prefix="/api/agent", tags=["agent"])


class Message(BaseModel):
    role: str
    content: str


class ContextFile(BaseModel):
    path: str
    content: Optional[str] = None


class AgentChatRequest(BaseModel):
    messages: List[Message]
    active_file_path: Optional[str] = None
    active_file_content: Optional[str] = None
    context_files: Optional[List[ContextFile]] = None
    model: str = DEFAULT_MODEL
    temperature: Optional[float] = 0.2
    permission_mode: Optional[str] = None
    use_harness: bool = True


class ApplyBatchPatchItem(BaseModel):
    path: str
    after: str
    before: str = ""
    operation: str = "modify"
    summary: str = ""


class ApplyBatchRequest(BaseModel):
    patches: List[ApplyBatchPatchItem] = Field(default_factory=list)
    summary: str = ""


class UndoTurnRequest(BaseModel):
    undo_id: Optional[str] = None


class SuggestFilesRequest(BaseModel):
    prompt: str
    active_file_path: Optional[str] = None
    attached_files: Optional[List[str]] = None


@router.post("/suggest-files")
async def api_suggest_files(req: SuggestFilesRequest):
    """Evaluate developer prompt against Knowledge Graph to suggest 1-2 core context files."""
    kg = get_active_knowledge_graph()
    suggestions = await suggest_context_files(
        user_prompt=req.prompt,
        knowledge_graph=kg,
        active_file_path=req.active_file_path,
        attached_files=req.attached_files,
    )
    return {"suggestions": suggestions}


@router.post("/chat")
async def agent_chat(req: AgentChatRequest):
    """Multi-turn Copilot Agent endpoint with Hybrid RAG retrieval, active file context, and guardrails."""
    latest_user_msg = next((m.content for m in reversed(req.messages) if m.role == "user"), "").strip()

    from conformance.guardrails import inspect_prompt

    if latest_user_msg:
        guard = inspect_prompt(latest_user_msg)
        if guard.blocked:
            reason_summary = "; ".join(guard.reasons)
            refusal = (
                "I cannot fulfill this request because it triggered Archon's prompt-injection guardrail: "
                f"{reason_summary}. Please rephrase your coding or architecture request."
            )

            async def blocked_stream():
                yield f"data: {json_module.dumps({'tool_event': {'tool': 'prompt_guardrail', 'status': 'error', 'summary': f'Blocked unsafe prompt: {reason_summary}'}})}\n\n"
                yield f"data: {json_module.dumps({'token': refusal})}\n\n"
                yield f"data: {json_module.dumps({'done': True})}\n\n"

            return StreamingResponse(blocked_stream(), media_type="text/event-stream")
        if guard.risk_level == "warning":
            latest_user_msg = guard.sanitized_text.strip()

    is_greeting = latest_user_msg.lower() in [
        "hi", "hello", "hey", "sup", "greetings", "good morning", "good evening", "how are you", "who are you",
    ]

    rag_context = ""
    rag_sources_list = []
    if latest_user_msg and not is_greeting and len(latest_user_msg) > 3:
        search_data = None
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                search_resp = await client.post(
                    f"{RAG_SERVICE_URL}/api/search",
                    json={"query": latest_user_msg, "top_k": 3},
                )
                if search_resp.status_code == 200:
                    search_data = search_resp.json()
        except Exception as e:
            print(f"Warning: Agent RAG retrieval failed ({e}), trying local fallback.")

        if search_data is None:
            search_data = local_fallback_search(latest_user_msg, top_k=3)

        cross_results = search_data.get("cross_encoder", [])
        raw_chunks = [c for c in cross_results if isinstance(c, dict) and "text" in c and c.get("score") != "N/A"]

        valid_chunks = []
        top_score = None
        for c in raw_chunks:
            raw_score = str(c.get("score", "")).replace("Logit:", "").strip()
            try:
                s = float(raw_score)
            except (ValueError, TypeError):
                s = -15.0

            if s < -10.2:
                continue

            if top_score is None:
                top_score = s
                valid_chunks.append(c)
            elif (top_score - s) <= 2.2:
                valid_chunks.append(c)

        if valid_chunks:
            active_ext = ""
            if req.active_file_path and "." in req.active_file_path:
                active_ext = "." + req.active_file_path.rsplit(".", 1)[-1].lower()
            is_code_file = bool(active_ext and active_ext not in {".yaml", ".yml", ".json", ".md"})
            asks_api_spec = bool(
                re.search(
                    r"\b(api|endpoint|openapi|swagger|route|rest|http|webhook|spec|schema|curl|status code)\b",
                    latest_user_msg,
                    re.IGNORECASE,
                )
            )
            if is_code_file and not asks_api_spec:
                valid_chunks = [c for c in valid_chunks if c.get("chunk_type") == "code_symbol"]

        if valid_chunks:
            context_chunks = []
            rag_chars = 0
            for rank, c in enumerate(valid_chunks, 1):
                raw_txt = c["text"]
                chunk_type = c.get("chunk_type", "api_spec")
                file_name = c.get("file_path") or c.get("source") or "spec.yaml"
                symbol_name = c.get("symbol_name") or c.get("endpoint") or ""
                line_range = c.get("line_range") or ""

                if chunk_type == "code_symbol":
                    title = f"Code Symbol: {symbol_name}" if symbol_name else f"Code: {file_name}"
                    citation_header = f"[Code Citation #{rank}: {file_name} {line_range}]"
                else:
                    title = c.get("api_title") or "API Specification"
                    citation_header = f"[Spec Citation #{rank}: {file_name}]"

                clipped = (raw_txt[:600] + "\n...[truncated]") if len(raw_txt) > 600 else raw_txt
                entry = f"{citation_header}\n{clipped}"
                if rag_chars + len(entry) <= 1600:
                    context_chunks.append(entry)
                    rag_chars += len(entry)
                rag_sources_list.append({
                    "title": title,
                    "file": file_name,
                    "score": str(c.get("score", "0.92")),
                    "rank": c.get("rank", rank),
                    "text": raw_txt,
                    "line_range": line_range,
                    "chunk_type": chunk_type,
                })
            rag_context = "\n\n---\n\n".join(context_chunks)

    kg = get_active_knowledge_graph()
    flow_result = {"is_flow": False, "steps": [], "flow_node_ids": [], "markdown_trace": ""}
    if latest_user_msg and is_flow_query(latest_user_msg) and kg.get("nodes"):
        try:
            tracer = FlowTracer(kg)
            flow_result = tracer.trace_flow(latest_user_msg)
        except Exception as e:
            print(f"Warning: FlowTracer execution error: {e}")

    active_root = get_active_workspace_root()
    if req.use_harness and not is_greeting:
        resolved_context_files = []
        for cf in req.context_files or []:
            c_text = (cf.content or "").strip()
            if not c_text:
                try:
                    fpath = resolve_file_or_workspace_path(cf.path)
                    if fpath.is_file():
                        c_text = fpath.read_text(encoding="utf-8", errors="replace")
                except Exception:
                    pass
            resolved_context_files.append({"path": cf.path, "content": c_text})

        async def harness_stream():
            if rag_sources_list:
                yield f"data: {json_module.dumps({'rag_sources': rag_sources_list})}\n\n"
            if flow_result.get("flow_node_ids"):
                yield f"data: {json_module.dumps({'flow_sequence': flow_result['flow_node_ids'], 'flow_steps': flow_result['steps']})}\n\n"

            from conformance.agent_harness import run_agent_turn
            from conformance.platform_config import load_platform_config, load_workspace_session

            cfg = load_platform_config(workspace=active_root)
            sess = load_workspace_session(active_root)
            mode = (req.permission_mode or sess.permission_mode or cfg.permission_mode or "approval").strip()
            blueprint = sess.blueprint or "clean"
            combined_rag = rag_context
            if flow_result.get("markdown_trace"):
                combined_rag = f"{flow_result['markdown_trace']}\n\n{combined_rag}".strip()

            ev_queue: asyncio.Queue = asyncio.Queue()

            def on_event(ev: dict) -> None:
                ev_queue.put_nowait({"tool_event": ev})

            async def _runner():
                try:
                    res = await run_agent_turn(
                        workspace=active_root,
                        messages=[{"role": m.role, "content": m.content} for m in req.messages],
                        model_spec=req.model,
                        permission_mode=mode,
                        blueprint=blueprint,
                        active_file_path=req.active_file_path,
                        active_file_content=req.active_file_content,
                        context_files=resolved_context_files,
                        rag_context=combined_rag,
                        on_event=on_event,
                    )
                    await ev_queue.put({"result": res})
                except Exception as exc:
                    await ev_queue.put({"fatal": str(exc)})

            task = asyncio.create_task(_runner())
            try:
                while True:
                    item = await ev_queue.get()
                    if "tool_event" in item:
                        yield f"data: {json_module.dumps({'tool_event': item['tool_event']})}\n\n"
                        continue
                    if "fatal" in item:
                        yield f"data: {json_module.dumps({'error': item['fatal']})}\n\n"
                        break
                    res = item["result"]
                    if res.error:
                        yield f"data: {json_module.dumps({'error': res.error})}\n\n"
                        break
                    reply_text = res.reply or ""
                    for pos in range(0, len(reply_text), 240):
                        yield f"data: {json_module.dumps({'token': reply_text[pos:pos + 240]})}\n\n"
                    yield f"data: {json_module.dumps({'agent_turn': res.model_dump(mode='json')})}\n\n"
                    yield f"data: {json_module.dumps({'done': True})}\n\n"
                    break
            finally:
                if not task.done():
                    task.cancel()

        return StreamingResponse(harness_stream(), media_type="text/event-stream")

    system_prompt = """You are Archon Agent, an elite AI pair programmer and software architect embedded directly into the developer's IDE.
You write clean, modular, production-ready code with rigorous adherence to best practices.

### PAIR PROGRAMMING & CODE GENERATION RULES:
1. GREETINGS & ARCHITECTURAL / FLOW QUESTIONS:
   - If the user is greeting you (e.g. 'hi', 'hello', 'hey'), respond concisely and warmly asking what task or code they want to work on. DO NOT generate code for simple greetings.
   - If the user is asking an ARCHITECTURAL, INFORMATIONAL, or EXECUTION-FLOW question (e.g. "how do we...", "where is...", "how does...", "what happens when..."):
     - Respond directly in structured, professional markdown with clear numbered steps and bullet points.
     - DO NOT wrap conversational explanations inside a fictional script or python dictionary (e.g. do NOT create files like `describe_flow.py`).

2. NEW OR EMPTY FILES (FOR CODING TASKS ONLY):
   - ONLY when the user explicitly asks to implement, write, or generate a new file or feature, and the active editor file is EMPTY or BLANK:
   - NEVER use SEARCH/REPLACE diff blocks.
   - ALWAYS output the complete implementation inside standard fenced markdown (```python, ```typescript, etc.) and include `# filename: <filename>` at the top of the block.
   ```python
   # filename: send_twilio_sms.py
   // complete implementation
   ```

3. SURGICAL EDITING ON EXISTING FILES WITH CODE:
   - ONLY when editing, refactoring, fixing bugs, or modifying a NON-EMPTY file that already contains code:
   - Enclose your SEARCH/REPLACE diff blocks inside standard fenced markdown (```python or ```diff):
   ```python
   <<<<<<< SEARCH
   // exact lines of existing code from the file to match (including 1-2 surrounding lines)
   =======
   // updated replacement code
   >>>>>>> REPLACE
   ```
   - The SEARCH block MUST uniquely match actual lines existing in the file.
   - DELETION: To delete lines, put the exact lines in SEARCH and leave REPLACE empty.
   - ADDITION: To add code at a location, put the surrounding anchor line in SEARCH, and put the anchor line plus your new code in REPLACE.

4. STRICTLY FORBIDDEN (NEVER DO THESE):
   - NEVER output placeholder comments like `// ... rest of code ...`, `// ... unchanged ...`, `// ... (remaining code) ...`, `/* ... */`, `# ... rest remains the same ...`, or any ellipsis/abbreviation of existing code.
   - NEVER abbreviate or summarize existing code with comments like "rest of the code remains unchanged".
   - Every line in the REPLACE block must be actual, complete, executable code — never a placeholder or summary.
   - If you cannot fit the full replacement, output multiple smaller SEARCH/REPLACE blocks instead.

5. CODE QUALITY:
   - Maintain correct imports, type annotations, and robust error handling.
   - Use the retrieved API Documentation Context and Active Editor File context below to provide 100% accurate, production-ready code.

6. ARCHITECTURAL & EXECUTION-FLOW QUERIES (CRITICAL):
   - When the user asks "how do we...", "where is...", "what happens when...", or asks about the architecture or execution flow of an action (e.g. sending certificates, processing checkout, ticket triage, notifications):
   - Check the "Retrieved Enterprise Documentation" and "Discovered Codebase Architecture Flow" below.
   - If an architectural README or runtime guide is in the retrieved context (e.g. a "Runtime Flow" section in a module README): Synthesize and clearly explain that exact documented runtime flow step-by-step.
   - Ground your 4-stage execution breakdown STRICTLY in the real files discovered in the flow trace:
     - 01. UI Trigger & Button: Exact component file (<component_file>:<line>), action name, and onClick event.
     - 02. Client Request & API Route: Exact HTTP Method, route (<api_route>), and request body parameters.
     - 03. Backend Controller & Handler: Exact file path and handler function name (<handler_file>:<line>).
     - 04. Downstream Service: Exact dispatch service (<service_file>:<line>).
   - STRICTLY FORBIDDEN:
     - NEVER wrap your explanation inside a python script, function, or dictionary code block (e.g. do NOT output ```python ... ``` for architecture explanations).
     - NEVER invent fictional file paths (e.g. NEVER invent "routers/certificates.py" or "send_certificate.ts") or imaginary endpoints.
     - NEVER output placeholder comments like "// In a real application, you would use an email library like Nodemailer" or "// replace with actual logic".
     - If a file, route, or UI button does not exist in the codebase or retrieved context, explicitly state: "No existing implementation found in the repository."
"""

    if flow_result.get("markdown_trace"):
        system_prompt += f"\n\n{flow_result['markdown_trace']}\n"

    if rag_context:
        system_prompt += f"\n\n### Retrieved Enterprise API Documentation (via Hybrid RAG):\n```\n{rag_context}\n```\n"

    if req.active_file_path:
        content_stripped = (req.active_file_content or "").strip()
        if content_stripped and len(content_stripped) > 10:
            file_preview = (
                content_stripped[:15000] + "\n...[truncated]"
                if len(content_stripped) > 15000
                else content_stripped
            )
            system_prompt += f"\n\n### Current Active Editor File: `{req.active_file_path}` (Non-Empty Existing Code):\n```\n{file_preview}\n```\n"
        else:
            system_prompt += f"\n\n### Current Active Editor File: `{req.active_file_path}` (Currently EMPTY / NEW FILE - Provide complete implementation, DO NOT use SEARCH/REPLACE diffs).\n"

    if req.context_files:
        context_files_text = []
        for cf in req.context_files:
            c_text = (cf.content or "").strip()
            if not c_text:
                try:
                    fpath = resolve_file_or_workspace_path(cf.path)
                    if fpath.is_file():
                        c_text = fpath.read_text(encoding="utf-8", errors="replace").strip()
                except Exception:
                    pass
            if c_text:
                preview = c_text[:15000] + "\n...[truncated]" if len(c_text) > 15000 else c_text
                context_files_text.append(f"### Attached User Context File: `{cf.path}`\n```\n{preview}\n```")
        if context_files_text:
            system_prompt += "\n\n" + "\n\n".join(context_files_text) + "\n"

    ollama_messages = [{"role": "system", "content": system_prompt}]
    for msg in req.messages:
        content_str = msg.content.strip()
        if msg.role == "assistant" and (
            "👋 **Hello! I am Archon Agent" in content_str or "👋 Hello! I am Archon Agent" in content_str
        ):
            continue
        if content_str:
            ollama_messages.append({"role": msg.role, "content": content_str})

    async def token_stream():
        if rag_sources_list:
            yield f"data: {json_module.dumps({'rag_sources': rag_sources_list})}\n\n"

        if flow_result.get("flow_node_ids"):
            yield f"data: {json_module.dumps({'flow_sequence': flow_result['flow_node_ids'], 'flow_steps': flow_result['steps']})}\n\n"

        keys = load_api_keys()
        fl_key, fl_url, fl_model, _ = _get_freellmapi_config(keys)
        ok_key, ok_url, ok_model, _ = _get_omnikey_config(keys)
        groq_key, _ = _get_groq_key(keys)

        local_compat_url = ""
        local_compat_key = ""
        local_compat_label = ""
        ollama_base_url = get_ollama_url()
        active_ws = get_active_workspace_root()
        try:
            from conformance.platform_config import SecretStore, load_platform_config, normalize_runtime_url

            plat_cfg = load_platform_config(workspace=active_ws)
            if "ollama" in plat_cfg.local_endpoints and plat_cfg.local_endpoints["ollama"].base_url:
                ollama_base_url = normalize_runtime_url(plat_cfg.local_endpoints["ollama"].base_url)
        except Exception:
            plat_cfg = None

        cloud_provider = None
        cloud_model = req.model
        if ":" in req.model and plat_cfg is not None:
            pref, rest_m = req.model.split(":", 1)
            pref_low = pref.strip().lower()
            if pref_low in plat_cfg.local_endpoints:
                ep = plat_cfg.local_endpoints[pref_low]
                if ep.kind == "openai_compat":
                    from conformance.platform_config import SecretStore, normalize_runtime_url

                    cloud_provider = "local_openai_compat"
                    cloud_model = rest_m.strip() or ep.default_model or "default"
                    local_compat_url = f"{normalize_runtime_url(ep.base_url, '/v1')}/chat/completions"
                    local_compat_key, _ = SecretStore().get_key(f"local:{pref_low}")
                    local_compat_label = ep.name
                elif ep.kind == "ollama":
                    from conformance.platform_config import normalize_runtime_url

                    ollama_base_url = normalize_runtime_url(ep.base_url)
                    cloud_model = rest_m.strip() or ep.default_model or "gemma3:4b"

        if cloud_provider is None:
            if req.model.startswith("freellmapi:"):
                cloud_provider = "freellmapi"
                cloud_model = req.model.split(":", 1)[1].strip() or fl_model
            elif req.model.startswith("omnikey:"):
                cloud_provider = "omnikey"
                cloud_model = req.model.split(":", 1)[1].strip() or ok_model
            elif req.model.startswith("openrouter:"):
                cloud_provider = "openrouter"
                cloud_model = req.model.split(":", 1)[1].strip() or "qwen/qwen3-coder:free"
            elif req.model.startswith("groq:"):
                cloud_provider = "groq"
                cloud_model = req.model.split(":", 1)[1].strip() or "openai/gpt-oss-120b"
            else:
                for provider, models in CLOUD_MODELS.items():
                    if req.model in models:
                        cloud_provider = provider
                        break
                if not cloud_provider and req.model in _GROQ_LIVE_MODELS:
                    cloud_provider = "groq"
                elif not cloud_provider and req.model.startswith("gemini-"):
                    cloud_provider = "gemini"

        if cloud_provider == "local_openai_compat":
            active_key = "__local__"
        elif cloud_provider == "freellmapi":
            active_key = fl_key
        elif cloud_provider == "omnikey":
            active_key = ok_key
        elif cloud_provider == "groq":
            active_key = groq_key
        else:
            active_key = keys.get(cloud_provider) if cloud_provider else None

        if cloud_provider and active_key:
            api_key = "" if cloud_provider == "local_openai_compat" else active_key
            try:
                if cloud_provider in ("openai", "groq", "openrouter", "freellmapi", "local_openai_compat"):
                    if cloud_provider == "local_openai_compat":
                        endpoint = local_compat_url
                        api_key = local_compat_key
                        label = local_compat_label
                        timeout_s = 120.0
                    elif cloud_provider == "freellmapi":
                        endpoint = f"{fl_url}/chat/completions"
                        label = "FreeLLMAPI"
                        timeout_s = 90.0
                    elif cloud_provider == "openrouter":
                        endpoint = "https://openrouter.ai/api/v1/chat/completions"
                        label = "OpenRouter"
                        timeout_s = 60.0
                    elif cloud_provider == "groq":
                        endpoint = "https://api.groq.com/openai/v1/chat/completions"
                        label = "Groq"
                        timeout_s = 60.0
                    else:
                        endpoint = "https://api.openai.com/v1/chat/completions"
                        label = "OpenAI"
                        timeout_s = 60.0
                    async for event_chunk in _stream_openai_compatible(
                        endpoint=endpoint,
                        api_key=api_key,
                        model=cloud_model,
                        messages=ollama_messages,
                        temperature=req.temperature or 0.2,
                        provider_label=label,
                        timeout_s=timeout_s,
                    ):
                        yield event_chunk

                elif cloud_provider == "anthropic":
                    async with httpx.AsyncClient() as client:
                        system_content = (
                            ollama_messages[0]["content"]
                            if ollama_messages and ollama_messages[0]["role"] == "system"
                            else ""
                        )
                        chat_messages = [m for m in ollama_messages if m["role"] != "system"]
                        async with client.stream(
                            "POST",
                            "https://api.anthropic.com/v1/messages",
                            headers={
                                "x-api-key": api_key,
                                "anthropic-version": "2023-06-01",
                                "Content-Type": "application/json",
                            },
                            json={
                                "model": req.model,
                                "max_tokens": 8192,
                                "system": system_content,
                                "messages": chat_messages,
                                "stream": True,
                                "temperature": req.temperature or 0.2,
                            },
                            timeout=60.0,
                        ) as response:
                            if response.status_code != 200:
                                err_body = (await response.aread()).decode("utf-8", errors="replace")
                                yield f"data: {json_module.dumps({'error': f'Anthropic API Error ({response.status_code}): {err_body}'})}\n\n"
                                return
                            async for line in response.aiter_lines():
                                if line.startswith("data: "):
                                    try:
                                        chunk = json_module.loads(line[6:])
                                        if chunk.get("type") == "content_block_delta":
                                            token = chunk.get("delta", {}).get("text", "")
                                            if token:
                                                yield f"data: {json_module.dumps({'token': token})}\n\n"
                                    except json_module.JSONDecodeError:
                                        continue
                            yield f"data: {json_module.dumps({'done': True})}\n\n"

                elif cloud_provider == "gemini":
                    async with httpx.AsyncClient() as client:
                        system_content = (
                            ollama_messages[0]["content"]
                            if ollama_messages and ollama_messages[0]["role"] == "system"
                            else ""
                        )
                        chat_messages = [m for m in ollama_messages if m["role"] != "system"]
                        gemini_contents = [
                            {
                                "role": "user" if m["role"] == "user" else "model",
                                "parts": [{"text": m["content"]}],
                            }
                            for m in chat_messages
                        ] or [{"role": "user", "parts": [{"text": "Hello"}]}]

                        gemini_payload = {
                            "contents": gemini_contents,
                            "generationConfig": {"temperature": req.temperature or 0.2},
                        }
                        if system_content:
                            gemini_payload["systemInstruction"] = {"parts": [{"text": system_content}]}

                        errors: list[tuple[str, int, str]] = []
                        key_id = _gemini_key_id(api_key)
                        candidates = _gemini_endpoints(api_key, req.model, stream=True)
                        for idx, (kind, endpoint_url) in enumerate(candidates):
                            async with client.stream(
                                "POST",
                                endpoint_url,
                                headers={"Content-Type": "application/json", "x-goog-api-key": api_key.strip()},
                                json=gemini_payload,
                                timeout=60.0,
                            ) as response:
                                if response.status_code != 200:
                                    err_body = (await response.aread()).decode("utf-8", errors="replace")
                                    errors.append((
                                        kind,
                                        response.status_code,
                                        _extract_provider_error(err_body, response.status_code),
                                    ))
                                    if response.status_code in (400, 401, 403) and idx + 1 < len(candidates):
                                        continue
                                    break
                                _remember_gemini_route(key_id, kind)
                                async for line in response.aiter_lines():
                                    if line.startswith("data: "):
                                        try:
                                            chunk = json_module.loads(line[6:])
                                            cand_list = chunk.get("candidates", [])
                                            if cand_list:
                                                parts = cand_list[0].get("content", {}).get("parts", [])
                                                for part in parts:
                                                    token = part.get("text", "")
                                                    if token:
                                                        yield f"data: {json_module.dumps({'token': token})}\n\n"
                                        except (json_module.JSONDecodeError, IndexError):
                                            continue
                                yield f"data: {json_module.dumps({'done': True})}\n\n"
                                return
                        if errors:
                            yield f"data: {json_module.dumps({'error': f'Gemini API Error: {_select_gemini_error(errors)}'})}\n\n"

                elif cloud_provider == "omnikey":
                    async with httpx.AsyncClient() as client:
                        system_content = (
                            ollama_messages[0]["content"]
                            if ollama_messages and ollama_messages[0]["role"] == "system"
                            else ""
                        )
                        chat_messages = [m for m in ollama_messages if m["role"] != "system"]
                        omni_contents = [
                            {
                                "role": "user" if m["role"] == "user" else "model",
                                "parts": [{"text": m["content"]}],
                            }
                            for m in chat_messages
                        ] or [{"role": "user", "parts": [{"text": "Hello"}]}]
                        omni_payload: dict = {
                            "contents": omni_contents,
                            "generationConfig": {"temperature": req.temperature or 0.2},
                        }
                        if system_content:
                            omni_payload["systemInstruction"] = {"parts": [{"text": system_content}]}

                        omni_candidates: list[str] = []
                        for c_m in (cloud_model, "auto", "gemini-2.5-flash"):
                            if c_m and c_m not in omni_candidates:
                                omni_candidates.append(c_m)

                        omni_err = ""
                        for idx, c_m in enumerate(omni_candidates):
                            endpoint_url = f"{ok_url}/models/{c_m}:streamGenerateContent?alt=sse&key={api_key.strip()}"
                            async with client.stream(
                                "POST",
                                endpoint_url,
                                headers={"Content-Type": "application/json", "x-goog-api-key": api_key.strip()},
                                json=omni_payload,
                                timeout=60.0,
                            ) as response:
                                if response.status_code != 200:
                                    err_body = (await response.aread()).decode("utf-8", errors="replace")
                                    omni_err = _extract_provider_error(err_body, response.status_code)
                                    if response.status_code in (404, 429, 500, 502, 503, 504) and idx + 1 < len(omni_candidates):
                                        continue
                                    break
                                async for line in response.aiter_lines():
                                    if line.startswith("data: "):
                                        try:
                                            chunk = json_module.loads(line[6:])
                                            cand_list = chunk.get("candidates", [])
                                            if cand_list:
                                                parts = cand_list[0].get("content", {}).get("parts", [])
                                                for part in parts:
                                                    token = part.get("text", "")
                                                    if token:
                                                        yield f"data: {json_module.dumps({'token': token})}\n\n"
                                        except (json_module.JSONDecodeError, IndexError):
                                            continue
                                yield f"data: {json_module.dumps({'done': True})}\n\n"
                                return
                        if omni_err:
                            yield f"data: {json_module.dumps({'error': f'OmniKey API Error: {omni_err}'})}\n\n"

            except Exception as e:
                err_msg = str(e) if str(e) else repr(e)
                yield f"data: {json_module.dumps({'error': f'Cloud API Error ({cloud_provider}): {err_msg}'})}\n\n"
        else:
            async with httpx.AsyncClient() as client:
                try:
                    async with client.stream(
                        "POST",
                        f"{ollama_base_url}/api/chat",
                        json={
                            "model": cloud_model,
                            "messages": ollama_messages,
                            "stream": True,
                            "options": {"temperature": req.temperature or 0.2},
                        },
                        timeout=None,
                    ) as response:
                        async for line in response.aiter_lines():
                            if line.strip():
                                try:
                                    chunk = json_module.loads(line)
                                    token = chunk.get("message", {}).get("content", "")
                                    if token:
                                        yield f"data: {json_module.dumps({'token': token})}\n\n"
                                    if chunk.get("done", False):
                                        yield f"data: {json_module.dumps({'done': True})}\n\n"
                                        break
                                except json_module.JSONDecodeError:
                                    continue
                except Exception as e:
                    err_msg = str(e) if str(e) else repr(e)
                    yield f"data: {json_module.dumps({'error': f'Agent Inference Error: {err_msg}'})}\n\n"

    return StreamingResponse(token_stream(), media_type="text/event-stream")


@router.post("/apply-edit")
def apply_agent_edit(req: FileContentRequest):
    """Apply an AI-generated code edit to the active workspace file."""
    active_root = get_active_workspace_root()
    target_file = (active_root / req.path).resolve()
    if not str(target_file).startswith(str(active_root)):
        raise HTTPException(status_code=403, detail="Access denied")
    try:
        target_file.parent.mkdir(parents=True, exist_ok=True)
        with open(target_file, "w", encoding="utf-8") as f:
            f.write(req.content or "")
        return {
            "status": "success",
            "path": req.path,
            "filename": target_file.name,
            "bytes_written": len(req.content or ""),
            "content": req.content,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/apply-batch")
def apply_agent_batch(req: ApplyBatchRequest):
    """Apply a batch of harness file patches and record a reversible undo checkpoint."""
    from pathlib import Path
    from conformance.agent_harness import FilePatch, apply_patches_with_undo, resolve_contained_path

    active_root = get_active_workspace_root()
    if not req.patches:
        return {"status": "noop", "undo_id": None, "applied_files": []}

    file_patches: list[FilePatch] = []
    for item in req.patches:
        try:
            full, rel = resolve_contained_path(active_root, item.path)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail=str(exc))
        op = "create" if (item.operation == "create" or not full.is_file()) else "modify"
        file_patches.append(
            FilePatch(
                path=rel,
                name=Path(rel).name,
                operation=op,
                before=item.before,
                after=item.after,
                summary=item.summary or "Applied patch",
            )
        )

    cp = apply_patches_with_undo(active_root, file_patches, summary=req.summary)
    return {
        "status": "applied",
        "undo_id": cp.id if cp else None,
        "applied_files": [p.path for p in file_patches],
    }


@router.post("/undo")
def undo_agent_turn_route(req: UndoTurnRequest):
    """Revert the latest (or specified) agent edit checkpoint on disk."""
    from conformance.agent_harness import undo_last_turn

    active_root = get_active_workspace_root()
    cp = undo_last_turn(active_root, checkpoint_id=req.undo_id)
    if cp is None:
        raise HTTPException(status_code=404, detail="Nothing to undo on this workspace.")
    return {"status": "reverted", "checkpoint": cp.model_dump(mode="json")}
