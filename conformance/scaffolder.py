"""Workspace Architecture Initializer & Polyglot Project Scaffolder (`archon init`)."""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Literal, Optional, Set, Tuple

from pydantic import BaseModel, Field

from conformance.agent_harness import (
    FilePatch,
    HarnessOverlay,
    apply_patches_with_undo,
    check_architecture_on_overlay,
)
from conformance.llm_gateway import complete_agent_step
from conformance.platform_config import load_workspace_session, save_workspace_session
from conformance.studio.arcgen_adapter import arcgen_rulesets, is_arcgen_graph
from conformance.studio.blueprints import FIXTURES_DIR, normalize_ruleset

StackType = Literal["python", "ts", "fullstack", "none"]

_BLUEPRINT_FILE_MAP = {
    "clean": "clean_architecture.json",
    "clean_architecture": "clean_architecture.json",
    "layered": "layered_architecture.json",
    "layered_architecture": "layered_architecture.json",
    "mvc": "mvc_architecture.json",
    "mvc_architecture": "mvc_architecture.json",
}

_LAYER_MATCH_PATTERNS: Dict[str, List[str]] = {
    "Domain": ["domain.*", "*.domain.*", "entities.*", "*.entities.*"],
    "Application": [
        "application.*", "*.application.*", "use_cases.*", "*.use_cases.*",
        "usecases.*", "*.usecases.*", "*.useCases*",
    ],
    "Presentation": [
        "presentation.*", "*.presentation.*", "api.*", "*.api.*", "routes.*", "*.routes.*",
        "components.*", "*.components.*", "pages.*", "*.pages.*", "views.*", "*.views.*",
        "ui.*", "*.ui.*",
    ],
    "Infrastructure": [
        "infrastructure.*", "*.infrastructure.*", "repositories.*", "*.repositories.*",
        "adapters.*", "*.adapters.*", "db.*", "*.db.*", "clients.*", "*.clients.*", "*.apiClient*",
    ],
    "Business": ["business.*", "*.business.*", "services.*", "*.services.*", "logic.*", "*.logic.*"],
    "DataAccess": [
        "data_access.*", "*.data_access.*", "dataaccess.*", "*.dataaccess.*",
        "repositories.*", "*.repositories.*", "db.*", "*.db.*",
    ],
    "Model": ["models.*", "*.models.*", "model.*", "*.model.*", "schema.*", "*.schema.*"],
    "View": [
        "views.*", "*.views.*", "view.*", "*.view.*",
        "components.*", "*.components.*", "ui.*", "*.ui.*",
    ],
    "Controller": [
        "controllers.*", "*.controllers.*", "controller.*", "*.controller.*",
        "routes.*", "*.routes.*", "api.*", "*.api.*",
    ],
}

_DEFAULT_GITIGNORE = """# Environments & caches
.venv/
venv/
node_modules/
__pycache__/
*.py[cod]
.env
.next/
out/
dist/
build/
.pytest_cache/

# Archon local runtime state (keep .archon/ruleset.json committed)
.archon/session.json
.archon/undo_stack.json
.archon/cache/
"""


class ScaffoldResult(BaseModel):
    """Structured result of initializing `.archon/ruleset.json` and project starter files."""

    workspace_path: str
    project_name: str
    blueprint_id: str = "workspace"
    ruleset_path: str
    stack: str = "python"
    created_files: List[str] = Field(default_factory=list)
    skipped_files: List[str] = Field(default_factory=list)
    undo_id: Optional[str] = None
    used_llm: bool = False
    conformance: Dict[str, Any] = Field(default_factory=dict)


def _clean_slug(name: str) -> str:
    return re.sub(r"[^a-z0-9-]+", "-", (name or "archon-app").lower()).strip("-") or "archon-app"


def infer_stack_from_prompt(prompt: str, default: str = "python") -> StackType:
    """Infer python / ts / fullstack stack keyword hints from a natural-language prompt."""
    low = (prompt or "").lower()
    wants_ts = any(k in low for k in ("typescript", "next.js", "nextjs", "react", "vite", "frontend", "tsx", "tailwind"))
    wants_py = any(k in low for k in ("python", "fastapi", "django", "flask", "backend", "pydantic"))
    if wants_ts and wants_py:
        return "fullstack"
    if wants_ts:
        return "ts"
    if wants_py:
        return "python"
    return default if default in ("python", "ts", "fullstack", "none") else "python"


