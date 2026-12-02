import ast
import json
import os
import posixpath
import re
import warnings
from typing import Any, Dict, List, Optional, Set, Tuple

PYTHON_EXTS = (".py",)
JS_TS_EXTS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
SUPPORTED_SOURCE_EXTS = PYTHON_EXTS + JS_TS_EXTS

_ASSET_EXTS = (
    ".css", ".scss", ".sass", ".less",
    ".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".woff", ".woff2", ".ttf",
)
_SKIP_JS_CONFIG_PREFIXES = (
    "next.config.", "tailwind.config.", "postcss.config.", "vite.config.",
    "vitest.config.", "jest.config.", "eslint.config.", "babel.config.",
    "webpack.config.", "rollup.config.", "playwright.config.",
)
_SAFE_NODE_STDLIB = {
    "assert", "buffer", "child_process", "crypto", "dgram", "dns", "fs",
    "http", "http2", "https", "net", "os", "path", "perf_hooks", "querystring",
    "readline", "stream", "timers", "tls", "tty", "url", "v8", "vm",
    "worker_threads", "zlib",
}

_DEFAULT_EXCLUDES = {
    ".venv", "venv", "__pycache__", ".git", ".idea", ".vscode",
    "node_modules", ".next", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    "conformance_sessions", "graphify-out", ".turbo", "dist", "build", "htmlcov",
    "test_codebases", "out", "coverage", ".svelte-kit", ".nuxt", "storybook-static", "public",
}

_JS_IMPORT_FROM_RE = re.compile(
    r"\bimport\s+(?:type\s+)?[A-Za-z0-9_$*\s,{}]+?\s+from\s*['\"]([^'\"]+)['\"]"
)
_JS_EXPORT_FROM_RE = re.compile(
    r"\bexport\s+(?:type\s+)?(?:\*(?:\s+as\s+[A-Za-z0-9_$]+)?|\{[^{};]*\})\s*from\s*['\"]([^'\"]+)['\"]"
)
_JS_SIDE_EFFECT_IMPORT_RE = re.compile(r"\bimport\s*['\"]([^'\"]+)['\"]")
_JS_DYNAMIC_OR_REQUIRE_RE = re.compile(r"\b(?:require|import)\s*\(\s*['\"]([^'\"]+)['\"]\s*\)")


def _parse_python_source(filepath: str) -> Tuple[Dict[str, Dict[str, Any]], bool]:
    """Read and AST-parse a Python file once, returning (imports, is_composition_root)."""
    imports: Dict[str, Dict[str, Any]] = {}
    try:
        with open(filepath, "r", encoding="utf-8") as file:
            file_content = file.read()
    except Exception:
        return imports, False

    lines = file_content.splitlines()

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            tree = ast.parse(file_content, filename=filepath)
    except SyntaxError:
        return imports, False

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            lineno = getattr(node, "lineno", 1)
            code_line = lines[lineno - 1].strip() if 0 < lineno <= len(lines) else ""
            for alias in node.names:
                imports[alias.name] = {
                    "line_number": lineno,
                    "code_snippet": code_line,
                }
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                lineno = getattr(node, "lineno", 1)
                code_line = lines[lineno - 1].strip() if 0 < lineno <= len(lines) else ""
                prefix = "." * node.level if node.level > 0 else ""
                target_mod = f"{prefix}{node.module}"
                imports[target_mod] = {
                    "line_number": lineno,
                    "code_snippet": code_line,
                }

    is_comp_root = False
    if os.path.basename(filepath) == "main.py" and "__main__" in file_content:
        non_empty = [ln for ln in lines if ln.strip() and not ln.strip().startswith("#")]
        if len(non_empty) <= 45:
            has_defs = any(
                isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                for n in tree.body
            )
            is_comp_root = not has_defs

    return imports, is_comp_root


def extract_imports_from_file(filepath: str) -> Dict[str, Dict[str, Any]]:
    """
    Reads a supported source file (.py, .ts, .tsx, .js, .jsx, .mjs, .cjs) and returns a
    dictionary mapping imported modules to their metadata (line number and code snippet).
    """
    ext = os.path.splitext(filepath)[1].lower()
    if ext in JS_TS_EXTS:
        root = os.path.dirname(os.path.abspath(filepath))
        rel_posix = os.path.basename(filepath)
        ts_configs = _load_ts_configs(root, set(_DEFAULT_EXCLUDES))
        imports, _ = _parse_js_ts_source(filepath, rel_posix, {}, ts_configs)
        return imports
    imports, _ = _parse_python_source(filepath)
    return imports


