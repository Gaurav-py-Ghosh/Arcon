"""Offline unit & integration tests for Self-Serve Discord Bot Setup, Invite URL, Local Gateway Bridge & CLI."""
from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from click.testing import CliRunner

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _fake_bot_token(app_id: str = "123456789012345678") -> str:
    b64 = base64.urlsafe_b64encode(app_id.encode("ascii")).decode("ascii").rstrip("=")
    return f"{b64}.fakeSigPart.secretPart123456"


class TestDiscordBridgeHelpersAndConfig(unittest.TestCase):
    def test_token_app_id_extraction_invite_and_toml_persistence(self):
        from conformance.discord_bridge import (
            DISCORD_DEFAULT_PERMISSIONS,
            build_discord_invite_url,
            extract_app_id_from_bot_token,
            resolve_discord_settings,
        )
        from conformance.platform_config import PlatformConfig, SecretStore, load_platform_config, save_platform_config

        tok = _fake_bot_token("987654321098765432")
        self.assertEqual(extract_app_id_from_bot_token(tok), "987654321098765432")
        self.assertEqual(extract_app_id_from_bot_token("invalid-token"), "")

        invite = build_discord_invite_url("987654321098765432", guild_id="555666777")
        self.assertIn("client_id=987654321098765432", invite)
        self.assertIn(f"permissions={DISCORD_DEFAULT_PERMISSIONS}", invite)
        self.assertIn("scope=bot%20applications.commands", invite)
        self.assertIn("guild_id=555666777", invite)

        with tempfile.TemporaryDirectory() as td:
            home = Path(td) / "archon_home"
            with patch.dict(os.environ, {"ARCHON_HOME": str(home)}, clear=False):
                cfg = PlatformConfig()
                cfg.discord.guild_id = "111222"
                cfg.discord.channel_id = "333444"
                cfg.discord.gateway_bridge_enabled = True
                save_platform_config(cfg, home=home)

                sec = SecretStore(home=home)
                sec.set_key("discord_bot_token", tok)
                sec.set_key("discord_webhook_url", "https://discord.com/api/webhooks/1/abc")

                reloaded = load_platform_config(home=home)
                self.assertEqual(reloaded.discord.guild_id, "111222")
                self.assertEqual(reloaded.discord.channel_id, "333444")
                self.assertTrue(reloaded.discord.gateway_bridge_enabled)

                ds = resolve_discord_settings(home=home)
                self.assertEqual(ds["application_id"], "987654321098765432")
                self.assertTrue(ds["bot_configured"])
                self.assertTrue(ds["webhook_configured"])
                self.assertIn("client_id=987654321098765432", ds["invite_url"])