def build_project_ruleset(
    project_name: str,
    blueprint: str = "clean",
    stack: str = "python",
    arcgen_graph: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build and validate a project `.archon/ruleset.json` with deterministic polyglot layer patterns."""
    if arcgen_graph and is_arcgen_graph(arcgen_graph):
        ruleset = arcgen_rulesets(arcgen_graph)[0]
    else:
        fname = _BLUEPRINT_FILE_MAP.get((blueprint or "clean").strip().lower(), "clean_architecture.json")
        fixture_path = FIXTURES_DIR / fname
        if not fixture_path.is_file():
            fixture_path = FIXTURES_DIR / "clean_architecture.json"
        ruleset = json.loads(fixture_path.read_text(encoding="utf-8"))

    ruleset = json.loads(json.dumps(ruleset))
    if project_name and project_name.strip():
        ruleset["project_name"] = project_name.strip()

    for layer in ruleset.get("layers", []):
        name = str(layer.get("name") or "")
        existing = list(layer.get("match_patterns") or [])
        extra = _LAYER_MATCH_PATTERNS.get(name, [f"{name.lower()}.*", f"*.{name.lower()}.*"])
        merged: List[str] = []
        for pat in existing + extra:
            if pat and pat not in merged:
                merged.append(pat)
        layer["match_patterns"] = merged

    meta = dict(ruleset.get("metadata") or {})
    meta.setdefault("source", "archon_init")
    meta["stack"] = stack
    ruleset["metadata"] = meta
    return normalize_ruleset(ruleset)


def _infer_style_from_ruleset(blueprint: str, ruleset: Dict[str, Any]) -> str:
    layer_names = {str(l.get("name") or "").lower() for l in ruleset.get("layers", [])}
    if {"presentation", "business", "dataaccess"} & layer_names and "domain" not in layer_names:
        return "layered"
    if {"model", "view", "controller"} <= layer_names:
        return "mvc"
    clean_bp = (blueprint or "clean").strip().lower()
    if clean_bp in ("layered", "layered_architecture"):
        return "layered"
    if clean_bp in ("mvc", "mvc_architecture"):
        return "mvc"
    return "clean"


def _arcgen_notes(arcgen_graph: Optional[Dict[str, Any]], layer_name: str) -> str:
    if not arcgen_graph or not isinstance(arcgen_graph.get("nodes"), list):
        return ""
    matched = [
        f"- {n.get('name', n.get('node_id'))}: {n.get('description') or ''}".strip()
        for n in arcgen_graph["nodes"]
        if str(n.get("layer") or "").lower() == layer_name.lower()
    ]
    if not matched:
        return ""
    return "ArcGen components:\n" + "\n".join(matched[:6])


def _allowed_pairs_from_ruleset(ruleset: Optional[Dict[str, Any]]) -> Set[Tuple[str, str]]:
    if not ruleset:
        return set()
    return {
        (str(r.get("source_layer") or ""), str(r.get("target_layer") or ""))
        for r in ruleset.get("rules", [])
        if r.get("type") == "allow"
    }


def _python_clean_files(
    project_name: str,
    prefix: str,
    allowed: Set[Tuple[str, str]],
    arcgen_graph: Optional[Dict[str, Any]],
) -> Dict[str, str]:
    files: Dict[str, str] = {}
    imp_prefix = f"{prefix}." if prefix else ""
    dir_prefix = f"{prefix}/" if prefix else ""

    for pkg in ("domain", "application", "infrastructure", "presentation"):
        files[f"{dir_prefix}{pkg}/__init__.py"] = f'"""{pkg.title()} layer for {project_name}."""\n'

    d_note = _arcgen_notes(arcgen_graph, "Domain")
    files[f"{dir_prefix}domain/entities.py"] = (
        f'"""Domain entities for {project_name}.\n\n{d_note}"""\n' if d_note else f'"""Domain entities for {project_name}."""\n'
    ) + (
        "from dataclasses import dataclass\n\n\n"
        "@dataclass(frozen=True)\n"
        "class Item:\n"
        '    """Pure domain entity with zero outer-layer imports."""\n\n'
        "    id: str\n"
        "    title: str\n"
        "    amount_cents: int\n"
    )

    # Application use case
    app_imports: List[str] = []
    if ("Application", "Domain") in allowed:
        app_imports.append(f"from {imp_prefix}domain.entities import Item")
    if ("Application", "Infrastructure") in allowed and ("Infrastructure", "Application") not in allowed:
        app_imports.append(f"from {imp_prefix}infrastructure.repositories import InMemoryItemRepository")

    app_note = _arcgen_notes(arcgen_graph, "Application")
    files[f"{dir_prefix}application/use_cases.py"] = (
        f'"""Application use cases for {project_name}.\n\n{app_note}"""\n' if app_note else f'"""Application use cases for {project_name}."""\n'
    ) + (
        ("\n".join(app_imports) + "\n\n\n") if app_imports else "\n\n"
    ) + (
        "class CreateItemUseCase:\n"
        '    """Coordinates creation workflows without presentation coupling."""\n\n'
        "    def execute(self, item_id: str, title: str, amount_cents: int):\n"
        + (
            "        return Item(id=item_id, title=title, amount_cents=max(0, amount_cents))\n"
            if ("Application", "Domain") in allowed
            else "        return {'id': item_id, 'title': title, 'amount_cents': max(0, amount_cents)}\n"
        )
    )

    # Infrastructure repository
    infra_imports: List[str] = []
    if ("Infrastructure", "Domain") in allowed:
        infra_imports.append(f"from {imp_prefix}domain.entities import Item")
    elif ("Infrastructure", "Application") in allowed:
        infra_imports.append(f"from {imp_prefix}application.use_cases import CreateItemUseCase")

    infra_note = _arcgen_notes(arcgen_graph, "Infrastructure")
    files[f"{dir_prefix}infrastructure/repositories.py"] = (
        f'"""Infrastructure adapters and persistence repositories for {project_name}.\n\n{infra_note}"""\n' if infra_note else f'"""Infrastructure repositories for {project_name}."""\n'
    ) + (
        ("\n".join(infra_imports) + "\n\n\n") if infra_imports else "\n\n"
    ) + (
        "class InMemoryItemRepository:\n"
        '    """Persistence adapter isolating storage details."""\n\n'
        "    def __init__(self) -> None:\n"
        "        self._records: dict[str, object] = {}\n\n"
        "    def save(self, record: object, key: str = 'default') -> None:\n"
        "        self._records[key] = record\n"
    )

    # Presentation API
    pres_imports: List[str] = []
    if ("Presentation", "Application") in allowed:
        pres_imports.append(f"from {imp_prefix}application.use_cases import CreateItemUseCase")
    elif ("Presentation", "Domain") in allowed:
        pres_imports.append(f"from {imp_prefix}domain.entities import Item")

    pres_note = _arcgen_notes(arcgen_graph, "Presentation")
    files[f"{dir_prefix}presentation/api.py"] = (
        f'"""Presentation API delivery handlers for {project_name}.\n\n{pres_note}"""\n' if pres_note else f'"""Presentation API handlers for {project_name}."""\n'
    ) + (
        ("\n".join(pres_imports) + "\n\n\n") if pres_imports else "\n\n"
    ) + (
        "def handle_create_item(item_id: str, title: str, amount_cents: int):\n"
        '    """Translate external request payload into application execution."""\n'
        + (
            "    return CreateItemUseCase().execute(item_id=item_id, title=title, amount_cents=amount_cents)\n"
            if ("Presentation", "Application") in allowed
            else (
                "    return Item(id=item_id, title=title, amount_cents=amount_cents)\n"
                if ("Presentation", "Domain") in allowed
                else "    return {'id': item_id, 'title': title, 'amount_cents': amount_cents}\n"
            )
        )
    )
    return files


def _ts_clean_files(
    project_name: str,
    prefix: str,
    allowed: Set[Tuple[str, str]],
    arcgen_graph: Optional[Dict[str, Any]],
) -> Dict[str, str]:
    files: Dict[str, str] = {}
    dir_prefix = f"{prefix}/" if prefix else ""

    files[f"{dir_prefix}tsconfig.json"] = json.dumps(
        {
            "compilerOptions": {
                "target": "ES2022",
                "module": "ESNext",
                "moduleResolution": "Bundler",
                "strict": True,
                "jsx": "react-jsx",
                "baseUrl": ".",
                "paths": {"@/*": ["./src/*"]},
            }
        },
        indent=2,
    ) + "\n"
    files[f"{dir_prefix}package.json"] = json.dumps(
        {
            "name": _clean_slug(project_name) + (f"-{prefix}" if prefix else ""),
            "version": "0.1.0",
            "private": True,
        },
        indent=2,
    ) + "\n"

    d_note = _arcgen_notes(arcgen_graph, "Domain").replace("*/", "* /")
    files[f"{dir_prefix}src/domain/entities.ts"] = (
        (f"/**\n * Domain entities for {project_name}\n * {d_note}\n */\n" if d_note else "")
        + "export interface Item {\n  id: string;\n  title: string;\n  amountCents: number;\n}\n\n"
        + "export function createItem(id: string, title: string, amountCents: number): Item {\n"
        + "  return { id, title, amountCents: Math.max(0, amountCents) };\n}\n"
    )

    app_imp = "import { createItem, type Item } from '@/domain/entities';\n\n" if ("Application", "Domain") in allowed else ""
    files[f"{dir_prefix}src/application/useCases.ts"] = (
        app_imp
        + "export function runCreateItem(id: string, title: string, amountCents: number)"
        + (": Item {\n  return createItem(id, title, amountCents);\n}\n" if app_imp else " {\n  return { id, title, amountCents };\n}\n")
    )

    infra_imports: List[str] = []
    if ("Infrastructure", "Domain") in allowed:
        infra_imports.append("import type { Item } from '@/domain/entities';")
    if ("Infrastructure", "Application") in allowed:
        infra_imports.append("import { runCreateItem } from '@/application/useCases';")
    files[f"{dir_prefix}src/infrastructure/repositories.ts"] = (
        ("\n".join(infra_imports) + "\n\n") if infra_imports else ""
    ) + (
        "export class ItemRepository {\n"
        "  private readonly records = new Map<string, "
        + ("Item" if ("Infrastructure", "Domain") in allowed else "Record<string, unknown>")
        + ">();\n\n"
        + "  save(item: "
        + ("Item" if ("Infrastructure", "Domain") in allowed else "Record<string, unknown>")
        + "): void {\n"
        + "    this.records.set(String((item as { id?: string }).id ?? 'default'), item);\n"
        + "  }\n"
        + ("  createAndSave(id: string, title: string) { const item = runCreateItem(id, title, 0); return item; }\n" if ("Infrastructure", "Application") in allowed else "")
        + "}\n"
    )

    pres_imports: List[str] = []
    if ("Presentation", "Application") in allowed:
        pres_imports.append("import { runCreateItem } from '@/application/useCases';")
    elif ("Presentation", "Domain") in allowed:
        pres_imports.append("import { createItem } from '@/domain/entities';")
    files[f"{dir_prefix}src/presentation/AppView.tsx"] = (
        ("\n".join(pres_imports) + "\n\n") if pres_imports else ""
    ) + (
        f"export function AppView() {{\n"
        + (
            "  const item = runCreateItem('1', 'Starter Item', 100);\n"
            if ("Presentation", "Application") in allowed
            else ("  const item = createItem('1', 'Starter Item', 100);\n" if ("Presentation", "Domain") in allowed else "  const item = { title: 'Starter Item' };\n")
        )
        + f"  return <div>{project_name}: {{item.title}}</div>;\n"
        + "}\n"
    )
    return files


def build_starter_files(
    project_name: str,
    blueprint: str = "clean",
    stack: str = "python",
    arcgen_graph: Optional[Dict[str, Any]] = None,
    ruleset: Optional[Dict[str, Any]] = None,
) -> Dict[str, str]:
    """Return a clean, architecture-compliant file map `{rel_path: content}` for the chosen stack & style."""
    clean_stack = (stack or "python").strip().lower()
    if clean_stack == "none":
        return {}

    effective_rs = ruleset or build_project_ruleset(project_name, blueprint=blueprint, stack=clean_stack, arcgen_graph=arcgen_graph)
    style = _infer_style_from_ruleset(blueprint, effective_rs)
    allowed = _allowed_pairs_from_ruleset(effective_rs)
    proj = (project_name or effective_rs.get("project_name") or "Archon App").strip()

    files: Dict[str, str] = {}

    if clean_stack in ("python", "fullstack"):
        px = "backend" if clean_stack == "fullstack" else ""
        imp_px = "backend." if px else ""
        dir_px = "backend/" if px else ""
        if style == "layered":
            for pkg in ("data_access", "business", "presentation"):
                files[f"{dir_px}{pkg}/__init__.py"] = f'"""{pkg} layer for {proj}."""\n'
            files[f"{dir_px}data_access/repositories.py"] = (
                f'"""DataAccess repositories for {proj}."""\n\n\n'
                "class ItemRepository:\n"
                "    def list_items(self) -> list[dict[str, str]]:\n"
                "        return [{'id': '1', 'name': 'starter'}]\n"
            )
            files[f"{dir_px}business/services.py"] = (
                f'"""Business services for {proj}."""\n'
                f"from {imp_px}data_access.repositories import ItemRepository\n\n\n"
                "class ItemService:\n"
                "    def __init__(self) -> None:\n"
                "        self._repo = ItemRepository()\n\n"
                "    def fetch_all(self) -> list[dict[str, str]]:\n"
                "        return self._repo.list_items()\n"
            )
            files[f"{dir_px}presentation/api.py"] = (
                f'"""Presentation layer for {proj}."""\n'
                f"from {imp_px}business.services import ItemService\n\n\n"
                "def get_items() -> list[dict[str, str]]:\n"
                "    return ItemService().fetch_all()\n"
            )
        elif style == "mvc":
            for pkg in ("models", "views", "controllers"):
                files[f"{dir_px}{pkg}/__init__.py"] = f'"""{pkg} layer for {proj}."""\n'
            files[f"{dir_px}models/entities.py"] = (
                f'"""Model entities for {proj}."""\n'
                "from dataclasses import dataclass\n\n\n"
                "@dataclass\n"
                "class ItemModel:\n"
                "    id: str\n"
                "    title: str\n"
            )
            files[f"{dir_px}views/templates.py"] = (
                f'"""View renderers for {proj}."""\n'
                f"from {imp_px}models.entities import ItemModel\n\n\n"
                "def render_item(item: ItemModel) -> dict[str, str]:\n"
                "    return {'id': item.id, 'title': item.title}\n"
            )
            files[f"{dir_px}controllers/routes.py"] = (
                f'"""Controller routes for {proj}."""\n'
                f"from {imp_px}models.entities import ItemModel\n"
                f"from {imp_px}views.templates import render_item\n\n\n"
                "def show_item(item_id: str) -> dict[str, str]:\n"
                "    return render_item(ItemModel(id=item_id, title='Starter'))\n"
            )
        else:
            files.update(_python_clean_files(proj, px, allowed, arcgen_graph))

    if clean_stack in ("ts", "fullstack"):
        tx = "frontend" if clean_stack == "fullstack" else ""
        dir_tx = "frontend/" if tx else ""
        if style == "layered":
            files[f"{dir_tx}tsconfig.json"] = json.dumps(
                {
                    "compilerOptions": {
                        "target": "ES2022",
                        "module": "ESNext",
                        "moduleResolution": "Bundler",
                        "jsx": "react-jsx",
                        "baseUrl": ".",
                        "paths": {"@/*": ["./src/*"]},
                    }
                },
                indent=2,
            ) + "\n"
            files[f"{dir_tx}package.json"] = json.dumps({"name": _clean_slug(proj), "version": "0.1.0", "private": True}, indent=2) + "\n"
            files[f"{dir_tx}src/data_access/repositories.ts"] = (
                "export interface ItemRecord { id: string; title: string; }\n"
                "export function fetchItems(): ItemRecord[] { return [{ id: '1', title: 'Starter' }]; }\n"
            )
            files[f"{dir_tx}src/business/services.ts"] = (
                "import { fetchItems, type ItemRecord } from '@/data_access/repositories';\n\n"
                "export function getCatalog(): ItemRecord[] { return fetchItems(); }\n"
            )
            files[f"{dir_tx}src/presentation/AppView.tsx"] = (
                "import { getCatalog } from '@/business/services';\n\n"
                "export function AppView() {\n"
                "  const items = getCatalog();\n"
                "  return <div>{items.length} item(s)</div>;\n"
                "}\n"
            )
        elif style == "mvc":
            files[f"{dir_tx}tsconfig.json"] = json.dumps(
                {
                    "compilerOptions": {
                        "target": "ES2022",
                        "module": "ESNext",
                        "moduleResolution": "Bundler",
                        "jsx": "react-jsx",
                        "baseUrl": ".",
                        "paths": {"@/*": ["./src/*"]},
                    }
                },
                indent=2,
            ) + "\n"
            files[f"{dir_tx}package.json"] = json.dumps({"name": _clean_slug(proj), "version": "0.1.0", "private": True}, indent=2) + "\n"
            files[f"{dir_tx}src/models/entities.ts"] = (
                "export interface ItemModel { id: string; title: string; }\n"
                "export function makeItem(id: string, title: string): ItemModel { return { id, title }; }\n"
            )
            files[f"{dir_tx}src/views/ItemView.tsx"] = (
                "import type { ItemModel } from '@/models/entities';\n\n"
                "export function renderItemView(item: ItemModel): string { return `${item.id}:${item.title}`; }\n"
            )
            files[f"{dir_tx}src/controllers/itemController.ts"] = (
                "import { makeItem } from '@/models/entities';\n"
                "import { renderItemView } from '@/views/ItemView';\n\n"
                "export function handleShowItem(id: string): string { return renderItemView(makeItem(id, 'Starter')); }\n"
            )
        else:
            files.update(_ts_clean_files(proj, tx, allowed, arcgen_graph))

    return files


def _extract_json_payload(raw_text: str) -> Optional[Dict[str, Any]]:
    """Parse JSON object cleanly even if wrapped inside markdown fences."""
    txt = (raw_text or "").strip()
    if not txt:
        return None
    fence_m = re.search(r"```(?:json)?\s*([\s\S]*?)```", txt, re.IGNORECASE)
    if fence_m:
        txt = fence_m.group(1).strip()
    start = txt.find("{")
    end = txt.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        parsed = json.loads(txt[start:end + 1])
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


async def init_workspace_async(
    target_dir: Path | str,
    project_name: Optional[str] = None,
    blueprint: str = "clean",
    stack: str = "python",
    prompt: Optional[str] = None,
    arcgen_graph: Optional[Dict[str, Any]] = None,
    model_spec: Optional[str] = None,
    overwrite: bool = False,
    step_runner: Optional[Callable[..., Awaitable[Dict[str, Any]]]] = None,
    home: Optional[Path] = None,
) -> ScaffoldResult:
    """Initialize `.archon/ruleset.json` and optionally scaffold an architecture-clean starter codebase."""
    root = Path(target_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)

    clean_stack = (stack or "python").strip().lower()
    if clean_stack not in ("python", "ts", "fullstack", "none"):
        clean_stack = "python"

    resolved_name = (
        (project_name or "").strip()
        or ((arcgen_graph or {}).get("project_name") or "").strip()
        or root.name
    )
    ruleset = build_project_ruleset(
        project_name=resolved_name,
        blueprint=blueprint,
        stack=clean_stack,
        arcgen_graph=arcgen_graph,
    )
    resolved_name = ruleset.get("project_name") or resolved_name

    starter_files: Dict[str, str] = {}
    used_llm = False

    if prompt and prompt.strip() and clean_stack != "none":
        layers_desc = ", ".join(l["name"] for l in ruleset.get("layers", []))
        rules_desc = "; ".join(f"{r['source_layer']} -> {r['target_layer']}" for r in ruleset.get("rules", []))
        sys_msg = (
            "You are Archon Architect. Return ONLY valid JSON with keys "
            '{"project_name": "...", "files": {"relative/path": "file source content"}}.\n'
            f"Stack: {clean_stack}. Architecture layers: {layers_desc}. Allowed edges: {rules_desc}.\n"
            "Every cross-layer import must obey the allowed edges and contain zero cycles."
        )
        caller = step_runner or complete_agent_step
        try:
            resp = await caller(
                messages=[
                    {"role": "system", "content": sys_msg},
                    {"role": "user", "content": prompt.strip()},
                ],
                tools=None,
                model_spec=model_spec,
                role="architect",
                temperature=0.2,
                workspace=root,
                home=home,
            )
            payload = _extract_json_payload(str(resp.get("content") or "")) if not resp.get("error") else None
            raw_files = payload.get("files") if isinstance(payload, dict) else None
            if isinstance(raw_files, dict) and raw_files:
                candidate_files = {
                    str(k).lstrip("/"): str(v)
                    for k, v in raw_files.items()
                    if isinstance(k, str) and isinstance(v, str) and ".." not in Path(k).parts
                }
                if candidate_files:
                    cand_overlay = HarnessOverlay(root)
                    for rel_p, body in candidate_files.items():
                        cand_overlay.stage_write(rel_p, body, summary="Prompt scaffold candidate")
                    check = check_architecture_on_overlay(
                        root,
                        cand_overlay,
                        blueprint="workspace",
                        ruleset_override=ruleset,
                    )
                    if (
                        check.get("score") == 100.0
                        and not check.get("violations")
                        and not check.get("cycles")
                        and int(check.get("checked_edges") or 0) >= 1
                    ):
                        starter_files = candidate_files
                        used_llm = True
                        if isinstance(payload.get("project_name"), str) and payload["project_name"].strip():
                            resolved_name = payload["project_name"].strip()
                            ruleset["project_name"] = resolved_name
        except Exception:
            pass

    if not starter_files:
        starter_files = build_starter_files(
            project_name=resolved_name,
            blueprint=blueprint,
            stack=clean_stack,
            arcgen_graph=arcgen_graph,
            ruleset=ruleset,
        )

    ruleset_path = root / ".archon" / "ruleset.json"
    ruleset_path.parent.mkdir(parents=True, exist_ok=True)
    ruleset_path.write_text(json.dumps(ruleset, indent=2) + "\n", encoding="utf-8")

    gitignore_path = root / ".gitignore"
    if not gitignore_path.exists():
        gitignore_path.write_text(_DEFAULT_GITIGNORE, encoding="utf-8")

    patches: List[FilePatch] = []
    skipped_files: List[str] = []
    for rel_p, body in starter_files.items():
        target_f = (root / rel_p).resolve()
        try:
            target_f.relative_to(root)
        except ValueError:
            skipped_files.append(rel_p)
            continue
        existed = target_f.exists()
        if existed and not overwrite:
            skipped_files.append(rel_p)
            continue
        before = target_f.read_text(encoding="utf-8", errors="replace") if target_f.is_file() else ""
        patches.append(
            FilePatch(
                path=rel_p,
                name=Path(rel_p).name,
                operation="modify" if existed else "create",
                before=before,
                after=body,
                summary=f"Scaffold {resolved_name}",
            )
        )

    undo_id: Optional[str] = None
    created_files: List[str] = []
    if patches:
        cp = apply_patches_with_undo(root, patches, summary=f"Scaffold {resolved_name}")
        undo_id = cp.id if cp else None
        created_files = [p.path for p in patches]

    sess = load_workspace_session(root)
    sess.workspace_path = str(root)
    sess.blueprint = "workspace"
    save_workspace_session(root, sess)

    conformance = check_architecture_on_overlay(root, HarnessOverlay(root), blueprint="workspace", ruleset_override=ruleset)
    return ScaffoldResult(
        workspace_path=str(root),
        project_name=resolved_name,
        blueprint_id="workspace",
        ruleset_path=str(ruleset_path),
        stack=clean_stack,
        created_files=created_files,
        skipped_files=skipped_files,
        undo_id=undo_id,
        used_llm=used_llm,
        conformance=conformance,
    )


def init_workspace(
    target_dir: Path | str,
    project_name: Optional[str] = None,
    blueprint: str = "clean",
    stack: str = "python",
    prompt: Optional[str] = None,
    arcgen_graph: Optional[Dict[str, Any]] = None,
    model_spec: Optional[str] = None,
    overwrite: bool = False,
    step_runner: Optional[Callable[..., Awaitable[Dict[str, Any]]]] = None,
    home: Optional[Path] = None,
) -> ScaffoldResult:
    """Synchronous wrapper for `init_workspace_async`."""
    return asyncio.run(
        init_workspace_async(
            target_dir=target_dir,
            project_name=project_name,
            blueprint=blueprint,
            stack=stack,
            prompt=prompt,
            arcgen_graph=arcgen_graph,
            model_spec=model_spec,
            overwrite=overwrite,
            step_runner=step_runner,
            home=home,
        )
    )
