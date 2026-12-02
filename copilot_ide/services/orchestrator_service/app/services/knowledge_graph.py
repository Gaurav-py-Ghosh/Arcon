"""Knowledge graph caching, SCIP indexing (with in-process fallback), and lexical search fallback."""

from __future__ import annotations

import importlib.util
import json as json_module
import math
import os
import re
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from ..config import IGNORED_DIRS, INGESTION_SERVICE_URL, WORKSPACE_ROOT

GRAPH_CACHE_FILE = (
    Path("/app/data/knowledge_graph.json")
    if os.path.exists("/app/data")
    else (WORKSPACE_ROOT / "knowledge_graph.json")
)
CHUNKS_CACHE_FILE = (
    Path("/app/data/scip_chunks.json")
    if os.path.exists("/app/data")
    else (WORKSPACE_ROOT / "scip_chunks.json")
)

ACTIVE_KNOWLEDGE_GRAPH: Dict[str, Any] = {"nodes": [], "edges": [], "stats": {}}
ACTIVE_SCIP_CHUNKS: List[Dict[str, Any]] = []
_DATASET_CHUNKS_CACHE: Optional[List[Dict[str, Any]]] = None

_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "what", "where", "when", "which",
    "how", "does", "about", "into", "your", "have", "are", "was", "were", "can", "you",
    "is", "in", "on", "to", "of", "a", "an", "it", "be", "as", "by", "or",
}


