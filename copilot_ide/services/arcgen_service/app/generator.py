"""ArcGen Phase B Architecture Generation Pipeline.

Orchestrates:
1. Requirement Normalization (Groq / Ollama)
2. Deterministic ATAM Pattern Matching (Pure math / KB)
3. Pass 1: Node Generation with requirement & KB citations
4. Pass 2: Edge Generation with explicit data-flow tracing
5. Edge and Citation Validation (Sanitization & Diagnostics)
6. PlantUML & Mermaid Rendering, Tradeoff Table Generation
"""

import logging
import time
from typing import List, Optional, Tuple
from app.schemas.requirements import SRSDocument
from app.schemas.architecture import ArchitectureGraph
from app.phase_b.normalizer import normalize_srs
from app.phase_b.pattern_matcher import match_patterns, format_tradeoff_table
from app.phase_b.node_generator import generate_nodes
from app.phase_b.edge_generator import generate_edges
from app.phase_b.edge_validator import validate_architecture, ValidationReport
from app.knowledge_base.loader import get_catalog
from app.schemas.patterns import PatternProfile, PatternRole, TradeoffEvaluation
from app.llm import BaseLLMClient, get_llm_client

logger = logging.getLogger(__name__)


def rank_macro_patterns(evaluations: List[TradeoffEvaluation], catalog) -> List[PatternProfile]:
    """Non-disqualified macro styles, best ATAM score first (Modular Monolith if none qualify).

    The jury's pattern step-down walks this list; it never picks a pattern itself.
    """
    ranked = [
        catalog.get(e.pattern_id)
        for e in evaluations
        if e.pattern_role == PatternRole.MACRO_STYLE and not e.disqualified and catalog.get(e.pattern_id)
    ]
    return ranked or [catalog.get("PAT-MODULAR-MONOLITH")]


def select_companions(evaluations: List[TradeoffEvaluation], catalog, k: int = 3) -> List[PatternProfile]:
    """Top-k non-disqualified companion patterns (e.g. API Gateway, BFF, Database per Service)."""
    companion_evals = [e for e in evaluations if e.pattern_role == PatternRole.COMPANION and not e.disqualified][:k]
    return [catalog.get(e.pattern_id) for e in companion_evals if catalog.get(e.pattern_id)]


