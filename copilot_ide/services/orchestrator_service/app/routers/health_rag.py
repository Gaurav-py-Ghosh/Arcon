"""Health checks and RAG proxy endpoints (with in-process lexical fallback when RAG/Ingestion are unhosted)."""

from __future__ import annotations

import os
import json as json_module
from typing import Optional

import httpx
from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from ..config import DEFAULT_MODEL, INGESTION_SERVICE_URL, RAG_SERVICE_URL, get_ollama_url
from ..services.knowledge_graph import (
    get_fallback_chunks,
    local_fallback_search,
    parse_file_with_fallback_sync,
    set_active_scip_chunks,
)

router = APIRouter()


class QueryRequest(BaseModel):
    query: str
    model: str = DEFAULT_MODEL
    top_k: Optional[int] = 5
    search_strategy: Optional[str] = "hybrid"


@router.get("/health")
async def health():
    """Check health across connected microservices (or in-process engines in native mode)."""
    native_mode = os.getenv("ARCHON_NATIVE_MODE") == "1"
    async with httpx.AsyncClient(timeout=2.0 if native_mode else 3.0) as client:
        rag_healthy = native_mode
        ingestion_healthy = native_mode
        ollama_healthy = False

        if not native_mode:
            try:
                r = await client.get(f"{RAG_SERVICE_URL}/health")
                rag_healthy = r.status_code == 200
            except Exception:
                pass

            try:
                r = await client.get(f"{INGESTION_SERVICE_URL}/health")
                ingestion_healthy = r.status_code == 200
            except Exception:
                pass

        try:
            r = await client.get(f"{get_ollama_url()}/api/tags")
            ollama_healthy = r.status_code == 200
        except Exception:
            pass

    return {
        "status": "healthy" if rag_healthy and ingestion_healthy else "degraded",
        "mode": "native" if native_mode else "services",
        "services": {
            "orchestrator": True,
            "rag_service": rag_healthy,
            "ingestion_service": ingestion_healthy,
            "ollama_gpu": ollama_healthy,
        },
    }


@router.get("/api/database")
async def get_database():
    """Proxy database chunks and collection info from RAG Service, with local fallback."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            response = await client.get(f"{RAG_SERVICE_URL}/api/database")
            if response.status_code == 200:
                return response.json()
        except Exception:
            pass

    chunks = get_fallback_chunks()
    return {
        "status": "fallback",
        "total_chunks": len(chunks),
        "fixed_chunks": [],
        "semantic_chunks": chunks[:200],
    }


@router.post("/api/search")
async def search(req: QueryRequest):
    """Proxy hybrid search directly to RAG Service, falling back to local lexical search when unhosted."""
    async with httpx.AsyncClient(timeout=15.0) as client:
        try:
            response = await client.post(
                f"{RAG_SERVICE_URL}/api/search",
                json={"query": req.query, "top_k": req.top_k or 5},
            )
            if response.status_code == 200:
                return response.json()
        except Exception:
            pass
    return local_fallback_search(req.query, top_k=req.top_k or 5)


@router.post("/api/upload")
async def upload_document(file: UploadFile = File(...)):
    """Orchestrate upload: parse via Ingestion Service (or local chunker) and index into RAG (or local cache)."""
    file_bytes = await file.read()
    chunks = None

    async with httpx.AsyncClient(timeout=60.0) as client:
        try:
            parse_resp = await client.post(
                f"{INGESTION_SERVICE_URL}/api/parse-file",
                files={"file": (file.filename, file_bytes, file.content_type)},
            )
            if parse_resp.status_code == 200:
                chunks = parse_resp.json().get("chunks", [])
        except Exception:
            chunks = None

        if chunks is None:
            try:
                chunks = parse_file_with_fallback_sync(file_bytes, file.filename or "document.txt")
            except Exception as e:
                raise HTTPException(status_code=500, detail=f"Error parsing uploaded file: {e}")

        if not chunks:
            return {"message": "No endpoints or sections found in file.", "chunks": []}

        set_active_scip_chunks(chunks, append=True)

        try:
            await client.post(f"{RAG_SERVICE_URL}/api/ingest", json={"chunks": chunks})
        except Exception:
            pass

    return {
        "message": f"Successfully parsed and ingested {len(chunks)} API segments.",
        "chunks": [c["text"] for c in chunks],
    }


@router.post("/api/generate")
async def generate(req: QueryRequest):
    """Smart Orchestrator generation: retrieves re-ranked context, synthesizes prompt, and streams tokens."""
    context_text = ""
    search_data = None
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            search_resp = await client.post(
                f"{RAG_SERVICE_URL}/api/search",
                json={"query": req.query, "top_k": req.top_k or 5},
            )
            if search_resp.status_code == 200:
                search_data = search_resp.json()
    except Exception as e:
        print(f"Warning: RAG context retrieval failed ({e}), trying local fallback.")

    if search_data is None:
        search_data = local_fallback_search(req.query, top_k=req.top_k or 5)

    strat = (req.search_strategy or "hybrid").lower()
    if strat == "bm25":
        results = search_data.get("bm25", [])
    elif strat == "dense":
        results = search_data.get("dense", [])
    else:
        results = search_data.get("cross_encoder", [])
    valid_chunks = [
        c["text"]
        for c in results
        if isinstance(c, dict) and "text" in c and c.get("score") != "N/A"
    ]
    if valid_chunks:
        context_text = "\n\n---\n\n".join(valid_chunks)

    prompt = f"""You are an Enterprise API Copilot, an expert AI assistant specializing in API integrations, endpoint specifications, and developer code synthesis.
Answer the developer's question accurately, completely, and concisely based on the provided API documentation context below.
Provide production-ready code examples (e.g. cURL, Python, TypeScript) with correct endpoints, parameters, and headers where applicable.

### API Documentation Context:
{context_text if context_text else 'No specific API documentation found.'}

### Developer Query:
{req.query}
"""

    async def token_stream():
        async with httpx.AsyncClient() as client:
            try:
                async with client.stream(
                    "POST",
                    f"{get_ollama_url()}/api/generate",
                    json={"model": req.model, "prompt": prompt, "stream": True},
                    timeout=None,
                ) as response:
                    async for line in response.aiter_lines():
                        if line.strip():
                            try:
                                chunk = json_module.loads(line)
                                token = chunk.get("response", "")
                                if token:
                                    yield f"data: {json_module.dumps({'token': token})}\n\n"
                                if chunk.get("done", False):
                                    yield f"data: {json_module.dumps({'done': True})}\n\n"
                                    break
                            except json_module.JSONDecodeError:
                                continue
            except Exception as e:
                err_msg = str(e) if str(e) else repr(e)
                yield f"data: {json_module.dumps({'error': f'Ollama Connection Error: {err_msg}'})}\n\n"

    return StreamingResponse(token_stream(), media_type="text/event-stream")
