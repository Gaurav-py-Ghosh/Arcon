"""Unified model management CLI commands (`archon models ...`) and TUI picker."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Optional

import click

from conformance.llm_gateway import discover_models, probe_local_endpoint
from conformance.platform_config import (
    ALL_CLOUD_PROVIDERS,
    LocalEndpointConfig,
    SecretStore,
    load_platform_config,
    load_workspace_session,
    normalize_runtime_url,
    save_platform_config,
    save_workspace_session,
)


def _cwd_workspace() -> Path:
    return Path(os.getcwd()).resolve()


@click.group("models", invoke_without_command=True)
@click.option("--probe/--no-probe", default=True, help="Probe local model servers (Ollama, LM Studio, custom endpoints).")
@click.pass_context
def models_group(ctx: click.Context, probe: bool) -> None:
    """Inspect and configure cloud API keys, local servers, active model, and role overrides."""
    if ctx.invoked_subcommand is None:
        list_models_command.callback(probe=probe)  # type: ignore[misc]


@models_group.command("list")
@click.option("--probe/--no-probe", default=True, help="Probe local model servers (Ollama, LM Studio, custom endpoints).")
def list_models_command(probe: bool) -> None:
    """List active model, roles, configured cloud keys, and local endpoints."""
    ws = _cwd_workspace()
    snap = discover_models(workspace=ws, probe_live=probe, timeout=1.5)

    click.secho("\nArchon Model Configuration", fg="cyan", bold=True)
    click.echo(f"  Active default : {snap['active_model']}")
    roles = snap.get("roles") or {}
    click.echo(
        "  Role overrides : "
        f"coder={roles.get('coder') or '(default)'}  "
        f"architect={roles.get('architect') or '(default)'}  "
        f"classifier={roles.get('classifier') or '(default)'}"
    )

    click.secho("\nLocal Endpoints (no API key required):", fg="white", bold=True)
    for name, ep in (snap.get("local_endpoints") or {}).items():
        status = "ONLINE" if ep.get("reachable") else ("disabled" if not ep.get("enabled") else "offline")
        color = "green" if ep.get("reachable") else "yellow"
        found = ", ".join(ep.get("models") or []) or "(none discovered)"
        click.echo(
            f"  - {name:<12} [{ep.get('kind')}] {ep.get('base_url')}  "
            + click.style(status, fg=color)
            + f"  models: {found}"
        )

    click.secho("\nCloud Providers:", fg="white", bold=True)
    for prov, st in (snap.get("cloud_providers") or {}).items():
        if st.get("configured"):
            badge = click.style(f"configured ({st.get('masked_key')}, via {st.get('source')})", fg="green")
        else:
            badge = click.style("not set", fg="bright_black")
        click.echo(f"  - {prov:<12} {badge}")
    click.echo("")


@models_group.command("use")
@click.argument("model_spec")
@click.option("--role", type=click.Choice(["coder", "architect", "classifier"], case_sensitive=False), default=None, help="Set only a specific role instead of global default.")
@click.option("--project", is_flag=True, help="Save inside <cwd>/.archon/config.toml instead of global ~/.archon/config.toml.")
def use_model_command(model_spec: str, role: Optional[str], project: bool) -> None:
    """Set the active default model (or per-role override)."""
    ws = _cwd_workspace()
    clean = model_spec.strip()
    cfg = load_platform_config(workspace=ws if project else None)
    if role:
        cfg.roles[role.lower()] = clean
    else:
        cfg.active_model = clean
    saved = save_platform_config(cfg, project_workspace=ws if project else None)

    if not role:
        sess = load_workspace_session(ws)
        sess.active_model = clean
        save_workspace_session(ws, sess)

    scope = f"role '{role.lower()}'" if role else "default active_model"
    click.secho(f"Set {scope} -> {clean} ({saved})", fg="green")


@models_group.command("set-key")
@click.argument("provider", type=click.Choice(list(ALL_CLOUD_PROVIDERS), case_sensitive=False))
@click.argument("api_key", required=False, default=None)
def set_key_command(provider: str, api_key: Optional[str]) -> None:
    """Save an API key in OS keychain (or ~/.archon/credentials.json)."""
    prov = provider.lower().strip()
    key_val = (api_key or "").strip() or click.prompt(f"Enter API key for {prov}", hide_input=True).strip()
    if not key_val:
        raise click.ClickException("API key cannot be empty.")
    sec = SecretStore()
    sec.set_key(prov, key_val)
    click.secho(f"Saved {prov} API key in {sec.backend}.", fg="green")


@models_group.command("clear-key")
@click.argument("provider", type=click.Choice(list(ALL_CLOUD_PROVIDERS), case_sensitive=False))
def clear_key_command(provider: str) -> None:
    """Remove a stored API key for a cloud provider."""
    prov = provider.lower().strip()
    SecretStore().clear_key(prov)
    click.secho(f"Cleared stored API key for {prov}.", fg="yellow")


@models_group.command("add-local")
@click.argument("name")
@click.argument("base_url")
@click.option("--kind", type=click.Choice(["openai_compat", "ollama"], case_sensitive=False), default="openai_compat", show_default=True)
@click.option("--model", "default_model", default="", help="Default model name/id if server /models is empty.")
@click.option("--api-key", default="", help="Optional bearer key (not required for local servers).")
@click.option("--use", "activate", is_flag=True, help="Immediately set this endpoint/model as active default.")
@click.option("--project", is_flag=True, help="Save inside <cwd>/.archon/config.toml instead of global config.")
def add_local_command(
    name: str,
    base_url: str,
    kind: str,
    default_model: str,
    api_key: str,
    activate: bool,
    project: bool,
) -> None:
    """Register Ollama, LM Studio, vLLM, llama.cpp, or any local OpenAI-compatible server."""
    ws = _cwd_workspace()
    clean_name = name.strip().lower().replace(" ", "-")
    norm_kind = "ollama" if kind.lower() == "ollama" else "openai_compat"
    norm_url = normalize_runtime_url(base_url, "" if norm_kind == "ollama" else "/v1")
    ep = LocalEndpointConfig(
        name=clean_name,
        kind=norm_kind,
        base_url=norm_url,
        default_model=default_model.strip(),
        enabled=True,
    )
    cfg = load_platform_config(workspace=ws if project else None)
    cfg.local_endpoints[clean_name] = ep

    sec = SecretStore()
    if api_key.strip():
        sec.set_key(f"local:{clean_name}", api_key.strip())

    ep_key, _ = sec.get_key(f"local:{clean_name}")
    reachable, discovered, err = probe_local_endpoint(ep, api_key=ep_key, timeout=2.0)

    if activate:
        chosen = ep.default_model or (discovered[0] if discovered else "")
        if chosen:
            cfg.active_model = chosen if (clean_name == "ollama" and norm_kind == "ollama") else f"{clean_name}:{chosen}"
            sess = load_workspace_session(ws)
            sess.active_model = cfg.active_model
            save_workspace_session(ws, sess)

    saved = save_platform_config(cfg, project_workspace=ws if project else None)
    click.secho(f"Registered local endpoint '{clean_name}' ({norm_url}) in {saved}.", fg="green")
    if reachable:
        click.secho(f"  Probe: ONLINE ({len(discovered)} model(s): {', '.join(discovered[:6])})", fg="cyan")
    else:
        click.secho(f"  Probe: not reachable yet ({err}) — saved cleanly for when server starts.", fg="yellow")


@models_group.command("remove-local")
@click.argument("name")
def remove_local_command(name: str) -> None:
    """Remove a custom local endpoint from ~/.archon/config.toml."""
    clean = name.strip().lower()
    if clean in ("ollama", "lmstudio"):
        raise click.ClickException(f"Built-in endpoint '{clean}' cannot be removed.")
    cfg = load_platform_config()
    if clean not in cfg.local_endpoints:
        raise click.ClickException(f"Local endpoint '{clean}' is not configured.")
    cfg.local_endpoints.pop(clean, None)
    SecretStore().clear_key(f"local:{clean}")
    save_platform_config(cfg)
    click.secho(f"Removed local endpoint '{clean}'.", fg="yellow")


def interactive_models_menu(session: Any, console: Any, select_fn: Any, item_cls: Any) -> None:
    """Interactive TUI workflow for selecting models, setting keys, or adding local endpoints."""
    ws = Path(session.target_path).resolve()
    action = select_fn(
        "Model & Provider Setup",
        [
            item_cls("switch", "Switch Active Model", f"Current: {session.model}"),
            item_cls("add_local", "Add Local Server (LM Studio / vLLM / llama.cpp)", "No API key required"),
            item_cls("set_key", "Set Cloud API Key", "OpenAI, Anthropic, Gemini, Groq, OmniKey, OpenRouter"),
            item_cls("back", "Return", ""),
        ],
        console=console,
    )
    if not action or action == "back":
        return

    if action == "switch":
        snap = discover_models(workspace=ws, probe_live=True, timeout=1.5)
        items = [item_cls(m, m, "Active" if m == session.model else "") for m in snap["models"]]
        items.append(item_cls("__custom__", "Enter custom model string...", "e.g. ollama:qwen2.5-coder:7b"))
        chosen = select_fn("Choose Model", items, console=console)
        if not chosen:
            return
        if chosen == "__custom__":
            chosen = input("Enter model string: ").strip()
            if not chosen:
                return
        cfg = load_platform_config()
        cfg.active_model = chosen
        save_platform_config(cfg)
        ws_sess = load_workspace_session(ws)
        ws_sess.active_model = chosen
        save_workspace_session(ws, ws_sess)
        session.model = chosen
        console.print(f"[green]Active model switched to:[/green] {chosen}")
        return

    if action == "add_local":
        name = input("Endpoint short name (e.g. vllm, llamacpp, lmstudio): ").strip()
        if not name:
            return
        url = input("Base URL (e.g. http://127.0.0.1:8080/v1): ").strip()
        if not url:
            return
        kind = input("Kind [openai_compat/ollama] (default openai_compat): ").strip().lower() or "openai_compat"
        default_mod = input("Default model name (optional): ").strip()
        clean_name = name.lower().replace(" ", "-")
        norm_kind = "ollama" if kind == "ollama" else "openai_compat"
        ep = LocalEndpointConfig(
            name=clean_name,
            kind=norm_kind,
            base_url=normalize_runtime_url(url, "" if norm_kind == "ollama" else "/v1"),
            default_model=default_mod,
            enabled=True,
        )
        cfg = load_platform_config()
        cfg.local_endpoints[clean_name] = ep
        reachable, discovered, err = probe_local_endpoint(ep, timeout=2.0)
        chosen = ep.default_model or (discovered[0] if discovered else "")
        if chosen:
            model_id = chosen if (clean_name == "ollama" and norm_kind == "ollama") else f"{clean_name}:{chosen}"
            cfg.active_model = model_id
            session.model = model_id
            ws_sess = load_workspace_session(ws)
            ws_sess.active_model = model_id
            save_workspace_session(ws, ws_sess)
        save_platform_config(cfg)
        if reachable:
            console.print(f"[green]Connected '{clean_name}' ({len(discovered)} model(s)).[/green]")
        else:
            console.print(f"[yellow]Saved '{clean_name}' (probe note: {err}).[/yellow]")
        return

    if action == "set_key":
        prov = select_fn(
            "Choose Cloud Provider",
            [item_cls(p, p, "") for p in ALL_CLOUD_PROVIDERS],
            console=console,
        )
        if not prov:
            return
        key_val = click.prompt(f"Enter API key for {prov}", hide_input=True).strip()
        if key_val:
            sec = SecretStore()
            sec.set_key(prov, key_val)
            console.print(f"[green]Saved {prov} key in {sec.backend}.[/green]")