def generate_architecture_from_srs(
    raw_srs_text: Optional[str] = None,
    project_name: Optional[str] = None,
    client: Optional[BaseLLMClient] = None,
    srs_document: Optional[SRSDocument] = None,
) -> Tuple[ArchitectureGraph, str, ValidationReport, SRSDocument]:
    """End-to-end execution of the requirement-grounded architecture generation pipeline."""
    if client is None:
        client = get_llm_client()

    provider_name = type(client).__name__
    model_name = getattr(client, "model", "default")
    print(f"\n[ArcGen Pipeline] Active LLM: {provider_name} ({model_name})")

    from app.observability import get_active_ledger, make_usage, trace_step

    ledger = get_active_ledger()
    catalog = get_catalog()
    t_start = time.time()

    # Step 1: Normalize requirements (or use pre-synthesized document from Phase A)
    if isinstance(raw_srs_text, SRSDocument):
        srs_document = raw_srs_text
        raw_srs_text = None

    if srs_document is not None:
        srs = srs_document
        print(f" -> [1/4] Requirements: Using pre-synthesized document ({len(srs.asrs)} ASRs, {len(srs.all_requirements)} total)")
    else:
        print(" -> [1/4] Normalizing requirements from input text...")
        t0 = time.time()
        cursor = ledger.mark_llm_cursor() if ledger else 0
        if ledger:
            ledger.emit_trace(
                "PHASE_B", "Normalizer", "phase_b.normalize_srs",
                "Normalizing requirements into ISO/IEC 25010 schema.",
                agent_id="normalizer", status="running",
            )
        with trace_step("phase_b.normalize_srs"):
            srs = normalize_srs(raw_srs_text or "", project_name=project_name, client=client)
        norm_ms = int((time.time() - t0) * 1000)
        if ledger:
            delta = ledger.summarize_llm_since(cursor)
            cached_note = " (cached)" if delta["calls"] == 0 else ""
            step_kind = "llm" if delta["calls"] > 0 else "deterministic"
            ledger.emit_trace(
                "PHASE_B", "Normalizer", "phase_b.normalize_srs",
                f"Extracted {len(srs.functional_requirements)} FR(s) and {len(srs.asrs)} ASR(s) in {norm_ms} ms{cached_note}.",
                level="success", agent_id="normalizer", status="done",
                tokens=delta["tokens"], duration_ms=norm_ms,
                model=delta["model"], provider=delta["provider"],
                attempts=delta["attempts"], step_kind=step_kind,
            )
            ledger.record_step({
                "step": f"Normalize Requirements{cached_note}",
                "agent": "Normalizer",
                "channel": "PHASE_B",
                "kind": step_kind,
                "provider": delta["provider"],
                "model": delta["model"] or ("cache" if delta["calls"] == 0 else ""),
                **delta["tokens"],
                "duration_ms": norm_ms,
                "attempts": delta["attempts"] or 1,
                "status": "done",
                "summary": f"{len(srs.functional_requirements)} FRs, {len(srs.asrs)} ASRs{cached_note}",
            })
        print(f"        Done in {time.time() - t0:.2f}s ({len(srs.asrs)} ASRs, {len(srs.all_requirements)} total)")

    # Step 2: Deterministic ATAM Pattern Matching
    print(" -> [2/4] Executing deterministic ATAM pattern matching (Pure math / KB)...")
    if ledger:
        ledger.emit_trace(
            "TOOL", "ATAM Pattern Matcher", "phase_b.match_patterns",
            "Scoring 20 architecture patterns deterministically against extracted ASRs.",
            agent_id="atam", status="tool_call",
        )
    t0 = time.time()
    with trace_step("phase_b.match_patterns"):
        evaluations = match_patterns(srs, catalog=catalog)
        primary_pattern = rank_macro_patterns(evaluations, catalog)[0]
        companion_patterns = select_companions(evaluations, catalog)
    atam_ms = int((time.time() - t0) * 1000)
    if ledger:
        comp_names = ", ".join(c.name for c in companion_patterns) if companion_patterns else "none"
        ledger.emit_trace(
            "TOOL", "ATAM Pattern Matcher", "phase_b.match_patterns",
            f"Deterministic ATAM selected {primary_pattern.name} (companions: {comp_names}) in {atam_ms} ms.",
            level="success", agent_id="atam", status="passed",
            tokens=make_usage(), duration_ms=atam_ms, step_kind="deterministic",
            tool={
                "name": "match_patterns",
                "kind": "Deterministic Engine",
                "caller": "ATAM Pattern Matcher",
                "args": f"asrs={len(srs.asrs)}, catalog_patterns=20",
                "latency_ms": atam_ms,
                "summary": f"Top: {primary_pattern.name}",
            },
        )
        ledger.record_step({
            "step": "ATAM Pattern Scoring",
            "agent": "ATAM Pattern Matcher",
            "channel": "TOOL",
            "kind": "deterministic",
            "duration_ms": atam_ms,
            "status": "passed",
            "summary": f"Selected {primary_pattern.name}",
        })
    print(f"        Selected Macro Style: {primary_pattern.name} ({primary_pattern.pattern_id}) in {time.time() - t0:.2f}s")
    if companion_patterns:
        print(f"        Selected Companions:  {', '.join([c.name for c in companion_patterns])}")

    # Step 3: Pass 1 Node Generation
    print(f" -> [3/4] Pass 1: Generating components grounded in {primary_pattern.name}...")
    if ledger:
        ledger.emit_trace(
            "PHASE_B", "Node Generator", "phase_b.generate_nodes",
            f"Pass 1: synthesizing components for style '{primary_pattern.name}'.",
            agent_id="nodes", status="running",
            state={"style": primary_pattern.name},
        )
    t0 = time.time()
    cursor = ledger.mark_llm_cursor() if ledger else 0
    with trace_step("phase_b.generate_nodes", inputs={"style": primary_pattern.name}):
        nodes = generate_nodes(
            srs=srs,
            primary_pattern=primary_pattern,
            companion_patterns=companion_patterns,
            client=client,
        )
    node_ms = int((time.time() - t0) * 1000)
    if ledger:
        delta = ledger.summarize_llm_since(cursor)
        ledger.emit_trace(
            "PHASE_B", "Node Generator", "phase_b.generate_nodes",
            f"Pass 1 complete: generated {len(nodes)} component(s) in {node_ms} ms.",
            level="success", agent_id="nodes", status="done",
            tokens=delta["tokens"], duration_ms=node_ms,
            model=delta["model"], provider=delta["provider"],
            attempts=delta["attempts"], step_kind="llm",
            state={"nodes": len(nodes)},
        )
        ledger.record_step({
            "step": "Generate Components",
            "agent": "Node Generator",
            "channel": "PHASE_B",
            "kind": "llm",
            "provider": delta["provider"],
            "model": delta["model"],
            **delta["tokens"],
            "duration_ms": node_ms,
            "attempts": delta["attempts"] or 1,
            "status": "done",
            "summary": f"{len(nodes)} component(s) · {primary_pattern.name}",
        })
    print(f"        Synthesized {len(nodes)} components in {time.time() - t0:.2f}s")

    # Step 4: Pass 2 Edge Generation
    print(" -> [4/4] Pass 2: Synthesizing dependencies, data flows & protocols...")
    if ledger:
        ledger.emit_trace(
            "PHASE_B", "Edge Generator", "phase_b.generate_edges",
            f"Pass 2: tracing directed connections across {len(nodes)} component(s).",
            agent_id="edges", status="running",
        )

    def _on_edge_tool(ev: dict) -> None:
        if not ledger:
            return
        tname = ev.get("tool") or ev.get("name") or ev.get("type") or "tool"
        ledger.emit_trace(
            "TOOL", "Edge Generator", f"tool.{tname}",
            f"Edge tool call '{tname}' executed.",
            agent_id="edges", status="tool_call",
            tool={
                "name": str(tname),
                "kind": "ToolRegistry",
                "caller": "Edge Generator",
                "args": str(ev.get("args", ""))[:120] or "draft_edges",
                "latency_ms": int(ev.get("latency_ms", 0) or 0),
                "summary": str(ev.get("result", ev.get("summary", "executed")))[:160],
            },
        )

    t0 = time.time()
    cursor = ledger.mark_llm_cursor() if ledger else 0
    with trace_step("phase_b.generate_edges", inputs={"nodes": len(nodes)}):
        raw_edges = generate_edges(
            nodes=nodes,
            srs=srs,
            primary_pattern=primary_pattern,
            client=client,
            on_event=_on_edge_tool if ledger else None,
        )
    edge_ms = int((time.time() - t0) * 1000)
    if ledger:
        delta = ledger.summarize_llm_since(cursor)
        ledger.emit_trace(
            "PHASE_B", "Edge Generator", "phase_b.generate_edges",
            f"Pass 2 complete: synthesized {len(raw_edges)} candidate connection(s) in {edge_ms} ms.",
            level="success", agent_id="edges", status="done",
            tokens=delta["tokens"], duration_ms=edge_ms,
            model=delta["model"], provider=delta["provider"],
            attempts=delta["attempts"], step_kind="llm",
        )
        ledger.record_step({
            "step": "Generate Connections",
            "agent": "Edge Generator",
            "channel": "PHASE_B",
            "kind": "llm",
            "provider": delta["provider"],
            "model": delta["model"],
            **delta["tokens"],
            "duration_ms": edge_ms,
            "attempts": delta["attempts"] or 1,
            "status": "done",
            "summary": f"{len(raw_edges)} connection(s)",
        })
    print(f"        Synthesized {len(raw_edges)} relations in {time.time() - t0:.2f}s")

    # Step 5: Citation & Graph Validation
    t_val = time.time()
    with trace_step("phase_b.validate_architecture", run_type="tool"):
        valid_edges, report = validate_architecture(nodes=nodes, edges=raw_edges, srs=srs)
    val_ms = int((time.time() - t_val) * 1000)
    if ledger:
        ledger.emit_trace(
            "VALIDATOR", "Graph Validator", "phase_b.validate_architecture",
            f"Deterministic validation: {report.valid_edges_count}/{report.total_edges} edges valid, "
            f"{len(report.orphan_nodes)} orphan(s), {round(report.requirement_coverage_pct)}% req coverage ({val_ms} ms).",
            level="success" if report.is_valid else "warn",
            agent_id="validator", status="passed" if report.is_valid else "retrying",
            tokens=make_usage(), duration_ms=val_ms, step_kind="deterministic",
            tool={
                "name": "validate_architecture",
                "kind": "Deterministic Engine",
                "caller": "Graph Validator",
                "args": f"nodes={len(nodes)}, raw_edges={len(raw_edges)}",
                "latency_ms": val_ms,
                "summary": f"valid={report.valid_edges_count}/{report.total_edges} · orphans={len(report.orphan_nodes)}",
            },
            state={
                "edges": len(valid_edges),
                "orphans": len(report.orphan_nodes),
                "coverage_pct": f"{round(report.requirement_coverage_pct)}%",
            },
        )
        ledger.record_step({
            "step": "Validate Graph",
            "agent": "Graph Validator",
            "channel": "VALIDATOR",
            "kind": "deterministic",
            "duration_ms": val_ms,
            "status": "passed" if report.is_valid else "retrying",
            "summary": f"{report.valid_edges_count}/{report.total_edges} valid · {round(report.requirement_coverage_pct)}% cov",
        })

    # Step 6: Generate Tradeoff Table
    tradeoff_table = format_tradeoff_table(evaluations, srs, top_k=4)

    # Step 7: Build Final Architecture Graph
    graph = ArchitectureGraph(
        project_name=srs.project_name,
        style=primary_pattern.name,
        nodes=nodes,
        edges=valid_edges,
    )
    graph.plantuml = graph.to_plantuml()

    total_time = time.time() - t_start
    print(f"[ArcGen Pipeline Complete] Total execution time: {total_time:.2f}s\n")

    return graph, tradeoff_table, report, srs
