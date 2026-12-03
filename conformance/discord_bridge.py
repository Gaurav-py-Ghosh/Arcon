"""Self-serve Discord Bot Setup, OAuth2 Invite URL builder, REST helpers & Local Gateway Bridge."""
from __future__ import annotations

import asyncio
import base64
import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from conformance.platform_config import SecretStore, _mask_secret, load_platform_config

# View Channels (1024) | Send Messages (2048) | Embed Links (16384) | Attach Files (32768)
# Read Message History (65536) | Use Application Commands (2147483648)
DISCORD_DEFAULT_PERMISSIONS = 2147551232
DISCORD_API_BASE = "https://discord.com/api/v10"
DISCORD_GATEWAY_URL = "wss://gateway.discord.gg/?v=10&encoding=json"

HttpFn = Callable[[str, str, Optional[bytes], Dict[str, str], int], Tuple[int, bytes]]


def extract_app_id_from_bot_token(bot_token: str) -> str:
    """Decode the Discord Application/User snowflake embedded in the first segment of a Bot Token."""
    raw = (bot_token or "").strip()
    if raw.lower().startswith("bot "):
        raw = raw[4:].strip()
    if "." not in raw:
        return ""
    first_seg = raw.split(".", 1)[0].strip()
    if not first_seg:
        return ""
    padded = first_seg + "=" * ((4 - len(first_seg) % 4) % 4)
    try:
        decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("ascii", errors="ignore").strip()
    except Exception:
        return ""
    return decoded if decoded.isdigit() and len(decoded) >= 15 else ""


def build_discord_invite_url(
    application_id: str,
    permissions: int = DISCORD_DEFAULT_PERMISSIONS,
    guild_id: str = "",
) -> str:
    """Return a Discord OAuth2 authorization URL granting `bot` and `applications.commands` scopes."""
    app_id = (application_id or "").strip()
    if not app_id:
        return ""
    url = (
        f"https://discord.com/oauth2/authorize"
        f"?client_id={app_id}"
        f"&permissions={int(permissions)}"
        f"&scope=bot%20applications.commands"
    )
    clean_guild = (guild_id or "").strip()
    if clean_guild:
        url += f"&guild_id={clean_guild}"
    return url


def resolve_discord_settings(
    workspace: Optional[Path] = None,
    home: Optional[Path] = None,
) -> Dict[str, Any]:
    """Merge PlatformConfig.discord with SecretStore credentials and environment fallbacks."""
    cfg = load_platform_config(workspace=workspace, home=home)
    sec = SecretStore(home=home)
    d = cfg.discord

    bot_token, bot_src = sec.get_key("discord_bot_token")
    webhook_url, wh_src = sec.get_key("discord_webhook_url")
    ci_secret, _ = sec.get_key("ci_secret")

    bot_token = bot_token.strip()
    webhook_url = webhook_url.strip()
    app_id = (d.application_id or os.getenv("DISCORD_APPLICATION_ID") or "").strip()
    if not app_id and bot_token:
        app_id = extract_app_id_from_bot_token(bot_token)

    public_key = (d.public_key or os.getenv("DISCORD_PUBLIC_KEY") or "").strip()
    guild_id = (d.guild_id or os.getenv("DISCORD_GUILD_ID") or "").strip()
    channel_id = (d.channel_id or os.getenv("DISCORD_CHANNEL_ID") or "").strip()
    approver_ids = (d.approver_ids or os.getenv("DISCORD_APPROVER_IDS") or "").strip()
    interactions_base_url = (d.interactions_base_url or os.getenv("APPROVAL_API_URL") or "").strip().rstrip("/")
    invite_url = build_discord_invite_url(app_id, guild_id=guild_id)

    return {
        "application_id": app_id,
        "public_key": public_key,
        "guild_id": guild_id,
        "channel_id": channel_id,
        "approver_ids": approver_ids,
        "interactions_base_url": interactions_base_url,
        "gateway_bridge_enabled": bool(d.gateway_bridge_enabled),
        "bot_token": bot_token,
        "webhook_url": webhook_url,
        "ci_secret": ci_secret.strip(),
        "bot_configured": bool(bot_token),
        "webhook_configured": bool(webhook_url),
        "bot_token_masked": _mask_secret(bot_token),
        "webhook_url_masked": _mask_secret(webhook_url),
        "bot_source": bot_src,
        "webhook_source": wh_src,
        "invite_url": invite_url,
    }


