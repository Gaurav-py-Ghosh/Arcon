"""Self-architecture regression guardrails for core Archon packages."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from conformance.checker import check_architecture
from conformance.extraction import scan_project_ast
from conformance.graph import build_dependency_graph, find_cycles
from conformance.layer_matching import resolve_layer_mapping


def test_archon_self_architecture_clean():
    ruleset_path = ROOT / "conformance" / "fixtures" / "archon_architecture.json"
    ruleset = json.loads(ruleset_path.read_text(encoding="utf-8"))

    deps, _module_to_file, _comp_roots = scan_project_ast(
        str(ROOT),
        exclude_dirs=["test_codebases", "tests", "copilot_ide", "experiments", "kube-pred", "jenkins", "generation"],
    )
    G = build_dependency_graph(deps)
    internal = [n for n, d in G.nodes(data=True) if d.get("node_type") == "internal"]
    mapping = resolve_layer_mapping(internal, ruleset, str(ruleset_path), provider="none", root_dir=str(ROOT))

    unclassified = [m for m in internal if mapping.get(m) == "unclassified"]
    assert unclassified == [], f"Unexpected unclassified modules: {unclassified}"
    assert find_cycles(G) == [], f"Unexpected circular dependencies: {find_cycles(G)}"

    report = check_architecture(G, mapping, ruleset)
    assert report.score == 100.0
    assert report.violations == []
