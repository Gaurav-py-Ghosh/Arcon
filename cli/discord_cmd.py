"""CLI & TUI commands for self-serve Discord bot setup, OAuth2 invite, slash sync, and Gateway bridge."""
from __future__ import annotations

import os
import sys
import time
import webbrowser
from pathlib import Path
from typing import Any, Callable, Optional

import click

from conformance.discord_bridge import (
    build_discord_invite_url,
    extract_app_id_from_bot_token,
    fetch_bot_guilds,
    fetch_bot_identity,
    fetch_guild_channels,
    get_gateway_bridge_status,
    resolve_discord_settings,
    send_discord_test_message,
    start_gateway_bridge,
    stop_gateway_bridge,
    sync_discord_slash_commands,
)
from conformance.platform_config import SecretStore, load_platform_config, save_platform_config

REPO_ROOT = Path(__file__).resolve().parent.parent


def _build_local_handler():
    copilot_dir = str(REPO_ROOT / "copilot_ide")
    if copilot_dir not in sys.path:
        sys.path.insert(0, copilot_dir)
    from services.orchestrator_service.app.routers.cloud_models import make_discord_interaction_handler

    return make_discord_interaction_handler()


@click.group("discord")
def discord_group():
    """Set up a Discord bot, OAuth2 invite URL, slash commands, and local Gateway bridge."""


@discord_group.command("status")
def discord_status_cmd():
    """Show configured Discord bot/webhook credentials, OAuth2 invite URL, and bridge state."""
    ws = Path(os.getcwd()).resolve()
    ds = resolve_discord_settings(workspace=ws)
    bridge = get_gateway_bridge_status()
    click.secho("Discord Integration Status", fg="cyan", bold=True)
    click.echo(f"  Application ID  : {ds['application_id'] or '(not set)'}")
    click.echo(f"  Bot Token       : {ds['bot_token_masked'] or '(not set)'}" + (f" [{ds['bot_source']}]" if ds["bot_configured"] else ""))
    click.echo(f"  Webhook URL     : {ds['webhook_url_masked'] or '(not set)'}" + (f" [{ds['webhook_source']}]" if ds["webhook_configured"] else ""))
    click.echo(f"  Guild / Channel : {ds['guild_id'] or '-'} / {ds['channel_id'] or '-'}")
    click.echo(f"  Invite URL      : {ds['invite_url'] or '(set --bot-token or --app-id first)'}")
    click.echo(f"  Gateway Bridge  : {'enabled' if ds['gateway_bridge_enabled'] else 'disabled'} (running={bridge['running']}, connected={bridge['connected']})")


@discord_group.command("setup")
@click.option("--bot-token", default=None, help="Discord Bot Token (stored securely in keyring/credentials).")
@click.option("--app-id", default=None, help="Discord Application ID (auto-extracted from Bot Token when omitted).")
@click.option("--public-key", default=None, help="Discord Ed25519 Public Key (needed only for HTTP webhooks).")
@click.option("--guild-id", default=None, help="Target Discord Server (Guild) ID for instant slash commands.")
@click.option("--channel-id", default=None, help="Target Discord Channel ID for CI & test cards.")
@click.option("--webhook-url", default=None, help="Quick channel Webhook URL (alternative to full bot).")
@click.option("--approver-ids", default=None, help="Comma-separated Discord user IDs allowed to run commands/approvals.")
@click.option("--bridge/--no-bridge", default=None, help="Auto-start outbound Gateway WebSocket bridge with `archon ui`.")
def discord_setup_cmd(
    bot_token: Optional[str],
    app_id: Optional[str],
    public_key: Optional[str],
    guild_id: Optional[str],
    channel_id: Optional[str],
    webhook_url: Optional[str],
    approver_ids: Optional[str],
    bridge: Optional[bool],
):
    """Save Discord bot or channel webhook credentials into unified Archon config."""
    cfg = load_platform_config()
    sec = SecretStore()

    if bot_token is not None and bot_token.strip():
        sec.set_key("discord_bot_token", bot_token.strip())
    if webhook_url is not None and webhook_url.strip():
        sec.set_key("discord_webhook_url", webhook_url.strip())

    if app_id is not None:
        cfg.discord.application_id = app_id.strip()
    if public_key is not None:
        cfg.discord.public_key = public_key.strip()
    if guild_id is not None:
        cfg.discord.guild_id = guild_id.strip()
    if channel_id is not None:
        cfg.discord.channel_id = channel_id.strip()
    if approver_ids is not None:
        cfg.discord.approver_ids = approver_ids.strip()
    if bridge is not None:
        cfg.discord.gateway_bridge_enabled = bool(bridge)

    stored_tok, _ = sec.get_key("discord_bot_token")
    if not cfg.discord.application_id and stored_tok.strip():
        inferred = extract_app_id_from_bot_token(stored_tok)
        if inferred:
            cfg.discord.application_id = inferred

    save_platform_config(cfg)
    ds = resolve_discord_settings()
    click.secho("Saved Discord configuration.", fg="green", bold=True)
    if ds["invite_url"]:
        click.echo(f"  Invite Bot URL : {ds['invite_url']}")
    if ds["webhook_configured"]:
        click.echo(f"  Webhook        : {ds['webhook_url_masked']}")