def _default_http(
    url: str,
    method: str = "GET",
    body: Optional[bytes] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 15,
) -> Tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers or {}, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status), resp.read()
    except urllib.error.HTTPError as exc:
        return int(exc.code), (exc.read() if exc.fp else b"")
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Network error: {exc.reason}") from None


def _discord_http(
    url: str,
    method: str = "GET",
    payload: Optional[Any] = None,
    bot_token: str = "",
    http_fn: Optional[HttpFn] = None,
    timeout: int = 15,
) -> Tuple[int, Any]:
    transport = http_fn or _default_http
    headers: Dict[str, str] = {
        "Content-Type": "application/json",
        "User-Agent": "ArchonPlatform (https://github.com, 1.0)",
    }
    clean_tok = (bot_token or "").strip()
    if clean_tok:
        headers["Authorization"] = clean_tok if clean_tok.startswith("Bot ") else f"Bot {clean_tok}"
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    status, raw = transport(url, method, body, headers, timeout)
    try:
        parsed = json.loads(raw.decode("utf-8")) if raw else {}
    except Exception:
        parsed = {"raw": raw.decode("utf-8", errors="replace")[:400]}
    return status, parsed


def fetch_bot_identity(bot_token: str, http_fn: Optional[HttpFn] = None) -> Dict[str, Any]:
    """Verify a Bot Token by querying Discord `/users/@me`."""
    if not (bot_token or "").strip():
        return {"ok": False, "id": "", "username": "", "error": "Bot token is empty."}
    try:
        status, data = _discord_http(f"{DISCORD_API_BASE}/users/@me", "GET", bot_token=bot_token, http_fn=http_fn)
    except Exception as exc:
        return {"ok": False, "id": "", "username": "", "error": str(exc)}
    if 200 <= status < 300 and isinstance(data, dict) and data.get("id"):
        return {"ok": True, "id": str(data["id"]), "username": str(data.get("username") or "archon-bot"), "error": ""}
    msg = data.get("message") if isinstance(data, dict) else str(data)
    return {"ok": False, "id": "", "username": "", "error": msg or f"Discord HTTP {status}"}


def fetch_bot_guilds(bot_token: str, http_fn: Optional[HttpFn] = None) -> Dict[str, Any]:
    """List Discord servers (guilds) that the bot is currently a member of."""
    if not (bot_token or "").strip():
        return {"ok": False, "guilds": [], "error": "Bot token is required."}
    try:
        status, data = _discord_http(f"{DISCORD_API_BASE}/users/@me/guilds", "GET", bot_token=bot_token, http_fn=http_fn)
    except Exception as exc:
        return {"ok": False, "guilds": [], "error": str(exc)}
    if 200 <= status < 300 and isinstance(data, list):
        guilds = [
            {"id": str(g.get("id") or ""), "name": str(g.get("name") or g.get("id") or "Server")}
            for g in data
            if isinstance(g, dict) and g.get("id")
        ]
        guilds.sort(key=lambda item: item["name"].lower())
        return {"ok": True, "guilds": guilds, "error": ""}
    msg = data.get("message") if isinstance(data, dict) else str(data)
    return {"ok": False, "guilds": [], "error": msg or f"Discord HTTP {status}"}


def fetch_guild_channels(
    bot_token: str,
    guild_id: str,
    http_fn: Optional[HttpFn] = None,
) -> Dict[str, Any]:
    """List text & announcement channels inside a Discord guild."""
    if not (bot_token or "").strip() or not (guild_id or "").strip():
        return {"ok": False, "channels": [], "error": "Bot token and guild ID are required."}
    try:
        status, data = _discord_http(
            f"{DISCORD_API_BASE}/guilds/{guild_id.strip()}/channels",
            "GET",
            bot_token=bot_token,
            http_fn=http_fn,
        )
    except Exception as exc:
        return {"ok": False, "channels": [], "error": str(exc)}
    if 200 <= status < 300 and isinstance(data, list):
        text_channels = [
            {
                "id": str(c.get("id") or ""),
                "name": str(c.get("name") or c.get("id") or "channel"),
                "type": int(c.get("type") or 0),
                "position": int(c.get("position") or 0),
            }
            for c in data
            if isinstance(c, dict) and c.get("id") and int(c.get("type", 0)) in (0, 5)
        ]
        text_channels.sort(key=lambda c: (c["position"], c["name"].lower()))
        return {
            "ok": True,
            "channels": [{"id": c["id"], "name": c["name"], "type": c["type"]} for c in text_channels],
            "error": "",
        }
    msg = data.get("message") if isinstance(data, dict) else str(data)
    return {"ok": False, "channels": [], "error": msg or f"Discord HTTP {status}"}


