"""Tests for FastAPI authentication guard and SQLite persistent memory."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[4]
COPILOT_DIR = REPO_ROOT / "copilot_ide"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(COPILOT_DIR) not in sys.path:
    sys.path.insert(0, str(COPILOT_DIR))


def _make_app(db_path: Path, auth_required: str = "1"):
    from fastapi import FastAPI
    from fastapi.middleware.cors import CORSMiddleware

    from services.orchestrator_service.app.routers.auth import router as auth_router
    from services.orchestrator_service.app.routers.health_rag import router as health_rag_router
    from services.orchestrator_service.app.routers.memory import router as memory_router
    from services.orchestrator_service.app.routers.workspace import router as workspace_router
    from services.orchestrator_service.app.services.auth_deps import AuthGuardMiddleware
    from services.orchestrator_service.app.services.memory_db import init_db

    os.environ["ARCHON_DB_PATH"] = str(db_path)
    os.environ["ARCHON_AUTH_REQUIRED"] = auth_required
    init_db()

    app = FastAPI()
    app.add_middleware(AuthGuardMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(auth_router)
    app.include_router(memory_router)
    app.include_router(health_rag_router)
    app.include_router(workspace_router)
    return app


def test_auth_gate_cors_and_lifecycle():
    with tempfile.TemporaryDirectory() as td:
        db_path = Path(td) / "archon_memory.db"
        with patch.dict(
            os.environ,
            {"ARCHON_DB_PATH": str(db_path), "ARCHON_AUTH_REQUIRED": "1"},
            clear=False,
        ):
            app = _make_app(db_path, auth_required="1")
            with TestClient(app) as client:
                # Public endpoints stay accessible
                r_health = client.get("/health")
                assert r_health.status_code == 200
                r_status = client.get("/api/auth/status")
                assert r_status.status_code == 200
                assert r_status.json() == {"auth_required": True, "has_users": False}

                # Protected routes reject unauthenticated calls with CORS header intact
                r_proj = client.get("/api/workspace/projects", headers={"Origin": "http://localhost:3000"})
                assert r_proj.status_code == 401
                assert r_proj.headers.get("access-control-allow-origin") == "*"

                r_mem = client.get("/api/memory/bootstrap")
                assert r_mem.status_code == 401

                # Preflight OPTIONS succeeds without auth
                r_opt = client.options(
                    "/api/memory/bootstrap",
                    headers={
                        "Origin": "http://localhost:3000",
                        "Access-Control-Request-Method": "GET",
                        "Access-Control-Request-Headers": "authorization",
                    },
                )
                assert r_opt.status_code == 200
                assert r_opt.headers.get("access-control-allow-origin") == "*"

                # Weak password rejected
                r_weak = client.post(
                    "/api/auth/register",
                    json={"username": "alice", "email": "alice@example.com", "password": "123"},
                )
                assert r_weak.status_code == 400

                # Register valid user
                r_reg = client.post(
                    "/api/auth/register",
                    json={
                        "username": "alice",
                        "email": "alice@example.com",
                        "password": "secret-password",
                        "display_name": "Alice Dev",
                    },
                )
                assert r_reg.status_code == 200, r_reg.text
                reg_data = r_reg.json()
                token = reg_data["token"]
                assert "password_hash" not in reg_data["user"]
                assert reg_data["user"]["username"] == "alice"

                # Duplicate username or email returns 409
                r_dup = client.post(
                    "/api/auth/register",
                    json={"username": "ALICE", "email": "other@example.com", "password": "secret-password"},
                )
                assert r_dup.status_code == 409
                r_dup_email = client.post(
                    "/api/auth/register",
                    json={"username": "alice2", "email": "alice@example.com", "password": "secret-password"},
                )
                assert r_dup_email.status_code == 409

                # Login by username and by email both work; bad password fails
                r_bad = client.post("/api/auth/login", json={"identifier": "alice", "password": "wrong"})
                assert r_bad.status_code == 401
                r_login_user = client.post(
                    "/api/auth/login", json={"identifier": "alice", "password": "secret-password"}
                )
                assert r_login_user.status_code == 200
                r_login_email = client.post(
                    "/api/auth/login", json={"identifier": "alice@example.com", "password": "secret-password"}
                )
                assert r_login_email.status_code == 200

                # /me works with bearer token
                auth_hdr = {"Authorization": f"Bearer {token}"}
                r_me = client.get("/api/auth/me", headers=auth_hdr)
                assert r_me.status_code == 200
                assert r_me.json()["authenticated"] is True
                assert r_me.json()["user"]["username"] == "alice"

                # Logout invalidates token
                r_out = client.post("/api/auth/logout", headers=auth_hdr)
                assert r_out.status_code == 200
                assert client.get("/api/memory/bootstrap", headers=auth_hdr).status_code == 401
                assert client.get("/api/auth/me", headers=auth_hdr).json()["authenticated"] is False


def test_persistent_memory_roundtrip_and_isolation():
    with tempfile.TemporaryDirectory() as td:
        db_path = Path(td) / "archon_memory.db"
        with patch.dict(
            os.environ,
            {"ARCHON_DB_PATH": str(db_path), "ARCHON_AUTH_REQUIRED": "1"},
            clear=False,
        ):
            app1 = _make_app(db_path, auth_required="1")
            with TestClient(app1) as c1:
                reg_a = c1.post(
                    "/api/auth/register",
                    json={"username": "alice", "email": "alice@example.com", "password": "password1"},
                ).json()
                reg_b = c1.post(
                    "/api/auth/register",
                    json={"username": "bob", "email": "bob@example.com", "password": "password2"},
                ).json()
                hdr_a = {"Authorization": f"Bearer {reg_a['token']}"}
                hdr_b = {"Authorization": f"Bearer {reg_b['token']}"}

                # Alice saves state, projects, tabs, chat threads, and studio snapshots
                assert c1.patch(
                    "/api/memory/state",
                    headers=hdr_a,
                    json={
                        "selected_model": "gpt-4.1-mini",
                        "permission_mode": "auto_edit",
                        "editor_prefs": {"fontSize": 15, "wordWrap": True},
                    },
                ).status_code == 200

                assert c1.put(
                    "/api/memory/projects",
                    headers=hdr_a,
                    json={
                        "project_key": "/repos/alpha",
                        "project_path": "/repos/alpha",
                        "project_name": "alpha",
                        "kind": "local",
                        "git_branch": "feat/auth",
                    },
                ).status_code == 200
                assert c1.put(
                    "/api/memory/projects/tabs",
                    headers=hdr_a,
                    json={
                        "project_key": "/repos/alpha",
                        "open_tabs": ["src/main.py", "README.md"],
                        "active_tab_path": "src/main.py",
                    },
                ).status_code == 200

                assert c1.put(
                    "/api/memory/chats/thread-a1",
                    headers=hdr_a,
                    json={
                        "project_key": "/repos/alpha",
                        "messages": [
                            {"id": "1", "role": "user", "content": "Add login flow"},
                            {"id": "2", "role": "assistant", "content": "Done!"},
                        ],
                    },
                ).status_code == 200
                assert c1.put(
                    "/api/memory/chats/thread-a2",
                    headers=hdr_a,
                    json={
                        "project_key": "/repos/beta",
                        "messages": [{"id": "3", "role": "user", "content": "Fix cycles"}],
                    },
                ).status_code == 200

                assert c1.put(
                    "/api/memory/studio/architect",
                    headers=hdr_a,
                    json={"title": "Payments", "payload": {"prompt": "Build payments service"}},
                ).status_code == 200
                assert c1.put(
                    "/api/memory/studio/conformance",
                    headers=hdr_a,
                    json={"title": "alpha", "payload": {"targetPath": "/repos/alpha", "lastScore": 94.5}},
                ).status_code == 200

                # Bob cannot see or delete Alice's data
                assert c1.get("/api/memory/chats/thread-a1", headers=hdr_b).status_code == 404
                assert c1.delete("/api/memory/chats/thread-a1", headers=hdr_b).status_code == 404
                assert c1.put(
                    "/api/memory/chats/thread-a1",
                    headers=hdr_b,
                    json={"project_key": "/repos/bob", "messages": [{"role": "user", "content": "hijack"}]},
                ).status_code == 403
                assert c1.get("/api/memory/projects", headers=hdr_b).json()["recent_projects"] == []
                assert c1.get("/api/memory/studio/architect", headers=hdr_b).json()["latest"] is None

                # Bob creates his own thread to verify clear-all isolation
                assert c1.put(
                    "/api/memory/chats/thread-b1",
                    headers=hdr_b,
                    json={"project_key": "/repos/bob", "messages": [{"role": "user", "content": "Bob chat"}]},
                ).status_code == 200

            # New app instance simulates server restart against same SQLite DB
            app2 = _make_app(db_path, auth_required="1")
            with TestClient(app2) as c2:
                boot = c2.get("/api/memory/bootstrap", headers=hdr_a).json()
                assert boot["memory"]["last_project_path"] == "/repos/alpha"
                assert boot["memory"]["selected_model"] == "gpt-4.1-mini"
                assert boot["memory"]["permission_mode"] == "auto_edit"
                assert boot["memory"]["editor_prefs"] == {"fontSize": 15, "wordWrap": True}
                assert boot["recent_projects"][0]["open_tabs"] == ["src/main.py", "README.md"]
                assert boot["recent_projects"][0]["active_tab_path"] == "src/main.py"
                assert boot["summary"]["thread_count"] == 2

                alpha_threads = c2.get("/api/memory/chats?project_key=/repos/alpha", headers=hdr_a).json()["threads"]
                assert len(alpha_threads) == 1
                assert alpha_threads[0]["title"] == "Add login flow"
                assert c2.get("/api/memory/chats/thread-a1", headers=hdr_a).json()["thread"]["messages"][1]["content"] == "Done!"

                arch_snap = c2.get("/api/memory/studio/architect", headers=hdr_a).json()["latest"]
                assert arch_snap["payload"]["prompt"] == "Build payments service"
                conf_snap = c2.get("/api/memory/studio/conformance", headers=hdr_a).json()["latest"]
                assert conf_snap["payload"]["lastScore"] == 94.5

                # Deleting Alice's thread & clearing Alice's memory leaves Bob untouched
                assert c2.delete("/api/memory/chats/thread-a2", headers=hdr_a).status_code == 200
                cleared = c2.delete("/api/memory/all", headers=hdr_a).json()
                assert cleared["summary"]["thread_count"] == 0
                assert cleared["recent_projects"] == []
                assert len(c2.get("/api/memory/chats", headers=hdr_b).json()["threads"]) == 1


def test_local_auth_bypass_mode():
    with tempfile.TemporaryDirectory() as td:
        db_path = Path(td) / "archon_memory.db"
        with patch.dict(
            os.environ,
            {"ARCHON_DB_PATH": str(db_path), "ARCHON_AUTH_REQUIRED": "0"},
            clear=False,
        ):
            app = _make_app(db_path, auth_required="0")
            with TestClient(app) as client:
                me = client.get("/api/auth/me").json()
                assert me["authenticated"] is True
                assert me["auth_required"] is False
                assert me["bypass"] is True
                assert me["user"]["username"] == "local"

                assert client.get("/api/workspace/projects").status_code == 200
                assert client.get("/api/memory/bootstrap").status_code == 200


def test_online_only_default_detection():
    from services.orchestrator_service.app.services.auth_deps import is_auth_required
    from services.orchestrator_service.app.services.memory_db import init_db

    clean_env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("ARCHON_AUTH_REQUIRED", "CONTAINER_APP_NAME", "CONTAINER_APP_ENV_DNS_SUFFIX", "ARCHON_ONLINE_MODE")
    }
    with patch.dict(os.environ, clean_env, clear=True):
        assert is_auth_required() is False

    with patch.dict(os.environ, {**clean_env, "CONTAINER_APP_NAME": "archon-api"}, clear=True):
        assert is_auth_required() is True

    with tempfile.TemporaryDirectory() as td:
        db_path = Path(td) / "delete_mode.db"
        with patch.dict(
            os.environ,
            {**clean_env, "ARCHON_DB_PATH": str(db_path), "ARCHON_SQLITE_JOURNAL_MODE": "DELETE"},
            clear=True,
        ):
            init_db()
            assert db_path.is_file()