@discord_group.command("invite")
@click.option("--app-id", default=None, help="Application ID override.")
@click.option("--guild-id", default=None, help="Optional pre-selected Guild ID.")
@click.option("--open", "open_browser", is_flag=True, help="Open the OAuth2 invite URL in your browser.")
def discord_invite_cmd(app_id: Optional[str], guild_id: Optional[str], open_browser: bool):
    """Print (or open) the OAuth2 URL to invite your Archon Discord bot to a server."""
    ds = resolve_discord_settings()
    aid = (app_id or ds["application_id"]).strip()
    if not aid:
        raise click.ClickException("No Discord Application ID found. Run `archon discord setup --bot-token <TOKEN>` or pass --app-id.")
    url = build_discord_invite_url(aid, guild_id=(guild_id or ds["guild_id"]))
    click.echo(url)
    if open_browser:
        webbrowser.open(url)


@discord_group.command("sync-commands")
@click.option("--guild-id", default=None, help="Target Guild ID for instant registration (else global).")
def discord_sync_cmd(guild_id: Optional[str]):
    """Register `/ask`, `/audit`, and `/change` slash commands in Discord."""
    ds = resolve_discord_settings()
    if not ds["bot_token"]:
        raise click.ClickException("No Discord Bot Token saved. Run `archon discord setup --bot-token ...` first.")
    res = sync_discord_slash_commands(
        application_id=ds["application_id"],
        bot_token=ds["bot_token"],
        guild_id=(guild_id if guild_id is not None else ds["guild_id"]),
    )
    if not res["ok"]:
        raise click.ClickException(res.get("error") or "Slash command registration failed.")
    click.secho(f"Synced {res['count']} slash command(s) ({res['scope']}).", fg="green")


@discord_group.command("test")
def discord_test_cmd():
    """Send a test verification card to the configured Discord channel or webhook."""
    ws = Path(os.getcwd()).resolve()
    ds = resolve_discord_settings(workspace=ws)
    res = send_discord_test_message(
        bot_token=ds["bot_token"],
        channel_id=ds["channel_id"],
        webhook_url=ds["webhook_url"],
        workspace_name=ws.name,
    )
    if not res["ok"]:
        raise click.ClickException(res.get("message") or "Discord test failed.")
    click.secho(f"OK ({res['mode']}): {res['message']}", fg="green")


@discord_group.command("bridge")
@click.argument("target", required=False, default=".")
def discord_bridge_cmd(target: str):
    """Run the outbound Discord Gateway WebSocket bridge locally (zero public URL required)."""
    ws = Path(target).expanduser().resolve()
    os.environ["WORKSPACE_ROOT"] = str(ws)
    ds = resolve_discord_settings(workspace=ws)
    if not ds["bot_token"]:
        raise click.ClickException("No Discord Bot Token saved. Run `archon discord setup --bot-token ...` first.")

    click.secho(f"Starting Discord Gateway bridge for workspace: {ws}", fg="cyan", bold=True)
    if ds["invite_url"]:
        click.echo(f"Invite URL: {ds['invite_url']}")
    start_gateway_bridge(ds["bot_token"], _build_local_handler())
    click.echo("Listening for /ask, /audit, /change & approval buttons. Press Ctrl+C to stop.")
    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        stop_gateway_bridge()
        click.echo("\nDiscord Gateway bridge stopped.")