def build_archon_slash_commands() -> List[Dict[str, Any]]:
    """Build Discord slash command definitions (`/ask`, `/audit`, `/change`) for any Archon workspace."""
    return [
        {
            "name": "ask",
            "description": "Ask Archon a question grounded in your active codebase",
            "options": [
                {
                    "name": "question",
                    "description": "Your question about modules, architecture, or flows",
                    "type": 3,
                    "required": True,
                }
            ],
        },
        {
            "name": "audit",
            "description": "Run a live Archon architecture conformance audit",
            "options": [
                {
                    "name": "project",
                    "description": "Target codebase to audit (defaults to Active Workspace)",
                    "type": 3,
                    "required": False,
                    "choices": [
                        {"name": "Active Workspace", "value": "workspace"},
                        {"name": "Archon Core (self-check)", "value": "archon"},
                        {"name": "Demo: ecommerce_platform", "value": "ecommerce_platform"},
                    ],
                },
                {
                    "name": "github_repo",
                    "description": "Optional GitHub repo (owner/repo or URL) to clone & audit",
                    "type": 3,
                    "required": False,
                },
                {
                    "name": "blueprint",
                    "description": "Architecture ruleset to check against",
                    "type": 3,
                    "required": False,
                    "choices": [
                        {"name": "Auto", "value": "auto"},
                        {"name": "Workspace Contract", "value": "workspace"},
                        {"name": "Clean Architecture", "value": "clean"},
                        {"name": "Archon System", "value": "archon"},
                        {"name": "MVC", "value": "mvc"},
                        {"name": "3-Tier Layered", "value": "layered"},
                    ],
                },
            ],
        },
        {
            "name": "change",
            "description": "Prompt Archon to modify code and send a diff approval card",
            "options": [
                {
                    "name": "prompt",
                    "description": "Describe the code change you want to make",
                    "type": 3,
                    "required": True,
                },
                {
                    "name": "project",
                    "description": "Target project to edit (defaults to Active Workspace)",
                    "type": 3,
                    "required": False,
                    "choices": [
                        {"name": "Active Workspace", "value": "workspace"},
                        {"name": "Archon Core", "value": "archon"},
                        {"name": "Demo: ecommerce_platform", "value": "ecommerce_platform"},
                    ],
                },
                {
                    "name": "file_path",
                    "description": "Optional relative file path to focus on",
                    "type": 3,
                    "required": False,
                },
            ],
        },
    ]


def sync_discord_slash_commands(
    application_id: str,
    bot_token: str,
    guild_id: str = "",
    http_fn: Optional[HttpFn] = None,
) -> Dict[str, Any]:
    """Register `/ask`, `/audit`, and `/change` on a specific guild (instant) or globally."""
    app_id = (application_id or "").strip() or extract_app_id_from_bot_token(bot_token)
    if not app_id or not (bot_token or "").strip():
        return {"ok": False, "count": 0, "scope": "", "error": "Application ID and Bot Token are required."}
    clean_guild = (guild_id or "").strip()
    if clean_guild:
        url = f"{DISCORD_API_BASE}/applications/{app_id}/guilds/{clean_guild}/commands"
        scope = f"guild:{clean_guild}"
    else:
        url = f"{DISCORD_API_BASE}/applications/{app_id}/commands"
        scope = "global"

    commands = build_archon_slash_commands()
    try:
        status, data = _discord_http(url, "PUT", payload=commands, bot_token=bot_token, http_fn=http_fn, timeout=20)
    except Exception as exc:
        return {"ok": False, "count": 0, "scope": scope, "error": str(exc)}

    if 200 <= status < 300:
        count = len(data) if isinstance(data, list) else len(commands)
        return {"ok": True, "count": count, "scope": scope, "error": ""}
    msg = data.get("message") if isinstance(data, dict) else str(data)
    return {"ok": False, "count": 0, "scope": scope, "error": msg or f"Discord HTTP {status}"}


