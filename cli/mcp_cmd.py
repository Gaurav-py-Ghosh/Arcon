"""MCP Server CLI command for Archon."""

import click


@click.group("mcp")
def mcp_group():
    """Model Context Protocol (MCP) server commands."""
    pass


@mcp_group.command("serve")
@click.option("--transport", type=click.Choice(["sse", "stdio"]), default="sse", show_default=True, help="Transport type.")
@click.option("--port", "-p", type=int, default=8421, show_default=True, help="Port for SSE transport.")
@click.option("--host", default="127.0.0.1", show_default=True, help="Host for SSE transport.")
@click.option("--workspace", "-w", default=".", show_default=True, help="Workspace root directory.")
def mcp_serve(transport: str, port: int, host: str, workspace: str):
    """Start the Archon MCP server to expose agent tools to Claude Code, Cursor, etc."""
    import asyncio
    from conformance.mcp_server import set_workspace, run_sse_server, run_stdio_server
    from pathlib import Path
    
    ws = Path(workspace).expanduser().resolve()
    if not ws.is_dir():
        raise click.ClickException(f"Workspace directory does not exist: {ws}")
    
    set_workspace(ws)
    is_stdio = transport == "stdio"
    click.secho(f"🔌 Archon MCP Server", fg="cyan", bold=True, err=is_stdio)
    click.echo(f"   Workspace: {ws}", err=is_stdio)
    click.echo(f"   Transport: {transport}", err=is_stdio)

    if transport == "sse":
        click.echo(f"   Endpoint:  http://{host}:{port}/mcp/sse")
        click.echo(f"   Messages:  http://{host}:{port}/mcp/messages")
        click.echo()
        click.echo("Connect from Claude Code:")
        click.echo(f'  claude mcp add archon http://{host}:{port}/mcp/sse')
        click.echo()
        click.echo("Press Ctrl+C to stop.")
        try:
            asyncio.run(run_sse_server(port, host))
        except KeyboardInterrupt:
            click.secho("\n👋 MCP server stopped.", fg="yellow")
    else:
        click.echo("   Mode: stdio (for direct Claude Code integration)", err=True)
        click.echo(err=True)
        click.echo("Add to your Claude Code config:", err=True)
        click.echo('  "mcpServers": {', err=True)
        click.echo('    "archon": {', err=True)
        click.echo('      "command": "archon",', err=True)
        click.echo('      "args": ["mcp", "serve", "--transport", "stdio", "--workspace", "<path>"]', err=True)
        click.echo('    }', err=True)
        click.echo('  }', err=True)
        click.echo(err=True)
        try:
            asyncio.run(run_stdio_server())
        except KeyboardInterrupt:
            click.secho("\n👋 MCP server stopped.", fg="yellow", err=True)


@mcp_group.command("tools")
def mcp_tools():
    """List available MCP tools."""
    from conformance.mcp_tools import get_mcp_tools
    
    tools = get_mcp_tools()
    click.secho("🔧 Archon MCP Tools", fg="cyan", bold=True)
    click.echo()
    for tool in tools:
        click.secho(f"  {tool['name']}", fg="green", bold=True)
        click.echo(f"    {tool['description']}")
        props = tool['inputSchema'].get('properties', {})
        if props:
            click.echo("    Parameters:")
            for name, spec in props.items():
                req = name in tool['inputSchema'].get('required', [])
                req_str = " (required)" if req else " (optional)"
                click.echo(f"      {name}{req_str}: {spec.get('description', '')} [{spec.get('type', 'any')}]")
        click.echo()


def register(cli):
    """Register MCP commands with the main CLI."""
    cli.add_command(mcp_group)