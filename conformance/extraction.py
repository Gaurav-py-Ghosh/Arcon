import ast
import os
import warnings
from typing import Set, Dict, Any, Optional, List, Tuple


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
    Reads a Python file and returns a dictionary mapping imported modules
    to their metadata (line number and actual code snippet).
    """
    imports, _ = _parse_python_source(filepath)
    return imports

def iter_python_files(
    project_root: str,
    exclude_dirs: Optional[List[str]] = None
):
    """Yield (module_name, rel_posix_path, abs_filepath) for project Python files while pruning heavy cache dirs."""
    default_excludes = {
        ".venv", "venv", "__pycache__", ".git", ".idea", ".vscode",
        "node_modules", ".next", ".pytest_cache", ".mypy_cache", ".ruff_cache",
        "conformance_sessions", "graphify-out", ".turbo", "dist", "build", "htmlcov",
        "test_codebases",
    }
    all_excludes = default_excludes | set(exclude_dirs or [])
    root_abs = os.path.abspath(project_root)

    for root, dirs, files in os.walk(project_root):
        rel_root = os.path.relpath(root, root_abs).replace("\\", "/")
        if rel_root == ".":
            rel_root = ""

        # Prune excluded directories in-place (skip dot-dirs, caches, and test_codebases)
        dirs[:] = [
            d for d in dirs
            if d not in all_excludes
            and not d.startswith(".")
            and not d.startswith("venv-")
            and not d.endswith(".egg-info")
            and not os.path.isfile(os.path.join(root, d, "pyvenv.cfg"))
        ]

        for file in files:
            if not file.endswith(".py"):
                continue
            filepath = os.path.join(root, file)
            rel_path = os.path.relpath(filepath, project_root)
            rel_posix = rel_path.replace(os.sep, "/")
            if file == "__init__.py":
                module_name = os.path.dirname(rel_path).replace(os.sep, ".")
                if not module_name:  # Root __init__.py
                    continue
            else:
                module_name = rel_posix[:-3].replace("/", ".")
            yield module_name, rel_posix, filepath


def scan_project_ast(
    project_root: str,
    exclude_dirs: Optional[List[str]] = None,
) -> Tuple[Dict[str, Dict[str, Dict[str, Any]]], Dict[str, str], Set[str]]:
    """
    Single-pass project AST scan returning:
      - dependencies: { module_name: { target_module: {'line_number': int, 'code_snippet': str} } }
      - module_to_file: { module_name: rel_posix_path }
      - composition_roots: set of module_names that are thin startup `main.py` entrypoints
    """
    dependencies: Dict[str, Dict[str, Dict[str, Any]]] = {}
    module_to_file: Dict[str, str] = {}
    composition_roots: Set[str] = set()
    for module_name, rel_posix, filepath in iter_python_files(project_root, exclude_dirs):
        imports, is_comp_root = _parse_python_source(filepath)
        dependencies[module_name] = imports
        module_to_file[module_name] = rel_posix
        if is_comp_root:
            composition_roots.add(module_name)
    return dependencies, module_to_file, composition_roots


def extract_project_dependencies(
    project_root: str,
    exclude_dirs: Optional[List[str]] = None
) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """
    Recursively scans a project directory for Python files and maps their dependencies
    along with line numbers and code snippets.
    Returns: { source_module: { target_module: {'line_number': int, 'code_snippet': str} } }
    """
    dependencies, _, _ = scan_project_ast(project_root, exclude_dirs)
    return dependencies


def read_module_source(project_root, module: str) -> str:
    """Inverse of the naming above: a.b -> a/b.py, or a/b/__init__.py for a package. '' if missing."""
    base = os.path.join(str(project_root), *module.split("."))
    for candidate in (base + ".py", os.path.join(base, "__init__.py")):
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
