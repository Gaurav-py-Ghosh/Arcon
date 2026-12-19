"""MCP (Model Context Protocol) Server for Archon.

Exposes Archon's agent tools via MCP for integration with Claude Code, Cursor, etc.
Supports both SSE (HTTP) and stdio transports, plus MCP v1 and v2 SDKs.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from mcp.server import Server
from mcp.server.sse import SseServerTransport
from mcp.types import (
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    TextContent,
    Tool,
)
try:
    from mcp.types import PaginatedRequestParams
except ImportError:  # MCP v1 fallback
    PaginatedRequestParams = Any  # type: ignore[misc,assignment]
from starlette.applications import Starlette
from starlette.routing import Mount, Route

# Ensure Archon root is in sys.path
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from conformance.agent_harness import (
    HarnessOverlay,
    apply_patches_with_undo,
    check_architecture_on_overlay,
    list_workspace_files,
    search_symbols_in_workspace,
)
from conformance.guardrails import check_shell_command
from conformance.mcp_tools import get_mcp_tools
from conformance.observability import trace_tool_call

# Global workspace state (in production, use session management)
_workspace_root: Optional[Path] = None
_overlay: Optional[HarnessOverlay] = None


def set_workspace(workspace: Path) -> None:
    """Set the workspace root for MCP operations."""
    global _workspace_root, _overlay
    _workspace_root = Path(workspace).resolve()
    _overlay = HarnessOverlay(_workspace_root)


def get_workspace() -> Path:
    """Get the current workspace root."""
    if _workspace_root is None:
        raise RuntimeError("Workspace not set. Call set_workspace() first.")
    return _workspace_root


def get_overlay() -> HarnessOverlay:
    """Get the current harness overlay."""
    if _overlay is None:
        raise RuntimeError("Workspace not set. Call set_workspace() first.")
    return _overlay


# Create MCP server
server = Server("archon")


async def handle_list_tools(ctx: Any = None, params: Any = None) -> ListToolsResult:
    """List available MCP tools (compatible with MCP v2 `(ctx, params)` and direct calls)."""
    tools = [
        Tool(
            name=tool_def["name"],
            description=tool_def["description"],
            inputSchema=tool_def["inputSchema"],
        )
        for tool_def in get_mcp_tools()
    ]
    return ListToolsResult(tools=tools)


async def handle_call_tool(ctx: Any, params: Any = None) -> CallToolResult:
    """Execute an MCP tool call (compatible with MCP v2 `(ctx, params)` and direct 1-arg calls)."""
    request = params if params is not None else ctx
    name = request.name
    arguments = request.arguments or {}

    with trace_tool_call(f"mcp.{name}", str(arguments)[:200]):
        try:
            if name == "list_files":
                return await _mcp_list_files(arguments)
            if name == "read_file":
                return await _mcp_read_file(arguments)
            if name == "write_file":
                return await _mcp_write_file(arguments)
            if name == "edit_file":
                return await _mcp_edit_file(arguments)
            if name == "search_symbols":
                return await _mcp_search_symbols(arguments)
            if name == "run_command":
                return await _mcp_run_command(arguments)
            if name == "check_architecture":
                return await _mcp_check_architecture(arguments)
            if name == "apply_changes":
                return await _mcp_apply_changes(arguments)
            return CallToolResult(
                content=[TextContent(type="text", text=f"Unknown tool: {name}")],
                isError=True,
            )
        except Exception as e:
            return CallToolResult(
                content=[TextContent(type="text", text=f"Tool error: {str(e)}")],
                isError=True,
            )


# Register handlers for MCP v2 (`add_request_handler`) with MCP v1 decorator fallback.
if hasattr(server, "add_request_handler"):
    server.add_request_handler("tools/list", PaginatedRequestParams, handle_list_tools)
    server.add_request_handler("tools/call", CallToolRequestParams, handle_call_tool)
else:
    @server.list_tools()  # type: ignore[attr-defined]
    async def _v1_list_tools():
        return (await handle_list_tools()).tools

    @server.call_tool()  # type: ignore[attr-defined]
    async def _v1_call_tool(name: str, arguments: Optional[Dict[str, Any]] = None):
        res = await handle_call_tool(CallToolRequestParams(name=name, arguments=arguments or {}))
        return res.content


async def _mcp_list_files(args: Dict[str, Any]) -> CallToolResult:
    """MCP handler for list_files."""
    workspace = get_workspace()
    subdir = str(args.get("path") or "")
    max_files = int(args.get("max_files") or 80)

    files = list_workspace_files(workspace, subdir=subdir, max_files=max_files)
    return CallToolResult(
        content=[TextContent(type="text", text="\n".join(files) if files else "(no files found)")],
    )


async def _mcp_read_file(args: Dict[str, Any]) -> CallToolResult:
    """MCP handler for read_file."""
    overlay = get_overlay()

    raw_path = str(args["path"])
    start_line = int(args.get("start_line") or 1)
    end_line = int(args.get("end_line") or 200)

    _rel, text, exists = overlay.read_text(raw_path)
    if not exists:
        return CallToolResult(
            content=[TextContent(type="text", text=f"File not found: {raw_path}")],
            isError=True,
        )

    lines = text.splitlines()
    s_ln = max(1, start_line)
    e_ln = min(len(lines), end_line)
    numbered = "\n".join(f"{idx}: {lines[idx - 1]}" for idx in range(s_ln, e_ln + 1))

    return CallToolResult(
        content=[TextContent(type="text", text=numbered or "(empty file)")],
    )


async def _mcp_write_file(args: Dict[str, Any]) -> CallToolResult:
    """MCP handler for write_file (stages into copy-on-write overlay until apply_changes)."""
    overlay = get_overlay()

    raw_path = str(args["path"])
    content = str(args["content"])
    summary = str(args.get("summary") or "Created file")

    rel = overlay.stage_write(raw_path, content, summary)
    return CallToolResult(
        content=[TextContent(type="text", text=f"Staged write to {rel} ({len(content)} chars).")],
    )


async def _mcp_edit_file(args: Dict[str, Any]) -> CallToolResult:
    """MCP handler for edit_file (stages into copy-on-write overlay until apply_changes)."""
    overlay = get_overlay()

    raw_path = str(args["path"])
    diff_body = str(args["diff_or_content"])
    summary = str(args.get("summary") or "Edited file")

    _rel, ok, msg = overlay.stage_edit(raw_path, diff_body, summary)
    if not ok:
        return CallToolResult(
            content=[TextContent(type="text", text=msg)],
            isError=True,
        )

    return CallToolResult(
        content=[TextContent(type="text", text=msg)],
    )


async def _mcp_search_symbols(args: Dict[str, Any]) -> CallToolResult:
    """MCP handler for search_symbols."""
    workspace = get_workspace()
    overlay = get_overlay()

    query = str(args["query"])
    max_hits = int(args.get("max_hits") or 10)

    hits = search_symbols_in_workspace(workspace, overlay, query, max_hits=max_hits)
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(hits, indent=2))],
    )


async def _mcp_run_command(args: Dict[str, Any]) -> CallToolResult:
    """MCP handler for run_command with deterministic shell safety guardrail."""
    workspace = get_workspace()
    cmd = str(args.get("command") or "").strip()

    allowed, reason = check_shell_command(cmd)
    if not allowed:
        return CallToolResult(
            content=[TextContent(type="text", text=f"Guardrail blocked command: {reason}")],
            isError=True,
        )

    proc = subprocess.run(
        cmd,
        shell=True,
        cwd=str(workspace),
        capture_output=True,
        text=True,
        timeout=30,
    )

    out_text = f"exit_code={proc.returncode}\nSTDOUT:\n{proc.stdout[:3000]}\nSTDERR:\n{proc.stderr[:1500]}"
    return CallToolResult(
        content=[TextContent(type="text", text=out_text)],
        isError=proc.returncode != 0,
    )


async def _mcp_check_architecture(args: Dict[str, Any]) -> CallToolResult:
    """MCP handler for check_architecture."""
    workspace = get_workspace()
    overlay = get_overlay()
    blueprint = str(args.get("blueprint") or "clean")

    result = check_architecture_on_overlay(workspace, overlay, blueprint=blueprint)
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(result, indent=2))],
    )


async def _mcp_apply_changes(args: Dict[str, Any]) -> CallToolResult:
    """Flush staged overlay changes to disk with AST conformance gating and undo checkpointing."""
    global _overlay
    workspace = get_workspace()
    overlay = get_overlay()
    blueprint = str(args.get("blueprint") or "clean")
    force = bool(args.get("force", False))
    summary = str(args.get("summary") or "Applied staged MCP edits")

    patches = overlay.build_patches()
    if not patches:
        return CallToolResult(
            content=[TextContent(type="text", text="No staged changes to apply.")],
        )

    baseline = check_architecture_on_overlay(workspace, HarnessOverlay(workspace), blueprint=blueprint)
    staged_report = check_architecture_on_overlay(workspace, overlay, blueprint=blueprint)
    base_edges = {
        (str(v.get("source_module") or ""), str(v.get("target_module") or ""))
        for v in baseline.get("violations") or []
    }
    new_violations = [
        v
        for v in staged_report.get("violations") or []
        if (str(v.get("source_module") or ""), str(v.get("target_module") or "")) not in base_edges
    ]
    new_cycles = max(0, len(staged_report.get("cycles") or []) - len(baseline.get("cycles") or []))

    if (new_violations or new_cycles > 0) and not force:
        details = [
            f"{v.get('source_module')} ({v.get('source_layer')}) -> {v.get('target_module')} ({v.get('target_layer')})"
            for v in new_violations[:6]
        ]
        msg = json.dumps(
            {
                "applied": False,
                "reason": "Conformance gate blocked apply due to new architectural violations or cycles.",
                "score": staged_report.get("score"),
                "new_violations": details,
                "new_cycles": new_cycles,
                "hint": "Fix the staged edits or pass force=true to override.",
            },
            indent=2,
        )
        return CallToolResult(content=[TextContent(type="text", text=msg)], isError=True)

    checkpoint = apply_patches_with_undo(workspace, patches, summary=summary)
    _overlay = HarnessOverlay(workspace)

    payload = {
        "applied": True,
        "applied_files": [p.path for p in patches],
        "undo_id": checkpoint.id if checkpoint else None,
        "score": staged_report.get("score"),
        "violations": len(staged_report.get("violations") or []),
        "cycles": len(staged_report.get("cycles") or []),
    }
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(payload, indent=2))],
    )


def create_sse_app(port: int = 8421) -> Starlette:
    """Create a Starlette app with SSE transport for MCP."""
    sse = SseServerTransport("/mcp/messages")

    async def handle_sse(request):
        async with sse.connect_sse(
            request.scope, request.receive, request._send
        ) as (read_stream, write_stream):
            await server.run(read_stream, write_stream, server.create_initialization_options())

    routes = [
        Route("/mcp/sse", handle_sse),
        Mount("/mcp/messages", app=sse.handle_post_message),
    ]

    return Starlette(routes=routes)


async def run_sse_server(port: int = 8421, host: str = "127.0.0.1") -> None:
    """Run the MCP server with SSE transport."""
    import uvicorn

    app = create_sse_app(port)
    config = uvicorn.Config(app, host=host, port=port, log_level="info")
    server_instance = uvicorn.Server(config)
    await server_instance.serve()


async def run_stdio_server() -> None:
    """Run the MCP server with stdio transport."""
    from mcp.server.stdio import stdio_server

    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def main():
    """Main entry point for MCP server."""
    import argparse

    parser = argparse.ArgumentParser(description="Archon MCP Server")
    parser.add_argument("--transport", choices=["sse", "stdio"], default="sse", help="Transport type")
    parser.add_argument("--port", type=int, default=8421, help="Port for SSE transport")
    parser.add_argument("--host", default="127.0.0.1", help="Host for SSE transport")
    parser.add_argument("--workspace", default=".", help="Workspace root directory")

    args = parser.parse_args()

    set_workspace(Path(args.workspace).resolve())
    print(f"MCP Server workspace: {get_workspace()}", file=sys.stderr)

    if args.transport == "sse":
        print(f"Starting SSE server on http://{args.host}:{args.port}/mcp/sse", file=sys.stderr)
        asyncio.run(run_sse_server(args.port, args.host))
    else:
        print("Starting stdio server", file=sys.stderr)
        asyncio.run(run_stdio_server())


if __name__ == "__main__":
    main()