def load_cached_knowledge_graph() -> None:
    global ACTIVE_KNOWLEDGE_GRAPH, ACTIVE_SCIP_CHUNKS
    if GRAPH_CACHE_FILE.exists():
        try:
            ACTIVE_KNOWLEDGE_GRAPH = json_module.loads(GRAPH_CACHE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    if CHUNKS_CACHE_FILE.exists():
        try:
            loaded = json_module.loads(CHUNKS_CACHE_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                ACTIVE_SCIP_CHUNKS = loaded
        except Exception:
            pass


load_cached_knowledge_graph()


def get_active_knowledge_graph() -> Dict[str, Any]:
    if not ACTIVE_KNOWLEDGE_GRAPH.get("nodes") and GRAPH_CACHE_FILE.exists():
        load_cached_knowledge_graph()
    return ACTIVE_KNOWLEDGE_GRAPH


def set_active_knowledge_graph(graph_data: Dict[str, Any], target_root: Optional[Path] = None) -> None:
    global ACTIVE_KNOWLEDGE_GRAPH
    ACTIVE_KNOWLEDGE_GRAPH = graph_data
    try:
        GRAPH_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        GRAPH_CACHE_FILE.write_text(json_module.dumps(ACTIVE_KNOWLEDGE_GRAPH, indent=2), encoding="utf-8")
        if target_root is not None and target_root.exists():
            (target_root / "knowledge_graph.json").write_text(
                json_module.dumps(ACTIVE_KNOWLEDGE_GRAPH, indent=2),
                encoding="utf-8",
            )
    except Exception as e:
        print(f"Warning: Failed to persist knowledge_graph.json: {e}")


def set_active_scip_chunks(chunks: List[Dict[str, Any]], append: bool = False) -> None:
    global ACTIVE_SCIP_CHUNKS
    if append:
        ACTIVE_SCIP_CHUNKS = list(ACTIVE_SCIP_CHUNKS) + list(chunks)
    else:
        ACTIVE_SCIP_CHUNKS = list(chunks)
    try:
        CHUNKS_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        CHUNKS_CACHE_FILE.write_text(json_module.dumps(ACTIVE_SCIP_CHUNKS), encoding="utf-8")
    except Exception as e:
        print(f"Warning: Failed to persist scip_chunks.json: {e}")


def collect_workspace_code_files(root: Path, max_files: int = 150) -> List[Dict[str, str]]:
    """Walk the active workspace and gather code/documentation files up to size limits."""
    valid_exts = {".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".json", ".yaml", ".yml", ".md"}
    collected: List[Dict[str, str]] = []

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in IGNORED_DIRS and not d.startswith(".")]
        for fn in filenames:
            ext = os.path.splitext(fn)[1].lower()
            if ext in valid_exts:
                if fn in [".DS_Store", "package-lock.json", "tsconfig.tsbuildinfo", "yarn.lock"]:
                    continue
                full_p = Path(dirpath) / fn
                try:
                    if full_p.is_file() and full_p.stat().st_size <= 500 * 1024:
                        rel_p = str(full_p.relative_to(root)).replace("\\", "/")
                        content = full_p.read_text(encoding="utf-8", errors="replace")
                        collected.append({"path": rel_p, "content": content})
                        if len(collected) >= max_files:
                            return collected
                except Exception:
                    pass
    return collected


def _load_local_module(module_name: str, candidates: List[Path]):
    for cand in candidates:
        if cand.is_file():
            spec = importlib.util.spec_from_file_location(module_name, cand)
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return mod
    return None


def _get_local_scip_extractor():
    here = Path(__file__).resolve().parent
    mod = _load_local_module(
        "archon_local_scip_extractor",
        [
            here / "scip_extractor.py",
            here.parent.parent.parent / "ingestion_service" / "app" / "scip_extractor.py",
        ],
    )
    return getattr(mod, "SCIPExtractor", None) if mod else None


def _get_local_chunker():
    here = Path(__file__).resolve().parent
    return _load_local_module(
        "archon_local_chunker",
        [
            here / "chunker.py",
            here.parent.parent.parent / "ingestion_service" / "app" / "chunker.py",
        ],
    )


def parse_file_with_fallback_sync(content_bytes: bytes, filename: str) -> List[Dict[str, Any]]:
    chunker = _get_local_chunker()
    if chunker is None:
        return []
    return chunker.chunk_file_content(content_bytes, filename)


async def extract_scip_with_fallback(files: List[Dict[str, str]]) -> Dict[str, Any]:
    """Extract SCIP chunks & graph via ingestion-service, falling back in-process when unhosted (Azure)."""
    async with httpx.AsyncClient(timeout=120.0) as client:
        try:
            resp = await client.post(
                f"{INGESTION_SERVICE_URL}/api/scip/index",
                json={"files": files},
            )
            if resp.status_code == 200:
                return resp.json()
        except Exception:
            pass

    extractor_cls = _get_local_scip_extractor()
    if extractor_cls is None:
        raise RuntimeError("Neither ingestion-service nor local SCIPExtractor is available.")
    return extractor_cls().index_codebase(files)


def _load_dataset_chunks_fallback() -> List[Dict[str, Any]]:
    global _DATASET_CHUNKS_CACHE
    if _DATASET_CHUNKS_CACHE is not None:
        return _DATASET_CHUNKS_CACHE
    chunker = _get_local_chunker()
    if chunker is None:
        _DATASET_CHUNKS_CACHE = []
        return _DATASET_CHUNKS_CACHE

    here = Path(__file__).resolve().parent
    dataset_dir = next(
        (
            d
            for d in (
                Path("/app/dataset"),
                WORKSPACE_ROOT / "dataset",
                here.parent.parent.parent.parent / "dataset",
            )
            if d.is_dir()
        ),
        None,
    )
    if dataset_dir is None:
        _DATASET_CHUNKS_CACHE = []
        return _DATASET_CHUNKS_CACHE

    chunks: List[Dict[str, Any]] = []
    for fname in sorted(os.listdir(dataset_dir)):
        if fname.endswith((".yaml", ".yml", ".json", ".md")):
            try:
                raw = (dataset_dir / fname).read_bytes()
                chunks.extend(chunker.chunk_file_content(raw, fname))
            except Exception:
                pass
    _DATASET_CHUNKS_CACHE = chunks
    return _DATASET_CHUNKS_CACHE


def get_fallback_chunks() -> List[Dict[str, Any]]:
    if not ACTIVE_SCIP_CHUNKS and CHUNKS_CACHE_FILE.exists():
        load_cached_knowledge_graph()
    return list(ACTIVE_SCIP_CHUNKS) + _load_dataset_chunks_fallback()


def _tokenize(text: str) -> List[str]:
    spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", text or "")
    return [t for t in re.findall(r"[a-zA-Z0-9_]{2,}", spaced.lower()) if t not in _STOPWORDS]


def local_fallback_search(query: str, top_k: int = 5) -> Dict[str, Any]:
    """In-process lexical/BM25-style search fallback when rag-service is unreachable (e.g. hosted Azure)."""
    pool = get_fallback_chunks()
    if not pool:
        empty = [{
            "rank": 1,
            "score": "N/A",
            "text": "No indexed chunks available yet. Click 'Index Codebase' to populate SCIP symbols.",
            "source": "",
            "endpoint": "",
            "api_title": "",
        }]
        return {"bm25": [], "dense": [], "cross_encoder": empty, "candidate_count": 0}

    q_tokens = _tokenize(query)
    if not q_tokens:
        q_tokens = [w.lower() for w in (query or "").split() if w.strip()]

    doc_tokens_list = []
    df: Counter[str] = Counter()
    for ch in pool:
        haystack = " ".join([
            str(ch.get("symbol_name", "")),
            str(ch.get("file_path", "")),
            str(ch.get("source", "")),
            str(ch.get("endpoint", "")),
            str(ch.get("api_title", "")),
            str(ch.get("text", "")),
        ])
        toks = _tokenize(haystack)
        doc_tokens_list.append(toks)
        for t in set(toks):
            df[t] += 1

    n_docs = len(pool)
    avgdl = max(1.0, sum(len(t) for t in doc_tokens_list) / n_docs)
    scored = []
    k1, b = 1.5, 0.75

    for idx, (ch, d_toks) in enumerate(zip(pool, doc_tokens_list)):
        tf = Counter(d_toks)
        dl = len(d_toks) or 1
        score = 0.0
        for qt in q_tokens:
            if qt in tf:
                idf = math.log((n_docs - df[qt] + 0.5) / (df[qt] + 0.5) + 1.0)
                freq = tf[qt]
                score += idf * ((freq * (k1 + 1.0)) / (freq + k1 * (1.0 - b + b * (dl / avgdl))))
            elif any(qt in dt or dt in qt for dt in tf if len(dt) >= 3):
                score += 0.35

        sym = str(ch.get("symbol_name") or "").lower()
        fpath = str(ch.get("file_path") or ch.get("source") or "").lower()
        for qt in q_tokens:
            if qt in sym:
                score += 2.0
            if qt in fpath:
                score += 1.0
        if score > 0:
            scored.append((score, idx, ch))

    scored.sort(key=lambda item: (-item[0], item[1]))
    top = scored[: max(1, top_k)]

    formatted_bm25 = []
    formatted_cross = []
    for rank, (raw_s, _idx, meta) in enumerate(top, 1):
        base = {
            "rank": rank,
            "text": meta.get("text", ""),
            "source": meta.get("source", "unknown"),
            "endpoint": meta.get("endpoint", ""),
            "api_title": meta.get("api_title", ""),
            "chunk_type": meta.get("chunk_type", "api_spec"),
            "symbol_name": meta.get("symbol_name", ""),
            "file_path": meta.get("file_path", meta.get("source", "")),
            "line_range": meta.get("line_range", ""),
        }
        formatted_bm25.append({**base, "score": f"{raw_s:.4f}"})
        # Map positive lexical scores into the quality-gate range expected by agent_chat
        logit_equiv = min(9.5, max(-3.0, raw_s - 2.0))
        formatted_cross.append({**base, "score": f"Logit: {logit_equiv:.4f}"})

    if not formatted_cross:
        formatted_cross = [{
            "rank": 1,
            "score": "N/A",
            "text": "No matching SCIP or API documentation chunks found.",
            "source": "",
            "endpoint": "",
            "api_title": "",
        }]

    return {
        "bm25": formatted_bm25,
        "dense": formatted_bm25,
        "cross_encoder": formatted_cross,
        "candidate_count": len(top),
    }
