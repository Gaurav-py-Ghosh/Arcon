from itertools import islice
import networkx as nx
from typing import Dict, Set, List, Tuple
from conformance.extraction import extract_project_dependencies

# Standard library modules to visually de-emphasize (still shown but styled differently)
STDLIB_MODULES = {
    "os", "sys", "re", "json", "math", "time", "datetime", "collections",
    "itertools", "functools", "pathlib", "typing", "abc", "io", "copy",
    "hashlib", "uuid", "random", "string", "struct", "socket", "threading",
    "multiprocessing", "subprocess", "shutil", "tempfile", "glob", "fnmatch",
    "logging", "warnings", "traceback", "inspect", "ast", "dis", "types",
    "enum", "dataclasses", "contextlib", "weakref", "gc", "platform",
    "unittest", "http", "urllib", "email", "html", "xml", "csv", "sqlite3",
    "base64", "binascii", "codecs", "locale", "gettext", "argparse", "textwrap",
    # Node.js built-ins (avoiding overloaded names like "domain", "util", "module", "process")
    "assert", "buffer", "child_process", "crypto", "dgram", "dns", "events",
    "fs", "http2", "https", "net", "perf_hooks", "querystring", "readline",
    "stream", "timers", "tls", "tty", "url", "v8", "vm", "worker_threads", "zlib",
}

def _resolve_internal_target(
    source_module: str,
    target_module: str,
    internal_modules: Set[str],
    package_roots: Set[str],
) -> str | None:
    """Resolve `target_module` to an internal node, preferring nested service packages over root name collisions."""
    parts = source_module.split(".")
    # For standalone root files (e.g. `app.py`), check if a nested sub-project defines its own matching package first.
    if len(parts) > 1 and (target_module not in internal_modules or ("." not in target_module and target_module not in package_roots)):
        for cut in range(len(parts) - 1, 0, -1):
            candidate = f"{'.'.join(parts[:cut])}.{target_module}"
            if candidate in internal_modules:
                return candidate
    if target_module in internal_modules:
        return target_module
    root_import = target_module.split(".")[0]
    if root_import in internal_modules and ("." not in target_module or root_import in package_roots):
        return root_import
    return None


def build_dependency_graph(dependencies: Dict[str, Set[str]]) -> nx.DiGraph:
    """
    Converts a dictionary of dependencies into a rich NetworkX Directed Graph.
    Shows ALL imports (internal, stdlib, and external) as different node types.
    """
    G = nx.DiGraph()
    
    internal_modules = set(dependencies.keys())
    package_roots = {m.split(".")[0] for m in internal_modules if "." in m}

    for source_module, imports in dependencies.items():
        # Always add the source node as "internal"
        if not G.has_node(source_module):
            G.add_node(source_module, node_type="internal")
            
        for target_module in imports:
            # Strip Python sub-modules to get root package ("os.path" -> "os"), but keep npm package names intact
            if "@" in target_module or "/" in target_module or "-" in target_module:
                root_import = target_module
            else:
                root_import = target_module.split(".")[0]

            # Extract line number and code snippet if available
            meta = imports.get(target_module, {}) if isinstance(imports, dict) else {}
            line_no = meta.get("line_number")
            snippet = meta.get("code_snippet")

            target_key = _resolve_internal_target(source_module, target_module, internal_modules, package_roots)
            if target_key is not None:
                # It's an internal project file - draw the edge
                G.add_node(target_key, node_type="internal")
                G.add_edge(source_module, target_key, line_number=line_no, code_snippet=snippet)
            elif target_module.startswith("node:") or root_import in STDLIB_MODULES:
                # It's a Python or Node standard library module
                std_key = root_import[5:] if root_import.startswith("node:") else root_import
                if not G.has_node(std_key):
                    G.add_node(std_key, node_type="stdlib")
                G.add_edge(source_module, std_key, line_number=line_no, code_snippet=snippet)
            else:
                # Avoid attaching an unresolved dotted sub-project import onto an unrelated root internal script.
                ext_key = target_module if root_import in internal_modules else root_import
                if not G.has_node(ext_key):
                    G.add_node(ext_key, node_type="external")
                G.add_edge(source_module, ext_key, line_number=line_no, code_snippet=snippet)
                
    return G

def find_cycles(G: nx.DiGraph, max_cycles: int = 100) -> List[List[str]]:
    """
    Finds circular dependencies among internal project nodes.
    Uses O(V+E) Tarjan SCCs as a fast-path so acyclic graphs skip Johnson's algorithm,
    and caps cycle enumeration at `max_cycles` to avoid exponential blowup on cyclic repos.
    """
    internal_nodes = [n for n, d in G.nodes(data=True) if d.get("node_type") == "internal"]
    internal_subgraph = G.subgraph(internal_nodes)

    cyclic_nodes: Set[str] = set()
    for scc in nx.strongly_connected_components(internal_subgraph):
        if len(scc) > 1:
            cyclic_nodes.update(scc)
        elif len(scc) == 1:
            node = next(iter(scc))
            if internal_subgraph.has_edge(node, node):
                cyclic_nodes.add(node)

    if not cyclic_nodes:
        return []

    try:
        return list(islice(nx.simple_cycles(internal_subgraph.subgraph(cyclic_nodes)), max_cycles))
    except nx.NetworkXNoCycle:
        return []

if __name__ == "__main__":
    import os
    import sys
    
    if len(sys.argv) > 1:
        project_dir = os.path.abspath(sys.argv[1])
    else:
        project_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        
    print(f"Extracting dependencies from: {project_dir}")
    raw_deps = extract_project_dependencies(project_dir)
    
    print("Building Directed Graph...")
    G = build_dependency_graph(raw_deps)
    
    internal = [n for n, d in G.nodes(data=True) if d.get("node_type") == "internal"]
    stdlib   = [n for n, d in G.nodes(data=True) if d.get("node_type") == "stdlib"]
    external = [n for n, d in G.nodes(data=True) if d.get("node_type") == "external"]
    
    print(f"\n--- Graph Statistics ---")
    print(f"Internal Modules : {len(internal)}")
    print(f"Stdlib Modules   : {len(stdlib)}")
    print(f"External Packages: {len(external)}")
    print(f"Total Edges      : {G.number_of_edges()}")
    
    print("\n--- Cycle Detection (internal only) ---")
    cycles = find_cycles(G)
    if not cycles:
        print("[OK] No circular dependencies found!")
    else:
        print(f"[ERROR] Found {len(cycles)} circular dependencies:")
        for cycle in cycles:
            path = " -> ".join(cycle) + f" -> {cycle[0]}"
            print(f"  {path}")
