"""Shared deterministic & LLM-assisted layer resolution for CLI and Conformance Studio."""
from __future__ import annotations

import fnmatch
import re
from typing import Any, Callable, Dict, List, Optional, Pattern, Tuple


def compile_layer_matchers(
    layers_def: List[Dict[str, Any]],
) -> List[Tuple[str, Tuple[Pattern[str], ...]]]:
    """Pre-compile layer glob patterns to case-insensitive regexes for fast repeated lookups."""
    compiled: List[Tuple[str, Tuple[Pattern[str], ...]]] = []
    for layer in layers_def:
        name = layer["name"]
        regexes = tuple(
            re.compile(fnmatch.translate(p.lower()))
            for p in (layer.get("match_patterns") or [])
            if p
        )
        if regexes:
            compiled.append((name, regexes))
    return compiled


def match_layer_by_patterns(
    module_name: str,
    layers_def: List[Dict[str, Any]],
    compiled_matchers: Optional[List[Tuple[str, Tuple[Pattern[str], ...]]]] = None,
    match_basename: bool = False,
) -> Optional[str]:
    """Match a module name against blueprint glob patterns."""
    matchers = compiled_matchers if compiled_matchers is not None else compile_layer_matchers(layers_def)
    mod_lower = module_name.lower()
    base_lower = mod_lower.rsplit(".", 1)[-1] if match_basename else ""
    for layer_name, regexes in matchers:
        for rx in regexes:
            if rx.match(mod_lower):
                return layer_name
            if match_basename and (rx.match(base_lower) or rx.match(f"*{mod_lower}*")):
                return layer_name
    return None


def heuristic_layer_classify(module_name: str) -> str:
    """Keyword layer classifier for modules not matched by blueprint glob patterns."""
    parts = module_name.lower().split(".")
    base = parts[-1]
    full = module_name.lower()

    explicit = {
        "domain": "Domain",
        "entities": "Domain",
        "application": "Application",
        "use_cases": "Application",
        "usecases": "Application",
        "presentation": "Presentation",
        "components": "Presentation",
        "pages": "Presentation",
        "views": "Presentation",
        "controllers": "Presentation",
        "infrastructure": "Infrastructure",
        "repositories": "Infrastructure",
        "adapters": "Infrastructure",
    }
    for part in parts[:-1] + [base]:
        if part in explicit:
            return explicit[part]

    if (
        "tests" in parts[:-1]
        or "test" in parts[:-1]
        or "__tests__" in parts[:-1]
        or (len(parts) >= 2 and parts[-1] in ("test", "spec"))
        or base.startswith("test_")
        or base.endswith("_test")
        or base.endswith("_spec")
        or base == "conftest"
    ):
        return "Application"

    if base in ["app", "main", "cli", "interactive_cli"] and any(k in full for k in ["ui", "frontend", "cli"]):
        return "Presentation"
    if any(k in base for k in ["agent", "service", "workflow", "use_case", "pipeline", "orchestrat", "process", "generate", "heal", "evaluator", "judge", "ablation", "elicitation", "generator", "flow"]):
        return "Application"
    if any(k in base for k in ["model", "entity", "schema", "domain", "check", "extract", "graph", "core", "rule", "scorer", "metric", "parser", "catalog", "validator", "pattern"]):
        return "Domain"
    if any(k in base for k in ["db", "repo", "store", "client", "adapter", "sql", "redis", "visual", "driver", "util", "tool", "config", "chunker", "scip", "search", "loader", "workspace", "storage", "data"]):
        return "Infrastructure"
    if any(k in base for k in ["monitor", "telemetry", "log", "trace", "health"]):
        return "Observability"
    if any(k in base for k in ["component", "page", "view", "controller", "modal", "dialog", "widget", "screen"]):
        return "Presentation"

    return "Application"


def resolve_layer_mapping(
    modules: List[str],
    ruleset: Dict[str, Any],
    ruleset_path: str = "",
    provider: Optional[str] = None,
    root_dir: Optional[str] = None,
    warn_fn: Optional[Callable[[str], None]] = None,
    info_fn: Optional[Callable[[str], None]] = None,
) -> Dict[str, str]:
    """Resolve modules to architectural layers via glob patterns, package names, and optional LLM."""
    mapping: Dict[str, str] = {}
    unresolved: List[str] = []
    layers = ruleset.get("layers", [])
    compiled = compile_layer_matchers(layers)

    for mod in modules:
        assigned = match_layer_by_patterns(mod, layers, compiled_matchers=compiled, match_basename=True)

        if not assigned:
            mod_parts = [p.lower() for p in mod.split(".")]
            for layer in layers:
                if layer["name"].lower() in mod_parts:
                    assigned = layer["name"]
                    break

        if assigned:
            mapping[mod] = assigned
        else:
            unresolved.append(mod)

    if unresolved and provider and provider != "none":
        if info_fn:
            info_fn(f"🤖 Invoking AI Classifier ({provider}) for {len(unresolved)} ambiguous module(s)...")
        try:
            from conformance.classifier_agent import classify_modules_with_ruleset

            ai_result = classify_modules_with_ruleset(
                modules=unresolved,
                ruleset=ruleset,
                model_choice=provider,
                root_dir=root_dir,
            )
            mapping.update(ai_result.mapping)
            if provider.startswith("kev") and info_fn:
                info_fn(f"   {ai_result.reasoning}")
        except Exception as e:
            if warn_fn:
                warn_fn(f"⚠️  AI classification warning: {e}. Defaulting unresolved to 'unclassified'.")
            for m in unresolved:
                if m not in mapping:
                    mapping[m] = "unclassified"
    else:
        for m in unresolved:
            mapping[m] = "unclassified"

    return mapping