def send_discord_test_message(
    bot_token: str = "",
    channel_id: str = "",
    webhook_url: str = "",
    workspace_name: str = "Archon Workspace",
    http_fn: Optional[HttpFn] = None,
) -> Dict[str, Any]:
    """Send a test connection card to a Discord channel via Bot Token or Webhook URL."""
    embed = {
        "title": "Archon Connected to Discord",
        "description": (
            f"Workspace `{workspace_name}` is linked.\n"
            "Try `/audit`, `/ask`, or `/change` here (when Gateway Bridge or Interactions URL is active)."
        ),
        "color": 3066993,
    }
    clean_tok = (bot_token or "").strip()
    clean_chan = (channel_id or "").strip()
    clean_hook = (webhook_url or "").strip()

    if clean_tok and clean_chan:
        url = f"{DISCORD_API_BASE}/channels/{clean_chan}/messages"
        try:
            status, data = _discord_http(
                url,
                "POST",
                payload={"embeds": [embed]},
                bot_token=clean_tok,
                http_fn=http_fn,
            )
        except Exception as exc:
            return {"ok": False, "mode": "bot", "message": str(exc)}
        if 200 <= status < 300:
            return {"ok": True, "mode": "bot", "message": f"Sent test message to channel {clean_chan}."}
        msg = data.get("message") if isinstance(data, dict) else str(data)
        return {"ok": False, "mode": "bot", "message": msg or f"Discord HTTP {status}"}

    if clean_hook:
        try:
            status, data = _discord_http(clean_hook, "POST", payload={"embeds": [embed]}, http_fn=http_fn)
        except Exception as exc:
            return {"ok": False, "mode": "webhook", "message": str(exc)}
        if 200 <= status < 300:
            return {"ok": True, "mode": "webhook", "message": "Sent test embed to Discord webhook."}
        msg = data.get("message") if isinstance(data, dict) else str(data)
        return {"ok": False, "mode": "webhook", "message": msg or f"Discord HTTP {status}"}

    return {
        "ok": False,
        "mode": "none",
        "message": "Configure either a Bot Token + Channel ID, or a Discord Webhook URL first.",
    }


# ── Local Outbound Gateway Bridge (No Public Tunnel Required) ──────────────────

