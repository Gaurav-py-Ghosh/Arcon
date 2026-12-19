"""MCP Tool Definitions for Archon Agent.

Converts Archon's HARNESS_TOOLS to MCP-compatible tool definitions.
"""

from typing import Any, Dict, List

from conformance.agent_harness import HARNESS_TOOLS


def convert_to_mcp_tools() -> List[Dict[str, Any]]:
    """Convert Archon's OpenAI-format tools to MCP format."""
    mcp_tools = []
    
    for tool in HARNESS_TOOLS:
        if tool.get("type") != "function":
            continue
        fn = tool["function"]
        mcp_tools.append({
            "name": fn["name"],
            "description": fn["description"],
            "inputSchema": fn["parameters"],
        })
    
    return mcp_tools


# MCP Tool definitions (explicit for clarity and customization)
MCP_TOOLS: List[Dict[str, Any]] = [
    {
        "name": "list_files",
        "description": "List files inside the workspace or a subdirectory.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Optional relative subdirectory"},
                "max_files": {"type": "integer", "description": "Maximum paths to return (default 80)"},
            },
        },
    },
    {
        "name": "read_file",
        "description": "Read a workspace file (line-numbered slice).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Relative path to file"},
                "start_line": {"type": "integer", "description": "1-based start line (default 1)"},
                "end_line": {"type": "integer", "description": "1-based end line (default 200)"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "write_file",
        "description": "Create or overwrite a workspace file with complete content.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Relative target file path"},
                "content": {"type": "string", "description": "Full file contents"},
                "summary": {"type": "string", "description": "Short summary of change"},
            },
            "required": ["path", "content"],
        },
    },
    {
        "name": "edit_file",
        "description": "Edit an existing workspace file using <<<<<<< SEARCH / ======= / >>>>>>> REPLACE blocks or replacement content.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Relative file path"},
                "diff_or_content": {"type": "string", "description": "SEARCH/REPLACE blocks or updated file contents"},
                "summary": {"type": "string", "description": "Short summary of edit"},
            },
            "required": ["path", "diff_or_content"],
        },
    },
    {
        "name": "search_symbols",
        "description": "Search workspace files and Python AST classes/functions by keywords.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Symbol, module, or keyword query"},
                "max_hits": {"type": "integer", "description": "Max hits (default 10)"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "run_command",
        "description": "Run a shell command inside the workspace root (gated by permission mode).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "Shell command to execute"},
                "reason": {"type": "string", "description": "Why this command is needed"},
            },
            "required": ["command"],
        },
    },
    {
        "name": "check_architecture",
        "description": "Run Archon AST architectural conformance and cycle detection on current workspace + staged edits.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "blueprint": {"type": "string", "description": "Blueprint name (clean, archon, mvc, layered)"},
            },
        },
    },
    {
        "name": "apply_changes",
        "description": "Flush staged overlay edits to disk with an AST conformance gate and undo checkpoint.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "blueprint": {"type": "string", "description": "Blueprint name for conformance gating (default: clean)"},
                "force": {"type": "boolean", "description": "Apply even if new violations or cycles are detected"},
                "summary": {"type": "string", "description": "Short summary for the undo checkpoint"},
            },
        },
    },
]


def get_mcp_tools() -> List[Dict[str, Any]]:
    """Get the list of MCP tool definitions."""
    return MCP_TOOLS