class TestDiscordEndpointsAndCli(unittest.TestCase):
    def test_platform_discord_routes_and_workspace_audit(self):
        from fastapi.testclient import TestClient

        from cli.ui_server import _ensure_import_paths, build_unified_app
        from conformance.scaffolder import init_workspace
        _ensure_import_paths()
        from services.orchestrator_service.app.ci_approvals.discord_bot import run_discord_audit_summary

        tok = _fake_bot_token("222333444555666777")
        seen_calls = []

        def fake_http(url: str, method: str = "GET", body=None, _headers=None, _timeout: int = 15):
            seen_calls.append((method, url))
            if url.endswith("/users/@me"):
                return 200, json.dumps({"id": "222333444555666777", "username": "ArchonCI"}).encode("utf-8")
            if url.endswith("/users/@me/guilds"):
                return 200, json.dumps([{"id": "888", "name": "My Dev Server"}]).encode("utf-8")
            if url.endswith("/guilds/888/channels"):
                return 200, json.dumps([
                    {"id": "999", "name": "archon-alerts", "type": 0, "position": 1},
                    {"id": "998", "name": "voice", "type": 2, "position": 0},
                ]).encode("utf-8")
            if url.endswith("/commands"):
                return 200, json.dumps([{"name": "ask"}, {"name": "audit"}, {"name": "change"}]).encode("utf-8")
            if url.endswith("/channels/999/messages"):
                return 200, json.dumps({"id": "msg-1"}).encode("utf-8")
            return 404, b"{}"

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            ws = root / "user_app"
            with patch.dict(os.environ, {"ARCHON_HOME": str(home)}, clear=False):
                init_workspace(ws, project_name="UserOrders", blueprint="clean", stack="python")

                app = build_unified_app(workspace=ws)
                with TestClient(app) as client, patch("conformance.discord_bridge._default_http", side_effect=fake_http):
                    r_put = client.put(
                        "/api/platform/discord/config",
                        json={
                            "bot_token": tok,
                            "guild_id": "888",
                            "channel_id": "999",
                        },
                    )
                    self.assertEqual(r_put.status_code, 200, r_put.text)
                    pdata = r_put.json()
                    self.assertTrue(pdata["bot_configured"])
                    self.assertEqual(pdata["application_id"], "222333444555666777")
                    self.assertIn("client_id=222333444555666777", pdata["invite_url"])

                    r_guilds = client.get("/api/platform/discord/guilds")
                    self.assertEqual(r_guilds.status_code, 200)
                    self.assertEqual(r_guilds.json()["guilds"][0]["name"], "My Dev Server")

                    r_ch = client.get("/api/platform/discord/guilds/888/channels")
                    self.assertEqual(r_ch.status_code, 200)
                    self.assertEqual([c["id"] for c in r_ch.json()["channels"]], ["999"])

                    r_sync = client.post("/api/platform/discord/sync-commands", json={})
                    self.assertEqual(r_sync.status_code, 200)
                    self.assertEqual(r_sync.json()["count"], 3)
                    self.assertEqual(r_sync.json()["scope"], "guild:888")

                    r_test = client.post("/api/platform/discord/test")
                    self.assertEqual(r_test.status_code, 200)
                    self.assertEqual(r_test.json()["mode"], "bot")

                    # Verify Discord /audit defaults cleanly to active workspace with .archon/ruleset.json
                    with patch.dict(os.environ, {"WORKSPACE_ROOT": str(ws)}, clear=False):
                        summary, meta = run_discord_audit_summary(project="workspace", blueprint="auto")
                        self.assertEqual(meta["violations_count"], 0)
                        self.assertIn("100.0%", summary)

    def test_cli_discord_setup_invite_status_and_test(self):
        from cli.main import cli

        runner = CliRunner()
        tok = _fake_bot_token("333444555666777888")

        def fake_http(_url: str, _method: str = "GET", _body=None, _headers=None, _timeout: int = 15):
            return 200, json.dumps({"id": "msg-cli"}).encode("utf-8")

        with tempfile.TemporaryDirectory() as td:
            home = Path(td) / "home"
            with patch.dict(os.environ, {"ARCHON_HOME": str(home)}, clear=False):
                r_setup = runner.invoke(
                    cli,
                    ["discord", "setup", "--bot-token", tok, "--guild-id", "77", "--channel-id", "88"],
                )
                self.assertEqual(r_setup.exit_code, 0, r_setup.output)
                self.assertIn("333444555666777888", r_setup.output)

                r_inv = runner.invoke(cli, ["discord", "invite"])
                self.assertEqual(r_inv.exit_code, 0, r_inv.output)
                self.assertIn("https://discord.com/oauth2/authorize?client_id=333444555666777888", r_inv.output)

                r_stat = runner.invoke(cli, ["discord", "status"])
                self.assertEqual(r_stat.exit_code, 0, r_stat.output)
                self.assertIn("333444555666777888", r_stat.output)

                with patch("conformance.discord_bridge._default_http", side_effect=fake_http):
                    r_test = runner.invoke(cli, ["discord", "test"])
                    self.assertEqual(r_test.exit_code, 0, r_test.output)
                    self.assertIn("OK (bot)", r_test.output)


if __name__ == "__main__":
    unittest.main()