class DiscordGatewayBridge:
    """Outbound Discord Gateway v10 WebSocket client receiving INTERACTION_CREATE events on localhost."""

    def __init__(
        self,
        bot_token: str,
        interaction_handler: Callable[[Dict[str, Any], Optional[Callable[..., Any]]], Dict[str, Any]],
    ) -> None:
        self.bot_token = (bot_token or "").strip()
        self.interaction_handler = interaction_handler
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.running = False
        self.connected = False
        self.bot_username = ""
        self.last_error = ""

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self.running = True
        self.last_error = ""
        self._thread = threading.Thread(target=self._run_thread, daemon=True, name="archon-discord-gateway")
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self.running = False
        self.connected = False

    def status(self) -> Dict[str, Any]:
        return {
            "running": self.running,
            "connected": self.connected,
            "bot_username": self.bot_username,
            "last_error": self.last_error,
        }

    def _run_thread(self) -> None:
        try:
            asyncio.run(self._gateway_loop())
        except Exception as exc:
            self.last_error = str(exc)
        finally:
            self.running = False
            self.connected = False

    async def _post_callback(self, session: Any, interaction_id: str, interaction_token: str, body: Dict[str, Any]) -> None:
        url = f"{DISCORD_API_BASE}/interactions/{interaction_id}/{interaction_token}/callback"
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "ArchonPlatform (https://github.com, 1.0)",
        }
        async with session.post(url, json=body, headers=headers, timeout=15) as resp:
            if resp.status >= 400:
                txt = await resp.text()
                self.last_error = f"Callback HTTP {resp.status}: {txt[:200]}"

    async def _gateway_loop(self) -> None:
        import aiohttp

        while not self._stop_event.is_set():
            heartbeat_task: Optional[asyncio.Task[Any]] = None
            last_seq: Optional[int] = None
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.ws_connect(DISCORD_GATEWAY_URL, heartbeat=None) as ws:
                        async def _heartbeat(interval_s: float) -> None:
                            while not self._stop_event.is_set():
                                await asyncio.sleep(interval_s)
                                await ws.send_json({"op": 1, "d": last_seq})

                        while not self._stop_event.is_set():
                            try:
                                msg = await asyncio.wait_for(ws.receive(), timeout=2.0)
                            except asyncio.TimeoutError:
                                continue

                            if msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                                break
                            if msg.type != aiohttp.WSMsgType.TEXT:
                                continue

                            pkt = json.loads(msg.data)
                            if pkt.get("s") is not None:
                                last_seq = pkt["s"]
                            op = pkt.get("op")
                            ev_type = pkt.get("t")
                            ev_data = pkt.get("d")

                            if op == 10 and isinstance(ev_data, dict):
                                interval = max(5.0, float(ev_data.get("heartbeat_interval", 41250)) / 1000.0)
                                heartbeat_task = asyncio.create_task(_heartbeat(interval))
                                await ws.send_json(
                                    {
                                        "op": 2,
                                        "d": {
                                            "token": self.bot_token,
                                            "intents": 0,
                                            "properties": {
                                                "os": "linux",
                                                "browser": "archon",
                                                "device": "archon",
                                            },
                                        },
                                    }
                                )
                            elif op == 0 and ev_type == "READY" and isinstance(ev_data, dict):
                                user = ev_data.get("user") or {}
                                self.bot_username = str(user.get("username") or "")
                                self.connected = True
                                self.last_error = ""
                            elif op == 0 and ev_type == "INTERACTION_CREATE" and isinstance(ev_data, dict):
                                iid = str(ev_data.get("id") or "")
                                itok = str(ev_data.get("token") or "")
                                deferred: List[Tuple[Callable[..., Any], Tuple[Any, ...]]] = []
                                try:
                                    resp_body = self.interaction_handler(
                                        ev_data,
                                        lambda fn, *args: deferred.append((fn, args)),
                                    )
                                except Exception as exc:
                                    resp_body = {
                                        "type": 4,
                                        "data": {"content": f"Archon error: {exc}", "flags": 64},
                                    }
                                if iid and itok and isinstance(resp_body, dict):
                                    await self._post_callback(session, iid, itok, resp_body)
                                for fn, args in deferred:
                                    threading.Thread(target=fn, args=args, daemon=True).start()
            except Exception as exc:
                self.connected = False
                self.last_error = str(exc)
            finally:
                if heartbeat_task:
                    heartbeat_task.cancel()
                self.connected = False

            if not self._stop_event.is_set():
                time.sleep(3.0)


_BRIDGE_LOCK = threading.Lock()
_ACTIVE_BRIDGE: Optional[DiscordGatewayBridge] = None


def start_gateway_bridge(
    bot_token: str,
    interaction_handler: Callable[[Dict[str, Any], Optional[Callable[..., Any]]], Dict[str, Any]],
) -> Dict[str, Any]:
    """Start or restart the singleton local Discord Gateway bridge."""
    global _ACTIVE_BRIDGE
    clean_tok = (bot_token or "").strip()
    if not clean_tok:
        raise ValueError("Bot token is required to start the Discord Gateway bridge.")
    with _BRIDGE_LOCK:
        if _ACTIVE_BRIDGE is not None:
            if _ACTIVE_BRIDGE.bot_token == clean_tok and _ACTIVE_BRIDGE.running:
                return _ACTIVE_BRIDGE.status()
            _ACTIVE_BRIDGE.stop()
        bridge = DiscordGatewayBridge(clean_tok, interaction_handler)
        bridge.start()
        _ACTIVE_BRIDGE = bridge
        return bridge.status()


def stop_gateway_bridge() -> Dict[str, Any]:
    """Stop any running singleton Discord Gateway bridge."""
    global _ACTIVE_BRIDGE
    with _BRIDGE_LOCK:
        if _ACTIVE_BRIDGE is not None:
            _ACTIVE_BRIDGE.stop()
            st = _ACTIVE_BRIDGE.status()
            _ACTIVE_BRIDGE = None
            return st
    return {"running": False, "connected": False, "bot_username": "", "last_error": ""}


def get_gateway_bridge_status() -> Dict[str, Any]:
    """Return status of the local Discord Gateway bridge without mutating state."""
    with _BRIDGE_LOCK:
        if _ACTIVE_BRIDGE is not None:
            return _ACTIVE_BRIDGE.status()
    return {"running": False, "connected": False, "bot_username": "", "last_error": ""}