def _is_skipped_dir(dirname: str, full_dir: str, all_excludes: Set[str]) -> bool:
    return (
        dirname in all_excludes
        or dirname.startswith(".")
        or dirname.startswith("venv-")
        or dirname.endswith(".egg-info")
        or os.path.isfile(os.path.join(full_dir, "pyvenv.cfg"))
    )


def _strip_js_comments_preserving_lines(source: str) -> str:
    """Strip JS/TS comments while preserving strings and 1:1 newline line numbers."""
    out: List[str] = []
    n = len(source)
    i = 0
    state = "normal"

    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""

        if state == "normal":
            if ch == "/" and nxt == "/":
                out.append("  ")
                i += 2
                state = "line_comment"
                continue
            if ch == "/" and nxt == "*":
                out.append("  ")
                i += 2
                state = "block_comment"
                continue
            if ch == "'":
                state = "single"
                out.append(ch)
            elif ch == '"':
                state = "double"
                out.append(ch)
            elif ch == "`":
                state = "template"
                out.append(ch)
            else:
                out.append(ch)
            i += 1
        elif state == "line_comment":
            if ch == "\n":
                out.append("\n")
                state = "normal"
            else:
                out.append(" ")
            i += 1
        elif state == "block_comment":
            if ch == "*" and nxt == "/":
                out.append("  ")
                i += 2
                state = "normal"
            elif ch == "\n":
                out.append("\n")
                i += 1
            else:
                out.append(" ")
                i += 1
        else:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(source[i + 1])
                i += 2
                continue
            if state in ("single", "double") and ch == "\n":
                state = "normal"
            elif (state == "single" and ch == "'") or (state == "double" and ch == '"') or (state == "template" and ch == "`"):
                state = "normal"
            i += 1

    return "".join(out)


def _parse_jsonc(raw: str) -> Dict[str, Any]:
    """Parse JSON with JS/TS comments and trailing commas safely."""
    if not raw or not raw.strip():
        return {}
    no_comments = _strip_js_comments_preserving_lines(raw)
    no_trailing = re.sub(r",\s*([}\]])", r"\1", no_comments)
    try:
        parsed = json.loads(no_trailing)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _load_tsconfig_compiler_options(cfg_path: str, seen: Optional[Set[str]] = None) -> Dict[str, Any]:
    """Read `compilerOptions` from a tsconfig/jsconfig file, following local relative `extends`."""
    abs_path = os.path.abspath(cfg_path)
    visited = set(seen or set())
    if abs_path in visited or not os.path.isfile(abs_path):
        return {}
    visited.add(abs_path)

    try:
        raw = open(abs_path, "r", encoding="utf-8", errors="replace").read()
    except Exception:
        return {}
    data = _parse_jsonc(raw)
    opts = dict(data.get("compilerOptions") or {})

    ext_val = data.get("extends")
    if isinstance(ext_val, str) and ext_val.strip():
        ext_rel = ext_val.strip()
        if not ext_rel.endswith(".json"):
            ext_rel_json = f"{ext_rel}.json"
        else:
            ext_rel_json = ext_rel
        cand = os.path.join(os.path.dirname(abs_path), ext_rel_json)
        if not os.path.isfile(cand):
            cand = os.path.join(os.path.dirname(abs_path), ext_rel)
        parent_opts = _load_tsconfig_compiler_options(cand, visited)
        merged = dict(parent_opts)
        merged.update(opts)
        if "paths" not in opts and isinstance(parent_opts.get("paths"), dict):
            merged["paths"] = parent_opts["paths"]
        opts = merged
    return opts