def interactive_discord_menu(session: Any, console: Any, select_fn: Callable[..., Any], item_cls: Any) -> None:
    """Interactive TUI workflow for inviting/connecting a Discord bot or channel webhook."""
    ws = Path(session.target_path).resolve()
    while True:
        ds = resolve_discord_settings(workspace=ws)
        bridge = get_gateway_bridge_status()
        subtitle = (
            f"App ID: {ds['application_id'] or 'unset'} · "
            f"Bot: {'set' if ds['bot_configured'] else 'unset'} · "
            f"Webhook: {'set' if ds['webhook_configured'] else 'unset'} · "
            f"Bridge: {'ON' if bridge['running'] else 'OFF'}"
        )
        choice = select_fn(
            "Discord Bot & Channel Setup",
            [
                item_cls("token", "Configure Bot Token & App ID", "Paste Bot Token from Discord Developer Portal"),
                item_cls("invite", "Show / Copy OAuth2 Bot Invite URL", ds["invite_url"] or "Configure Bot Token / App ID first"),
                item_cls("pick", "Pick Server & Channel", f"Current guild={ds['guild_id'] or '-'} channel={ds['channel_id'] or '-'}"),
                item_cls("sync", "Sync Slash Commands (/ask /audit /change)", "Register commands cleanly to your server"),
                item_cls("bridge", "Toggle Local Gateway Bridge", "Run outbound WebSocket bridge on localhost (no tunnel needed)"),
                item_cls("webhook", "Configure Quick Channel Webhook", "30-second webhook notifications without a bot"),
                item_cls("test", "Send Test Card to Channel", "Verify Archon can post embeds to your channel"),
                item_cls("back", "Return to Prompt", ""),
            ],
            subtitle=subtitle,
            console=console,
        )
        if not choice or choice == "back":
            return

        cfg = load_platform_config()
        sec = SecretStore()
        if choice == "token":
            tok = input("Enter Discord Bot Token (leave blank to keep current): ").strip()
            aid = input(f"Enter Application ID [{ds['application_id'] or 'auto from token'}]: ").strip()
            if tok:
                sec.set_key("discord_bot_token", tok)
                ident = fetch_bot_identity(tok)
                if ident.get("ok") and not aid:
                    aid = ident["id"]
            if aid:
                cfg.discord.application_id = aid
            elif tok:
                cfg.discord.application_id = extract_app_id_from_bot_token(tok)
            save_platform_config(cfg)
            updated = resolve_discord_settings(workspace=ws)
            console.print(f"[green]Saved Bot settings.[/green] Invite URL: {updated['invite_url'] or '(add App ID)'}")
        elif choice == "invite":
            if not ds["invite_url"]:
                console.print("[yellow]Set a Bot Token or Application ID first.[/yellow]")
            else:
                console.print(f"[cyan]Bot Invite URL:[/cyan] {ds['invite_url']}")
        elif choice == "pick":
            if not ds["bot_token"]:
                console.print("[yellow]Save a Bot Token first.[/yellow]")
                continue
            g_res = fetch_bot_guilds(ds["bot_token"])
            if not g_res["ok"] or not g_res["guilds"]:
                console.print(f"[yellow]No servers returned ({g_res.get('error') or 'invite bot first'}).[/yellow]")
                continue
            gid = select_fn(
                "Select Discord Server",
                [item_cls(g["id"], g["name"], g["id"]) for g in g_res["guilds"]],
                console=console,
            )
            if not gid:
                continue
            cfg.discord.guild_id = gid
            c_res = fetch_guild_channels(ds["bot_token"], gid)
            if c_res["ok"] and c_res["channels"]:
                cid = select_fn(
                    "Select Channel",
                    [item_cls(c["id"], f"#{c['name']}", c["id"]) for c in c_res["channels"]],
                    console=console,
                )
                if cid:
                    cfg.discord.channel_id = cid
            save_platform_config(cfg)
            console.print(f"[green]Selected guild={cfg.discord.guild_id} channel={cfg.discord.channel_id}[/green]")
        elif choice == "sync":
            if not ds["bot_token"]:
                console.print("[yellow]Save a Bot Token first.[/yellow]")
                continue
            res = sync_discord_slash_commands(ds["application_id"], ds["bot_token"], guild_id=ds["guild_id"])
            console.print(f"[green]Synced {res['count']} commands ({res['scope']})[/green]" if res["ok"] else f"[red]{res['error']}[/red]")
        elif choice == "bridge":
            if bridge["running"]:
                cfg.discord.gateway_bridge_enabled = False
                save_platform_config(cfg)
                stop_gateway_bridge()
                console.print("[yellow]Stopped Discord Gateway bridge.[/yellow]")
            elif ds["bot_token"]:
                cfg.discord.gateway_bridge_enabled = True
                save_platform_config(cfg)
                os.environ["WORKSPACE_ROOT"] = str(ws)
                start_gateway_bridge(ds["bot_token"], _build_local_handler())
                console.print("[green]Started Discord Gateway bridge in background.[/green]")
            else:
                console.print("[yellow]Save a Bot Token first.[/yellow]")
        elif choice == "webhook":
            hook = input("Enter Discord Channel Webhook URL: ").strip()
            if hook:
                sec.set_key("discord_webhook_url", hook)
                console.print("[green]Saved Discord Webhook URL.[/green]")
        elif choice == "test":
            res = send_discord_test_message(ds["bot_token"], ds["channel_id"], ds["webhook_url"], workspace_name=ws.name)
            console.print(f"[green]{res['message']}[/green]" if res["ok"] else f"[red]{res['message']}[/red]")