def _load_ts_configs(project_root: str, all_excludes: Set[str]) -> List[Dict[str, Any]]:
    """Discover tsconfig.json / tsconfig.base.json / jsconfig.json sorted deepest config_dir first."""
    configs: List[Dict[str, Any]] = []
    root_abs = os.path.abspath(project_root)

    for root, dirs, files in os.walk(project_root):
        dirs[:] = sorted(d for d in dirs if not _is_skipped_dir(d, os.path.join(root, d), all_excludes))
        for cfg_name in ("tsconfig.json", "tsconfig.base.json", "jsconfig.json"):
            if cfg_name not in files:
                continue
            cfg_abs = os.path.join(root, cfg_name)
            rel_dir = os.path.relpath(os.path.abspath(root), root_abs).replace(os.sep, "/")
            if rel_dir == ".":
                rel_dir = ""
            opts = _load_tsconfig_compiler_options(cfg_abs)
            raw_base = opts.get("baseUrl")
            if isinstance(raw_base, str) and raw_base.strip():
                base_clean = raw_base.strip().replace("\\", "/")
                joined_base = posixpath.join(rel_dir, base_clean) if rel_dir else base_clean
                base_url = posixpath.normpath(joined_base).lstrip("./")
                if base_url == ".":
                    base_url = ""
            else:
                base_url = ""
            raw_paths = opts.get("paths")
            paths: Dict[str, List[str]] = {}
            if isinstance(raw_paths, dict):
                for pat, tgts in raw_paths.items():
                    if isinstance(pat, str) and isinstance(tgts, list):
                        clean_tgts = [str(t).strip() for t in tgts if isinstance(t, str) and str(t).strip()]
                        if clean_tgts:
                            paths[pat] = clean_tgts
            configs.append({
                "config_dir": rel_dir,
                "base_url": base_url,
                "has_explicit_base_url": isinstance(raw_base, str) and bool(raw_base.strip()),
                "paths": paths,
            })

    configs.sort(key=lambda c: (-c["config_dir"].count("/") if c["config_dir"] else 1, -len(c["config_dir"])))
    return configs


def _lookup_js_ts_candidate(candidate_posix: str, rel_lookup: Dict[str, str]) -> Optional[str]:
    norm = posixpath.normpath(candidate_posix).lstrip("./")
    if not norm or norm == ".":
        return rel_lookup.get("index")
    for probe in (norm,):
        if probe in rel_lookup:
            return rel_lookup[probe]
    for esm_ext in (".js", ".jsx", ".mjs", ".cjs"):
        if norm.endswith(esm_ext):
            stripped = norm[: -len(esm_ext)]
            if stripped in rel_lookup:
                return rel_lookup[stripped]
    return None


def _resolve_js_ts_specifier(
    spec: str,
    rel_posix: str,
    rel_lookup: Dict[str, str],
    ts_configs: List[Dict[str, Any]],
) -> Optional[str]:
    """Resolve a JS/TS module specifier to an internal module name, stdlib name, or npm package."""
    spec = (spec or "").strip()
    if not spec:
        return None
    low = spec.lower().split("?", 1)[0].split("#", 1)[0]
    if any(low.endswith(ext) for ext in _ASSET_EXTS):
        return None

    # 1. Relative specifier
    if spec.startswith("./") or spec.startswith("../") or spec in (".", ".."):
        cur_dir = posixpath.dirname(rel_posix)
        cand = posixpath.join(cur_dir, spec) if cur_dir else spec
        resolved = _lookup_js_ts_candidate(cand, rel_lookup)
        if resolved:
            return resolved
        norm_rel = posixpath.normpath(cand).lstrip("./")
        return norm_rel.replace("/", ".") if norm_rel and norm_rel != "." else None

    # 2. Nearest applicable tsconfig/jsconfig paths and baseUrl
    matching_cfgs = [
        cfg for cfg in ts_configs
        if not cfg["config_dir"] or rel_posix.startswith(cfg["config_dir"] + "/")
    ]
    for cfg in matching_cfgs:
        cfg_anchor = cfg["base_url"] or cfg["config_dir"]
        for pattern, targets in (cfg.get("paths") or {}).items():
            matched_sub: Optional[str] = None
            if "*" in pattern:
                prefix, suffix = pattern.split("*", 1)
                if (
                    spec.startswith(prefix)
                    and spec.endswith(suffix)
                    and len(spec) >= len(prefix) + len(suffix)
                ):
                    end_idx = len(spec) - len(suffix) if suffix else len(spec)
                    matched_sub = spec[len(prefix):end_idx]
            elif spec == pattern:
                matched_sub = ""

            if matched_sub is not None:
                for tgt in targets:
                    replaced = tgt.replace("*", matched_sub) if "*" in tgt else tgt
                    joined = posixpath.join(cfg_anchor, replaced) if cfg_anchor else replaced
                    resolved = _lookup_js_ts_candidate(joined, rel_lookup)
                    if resolved:
                        return resolved

        if cfg.get("has_explicit_base_url"):
            joined = posixpath.join(cfg["base_url"], spec) if cfg["base_url"] else spec
            resolved = _lookup_js_ts_candidate(joined, rel_lookup)
            if resolved:
                return resolved

    # 3. Zero-config @/ or ~/ alias fallback
    if spec.startswith("@/") or spec.startswith("~/"):
        rest = spec[2:]
        candidates: List[str] = []
        if "/src/" in rel_posix:
            pkg_prefix = rel_posix.split("/src/", 1)[0]
            candidates.append(f"{pkg_prefix}/src/{rest}")
        candidates.extend([f"src/{rest}", rest])
        for cand in candidates:
            resolved = _lookup_js_ts_candidate(cand, rel_lookup)
            if resolved:
                return resolved

    # 4. Node built-ins (avoiding ambiguous npm names like domain/util)
    if spec.startswith("node:"):
        seg = spec[5:].split("/", 1)[0]
        return seg if seg in _SAFE_NODE_STDLIB else f"node:{seg}"
    bare_root = spec.split("/", 1)[0]
    if bare_root in _SAFE_NODE_STDLIB:
        return bare_root

    # 5. External npm package
    if spec.startswith("@") and "/" in spec:
        return "/".join(spec.split("/")[:2])
    return bare_root


def _parse_js_ts_source(
    filepath: str,
    rel_posix: str,
    rel_lookup: Dict[str, str],
    ts_configs: List[Dict[str, Any]],
) -> Tuple[Dict[str, Dict[str, Any]], bool]:
    """Extract JS/TS static/dynamic imports & re-exports while preserving exact line numbers."""
    imports: Dict[str, Dict[str, Any]] = {}
    try:
        with open(filepath, "r", encoding="utf-8", errors="replace") as f:
            file_content = f.read()
    except Exception:
        return imports, False

    orig_lines = file_content.splitlines()
    stripped = _strip_js_comments_preserving_lines(file_content)

    matches: List[Tuple[int, str]] = []
    for rx in (
        _JS_IMPORT_FROM_RE,
        _JS_EXPORT_FROM_RE,
        _JS_SIDE_EFFECT_IMPORT_RE,
        _JS_DYNAMIC_OR_REQUIRE_RE,
    ):
        for m in rx.finditer(stripped):
            matches.append((m.start(), m.group(1)))

    matches.sort(key=lambda item: item[0])
    for pos, raw_spec in matches:
        target_mod = _resolve_js_ts_specifier(raw_spec, rel_posix, rel_lookup, ts_configs)
        if not target_mod or target_mod in imports:
            continue
        lineno = stripped.count("\n", 0, pos) + 1
        code_line = orig_lines[lineno - 1].strip() if 0 < lineno <= len(orig_lines) else ""
        imports[target_mod] = {
            "line_number": lineno,
            "code_snippet": code_line,
        }

    is_comp_root = False
    base_name = os.path.basename(filepath)
    if base_name in ("main.ts", "main.tsx", "index.tsx"):
        non_empty = [ln for ln in stripped.splitlines() if ln.strip()]
        if len(non_empty) <= 45:
            has_startup_call = any(m in stripped for m in ("createRoot(", "ReactDOM.render(", ".listen("))
            has_exports = bool(re.search(r"^\s*export\s+(?:async\s+)?(?:class|function)\b", stripped, re.MULTILINE))
            is_comp_root = has_startup_call and not has_exports

    return imports, is_comp_root


def iter_project_files(
    project_root: str,
    exclude_dirs: Optional[List[str]] = None,
):
    """Yield (module_name, rel_posix_path, abs_filepath, lang) for Python & JS/TS project files."""
    all_excludes = set(_DEFAULT_EXCLUDES) | set(exclude_dirs or [])
    seen_modules: Set[str] = set()

    for root, dirs, files in os.walk(project_root):
        dirs[:] = sorted(d for d in dirs if not _is_skipped_dir(d, os.path.join(root, d), all_excludes))
        ordered_files = sorted(files, key=lambda fn: (0 if fn.endswith(".py") else 1, fn))

        for file in ordered_files:
            ext = os.path.splitext(file)[1].lower()
            if ext not in SUPPORTED_SOURCE_EXTS:
                continue

            filepath = os.path.join(root, file)
            rel_path = os.path.relpath(filepath, project_root)
            rel_posix = rel_path.replace(os.sep, "/")

            if ext == ".py":
                if file == "__init__.py":
                    module_name = os.path.dirname(rel_path).replace(os.sep, ".")
                    if not module_name:
                        continue
                else:
                    module_name = rel_posix[:-3].replace("/", ".")
                seen_modules.add(module_name)
                yield module_name, rel_posix, filepath, "python"
                continue

            low_name = file.lower()
            if low_name.endswith(".d.ts") or low_name.endswith(".min.js"):
                continue
            if any(low_name.startswith(p) for p in _SKIP_JS_CONFIG_PREFIXES):
                continue

            stem_posix = rel_posix[: -len(ext)]
            base_stem = os.path.splitext(file)[0]
            if base_stem == "index":
                dir_posix = posixpath.dirname(rel_posix)
                module_name = dir_posix.replace("/", ".") if dir_posix else "index"
            else:
                module_name = stem_posix.replace("/", ".")

            if module_name in seen_modules:
                module_name = f"{module_name}_{ext.lstrip('.')}"
            seen_modules.add(module_name)
            yield module_name, rel_posix, filepath, "js_ts"


def iter_python_files(
    project_root: str,
    exclude_dirs: Optional[List[str]] = None
):
    """Yield (module_name, rel_posix_path, abs_filepath) for project Python files while pruning heavy cache dirs."""
    for module_name, rel_posix, filepath, lang in iter_project_files(project_root, exclude_dirs):
        if lang == "python":
            yield module_name, rel_posix, filepath


def scan_project_ast(
    project_root: str,
    exclude_dirs: Optional[List[str]] = None,
) -> Tuple[Dict[str, Dict[str, Dict[str, Any]]], Dict[str, str], Set[str]]:
    """
    Single-pass polyglot AST/import scan (Python + TypeScript/JavaScript) returning:
      - dependencies: { module_name: { target_module: {'line_number': int, 'code_snippet': str} } }
      - module_to_file: { module_name: rel_posix_path }
      - composition_roots: set of module_names that are thin startup entrypoints
    """
    all_excludes = set(_DEFAULT_EXCLUDES) | set(exclude_dirs or [])
    discovered = list(iter_project_files(project_root, exclude_dirs))

    module_to_file: Dict[str, str] = {}
    rel_lookup: Dict[str, str] = {}
    for module_name, rel_posix, _filepath, lang in discovered:
        module_to_file[module_name] = rel_posix
        rel_lookup[rel_posix] = module_name
        stem = rel_posix.rsplit(".", 1)[0]
        rel_lookup.setdefault(stem, module_name)
        base = posixpath.basename(rel_posix)
        dir_posix = posixpath.dirname(rel_posix)
        if lang == "python" and base == "__init__.py" and dir_posix:
            rel_lookup.setdefault(dir_posix, module_name)
        elif lang == "js_ts" and base.rsplit(".", 1)[0] == "index" and dir_posix:
            rel_lookup.setdefault(dir_posix, module_name)

    has_js_ts = any(lang == "js_ts" for _m, _r, _f, lang in discovered)
    ts_configs = _load_ts_configs(project_root, all_excludes) if has_js_ts else []

    dependencies: Dict[str, Dict[str, Dict[str, Any]]] = {}
    composition_roots: Set[str] = set()
    for module_name, rel_posix, filepath, lang in discovered:
        if lang == "python":
            imports, is_comp_root = _parse_python_source(filepath)
        else:
            imports, is_comp_root = _parse_js_ts_source(filepath, rel_posix, rel_lookup, ts_configs)
        dependencies[module_name] = imports
        if is_comp_root:
            composition_roots.add(module_name)
    return dependencies, module_to_file, composition_roots


def extract_project_dependencies(
    project_root: str,
    exclude_dirs: Optional[List[str]] = None
) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """
    Recursively scans a project directory for Python & JS/TS files and maps their dependencies
    along with line numbers and code snippets.
    Returns: { source_module: { target_module: {'line_number': int, 'code_snippet': str} } }
    """
    dependencies, _, _ = scan_project_ast(project_root, exclude_dirs)
    return dependencies


def read_module_source(project_root, module: str) -> str:
    """Inverse of the naming above: a.b -> a/b.{py,ts,tsx,...} or a/b/{__init__.py,index.ts,...}. '' if missing."""
    base = os.path.join(str(project_root), *module.split("."))
    candidates: List[str] = [base + ".py", os.path.join(base, "__init__.py")]
    for ext in JS_TS_EXTS:
        candidates.append(base + ext)
    for ext in JS_TS_EXTS:
        candidates.append(os.path.join(base, "index" + ext))
    for candidate in candidates:
        if os.path.isfile(candidate):
            with open(candidate, "r", encoding="utf-8", errors="replace") as f:
                return f.read()
    return ""

if __name__ == "__main__":
    # Test on the root archon directory
    project_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    print(f"Scanning project directory: {project_dir}\n")
    
    deps = extract_project_dependencies(project_dir)
    
    # Print the dependency map in a readable way
    for module, imports in deps.items():
        print(f"[{module}] imports:")
        if not imports:
            print("  (Nothing)")
        for imp in sorted(imports):
            print(f"  -> {imp}")
        print()
