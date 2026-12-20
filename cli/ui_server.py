"""Single-port native server for Archon Web UI, Orchestrator API, Conformance, ArcGen, and local PTY shell."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from cli.runner.pty_session import default_shell
from cli.runner.server import GITHUB_ROUTES, Spawn, github_login, inject_token
from cli.runner.token_store import TokenStore

REPO_ROOT = Path(__file__).resolve().parent.parent


def find_ui_dist() -> Optional[Path]:
    """Locate the prebuilt static Next.js export directory."""
    env_dist = (os.environ.get("ARCHON_UI_DIST") or "").strip()
    candidates = [
        Path(env_dist).expanduser() if env_dist else None,
        REPO_ROOT / "copilot_ide" / "frontend" / "out",
        Path(__file__).resolve().parent / "ui_dist",
    ]
    for cand in candidates:
        if cand and cand.is_dir() and (cand / "index.html").is_file():
            return cand.resolve()
    return None


def _auto_build_ui_dist(echo=print) -> Optional[Path]:
    """Build the static Next.js frontend bundle automatically on first run if npm is available."""
    frontend_dir = REPO_ROOT / "copilot_ide" / "frontend"
    npm_bin = shutil.which("npm")
    if (frontend_dir / "package.json").is_file() and npm_bin:
        echo("Building Archon Web Studio static bundle (first run only)...")
        if not (frontend_dir / "node_modules").is_dir():
            subprocess.run([npm_bin, "ci"], cwd=str(frontend_dir), check=False)
        subprocess.run([npm_bin, "run", "build:static"], cwd=str(frontend_dir), check=False)
    return find_ui_dist()


def _ensure_import_paths() -> None:
    copilot_dir = str(REPO_ROOT / "copilot_ide")
    if copilot_dir not in sys.path:
        sys.path.insert(0, copilot_dir)


_CACHED_ARCGEN_ROUTERS: Optional[Tuple[Any, Any]] = None


def _mount_arcgen_routes(app: FastAPI, workspace: Path) -> bool:
    """Mount ArcGen routes in-process safely even if another test/service populated sys.modules['app']."""
    global _CACHED_ARCGEN_ROUTERS

    arcgen_root = REPO_ROOT / "copilot_ide" / "services" / "arcgen_service"
    arcgen_dir = str(arcgen_root)
    if not arcgen_root.is_dir():
        return False

    if _CACHED_ARCGEN_ROUTERS is None:
        stashed_mods = {
            k: v for k, v in sys.modules.items() if k == "app" or k.startswith("app.")
        }
        sys_path_added = False
        try:
            for k in stashed_mods:
                sys.modules.pop(k, None)
            if arcgen_dir not in sys.path:
                sys.path.insert(0, arcgen_dir)
                sys_path_added = True
            else:
                sys.path.remove(arcgen_dir)
                sys.path.insert(0, arcgen_dir)
                sys_path_added = True

            from app.llm_router import router as arcgen_llm_router
            from app import router as arcgen_router_mod

            _CACHED_ARCGEN_ROUTERS = (arcgen_llm_router, arcgen_router_mod)
        except Exception:
            return False
        finally:
            if sys_path_added and arcgen_dir in sys.path:
                sys.path.remove(arcgen_dir)
                sys.path.append(arcgen_dir)
            if stashed_mods:
                for k in [name for name in list(sys.modules) if name == "app" or name.startswith("app.")]:
                    sys.modules.pop(k, None)
                sys.modules.update(stashed_mods)

    arcgen_llm_router, arcgen_router_mod = _CACHED_ARCGEN_ROUTERS
    arcgen_router_mod.WORKSPACE_ROOT = workspace
    app.include_router(arcgen_llm_router, prefix="/api/arcgen/llm", tags=["arcgen-llm"])
    app.include_router(arcgen_router_mod.router, prefix="/api/arcgen", tags=["arcgen"])
    return True


def build_unified_app(
    workspace: Optional[Path] = None,
    eval_mode: bool = False,
    ui_dist: Optional[Path] = None,
    spawn: Optional[Spawn] = None,
) -> FastAPI:
    """Assemble a single FastAPI app serving UI + API + Conformance + ArcGen + /pty shell."""
    resolved_ws = Path(workspace or os.getcwd()).resolve()
    os.environ["WORKSPACE_ROOT"] = str(resolved_ws)
    os.environ["ARCHON_NATIVE_MODE"] = "1"
    os.environ["ARCHON_EVAL_MODE"] = "1" if eval_mode else "0"
    os.environ.setdefault("ARCHON_AUTH_REQUIRED", "0")

    _ensure_import_paths()

    from services.orchestrator_service.app.ci_approvals import router as ci_approval_router, start_ci_workspace_worker
    from services.orchestrator_service.app.routers.agent import router as agent_router
    from services.orchestrator_service.app.routers.auth import router as auth_router
    from services.orchestrator_service.app.routers.cloud_models import router as cloud_models_router
    from services.orchestrator_service.app.routers.conformance import router as conformance_router
    from services.orchestrator_service.app.routers.github import router as github_router
    from services.orchestrator_service.app.routers.health_rag import router as health_rag_router
    from services.orchestrator_service.app.routers.memory import router as memory_router
    from services.orchestrator_service.app.routers.terminal import router as terminal_router
    from services.orchestrator_service.app.routers.workspace import router as workspace_router
    from services.orchestrator_service.app.services.auth_deps import AuthGuardMiddleware
    from services.orchestrator_service.app.services.memory_db import init_db
    from services.orchestrator_service.app.services.workspace_paths import (
        add_recent_project,
        set_active_workspace_root,
    )

    set_active_workspace_root(resolved_ws)
    add_recent_project(str(resolved_ws).replace("\\", "/"))
    init_db()

    @asynccontextmanager
    async def _lifespan(_app: FastAPI):
        set_active_workspace_root(resolved_ws)
        init_db()
        try:
            subprocess.run(["git", "config", "--global", "--add", "safe.directory", "*"], check=False)
        except Exception:
            pass
        start_ci_workspace_worker()
        started_bridge = False
        try:
            from conformance.discord_bridge import resolve_discord_settings, start_gateway_bridge
            from services.orchestrator_service.app.routers.cloud_models import make_discord_interaction_handler

            ds = resolve_discord_settings(workspace=resolved_ws)
            if ds.get("gateway_bridge_enabled") and ds.get("bot_token"):
                start_gateway_bridge(str(ds["bot_token"]), make_discord_interaction_handler())
                started_bridge = True
        except Exception:
            pass
        try:
            yield
        finally:
            if started_bridge:
                try:
                    from conformance.discord_bridge import stop_gateway_bridge

                    stop_gateway_bridge()
                except Exception:
                    pass

    app = FastAPI(
        title="Archon Native Platform",
        version="1.0.0",
        description="Unified Archon UI, Agent IDE, Conformance Studio, ArcGen, and Local PTY Shell",
        lifespan=_lifespan,
    )
    # Register AuthGuardMiddleware first so CORSMiddleware stays outermost (adds CORS headers to 401 & OPTIONS)
    app.add_middleware(AuthGuardMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(auth_router)
    app.include_router(memory_router)
    app.include_router(conformance_router, prefix="/api/conformance", tags=["conformance"])
    app.include_router(ci_approval_router, prefix="/api/ci/approvals", tags=["ci-approvals"])
    app.include_router(health_rag_router)
    app.include_router(workspace_router)
    app.include_router(terminal_router)
    app.include_router(github_router)
    app.include_router(agent_router)
    app.include_router(cloud_models_router)
    _mount_arcgen_routes(app, resolved_ws)

    # ── Native Local Runner Endpoints (/status, /github/token, /proxy/*, /pty) ──
    token_store = TokenStore()
    shell_argv = default_shell()

    if spawn is None:
        from cli.runner.pty_session import PtySession

        def _default_spawn(argv: List[str], cwd: str, cols: int, rows: int):
            return PtySession(argv, cwd, cols, rows)

        spawn_fn = _default_spawn
    else:
        spawn_fn = spawn

    @app.get("/status")
    async def runner_status(request: Request) -> Dict[str, Any]:
        token, login = token_store.get()
        return {
            "runner": "archon",
            "version": "1",
            "cwd": str(resolved_ws),
            "shell": os.path.basename(shell_argv[0]).removesuffix(".exe"),
            "platform": sys.platform,
            "api_url": str(request.base_url).rstrip("/"),
            "eval_mode": eval_mode,
            "github": {"connected": bool(token), "login": login},
        }

    @app.put("/github/token")
    async def put_github_token(request: Request) -> Dict[str, Any]:
        try:
            token = str((await request.json()).get("token", "")).strip()
        except ValueError:
            token = ""
        if not token:
            raise HTTPException(status_code=400, detail='Send {"token": "ghp_..."}.')
        import aiohttp

        async with aiohttp.ClientSession() as http:
            try:
                login = await github_login(http, token)
            except Exception as exc:
                raise HTTPException(status_code=502, detail=f"Could not reach GitHub: {exc}")
        if not login:
            raise HTTPException(status_code=400, detail="GitHub rejected this token.")
        token_store.set(token, login)
        return {"connected": True, "login": login}

    @app.delete("/github/token")
    async def delete_github_token() -> Dict[str, Any]:
        token_store.clear()
        return {"connected": False, "login": None}

    @app.api_route("/proxy/{api_path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
    async def proxy_github_call(api_path: str, request: Request) -> Response:
        route = api_path.strip("/")
        if route not in GITHUB_ROUTES:
            raise HTTPException(status_code=404, detail=f"/{route} is not a forwarded GitHub route.")
        query = dict(request.query_params)
        raw_body = await request.body()
        body = None
        if raw_body:
            try:
                body = json.loads(raw_body)
            except ValueError:
                raise HTTPException(status_code=400, detail="Expected a JSON body.")
        token, _ = token_store.get()
        if token:
            query, body = inject_token(route, token, query, body)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1",
            timeout=120.0,
        ) as client:
            upstream = await client.request(request.method, f"/{route}", params=query, json=body)
            return Response(
                content=upstream.content,
                status_code=upstream.status_code,
                media_type=upstream.headers.get("content-type", "application/json"),
            )

    @app.websocket("/pty")
    async def pty_websocket(ws: WebSocket) -> None:
        await ws.accept()
        try:
            cols = max(1, min(int(ws.query_params.get("cols", 80)), 1000))
        except ValueError:
            cols = 80
        try:
            rows = max(1, min(int(ws.query_params.get("rows", 24)), 1000))
        except ValueError:
            rows = 24

        try:
            pty_proc = spawn_fn(shell_argv, str(resolved_ws), cols, rows)
        except Exception as exc:
            await ws.send_json({"type": "error", "message": f"Could not start {shell_argv[0]}: {exc}"})
            await ws.close()
            return

        loop = asyncio.get_running_loop()
        output: asyncio.Queue = asyncio.Queue()

        def read_loop() -> None:
            while True:
                data = pty_proc.read()
                loop.call_soon_threadsafe(output.put_nowait, data)
                if not data:
                    loop.call_soon_threadsafe(output.put_nowait, ("exit", pty_proc.wait()))
                    return

        threading.Thread(target=read_loop, daemon=True, name=f"pty-{pty_proc.pid}").start()

        async def forward() -> None:
            while True:
                item = await output.get()
                if isinstance(item, tuple):
                    await ws.send_json({"type": "exit", "code": item[1]})
                    await ws.close()
                    return
                if item:
                    await ws.send_bytes(item)

        await ws.send_json({
            "type": "ready",
            "shell": os.path.basename(shell_argv[0]).removesuffix(".exe"),
            "cwd": str(resolved_ws),
            "pid": pty_proc.pid,
        })
        forwarding = asyncio.create_task(forward())
        try:
            while True:
                raw_msg = await ws.receive_text()
                try:
                    payload = json.loads(raw_msg)
                except ValueError:
                    continue
                if payload.get("type") == "input" and isinstance(payload.get("data"), str):
                    pty_proc.write(payload["data"])
                elif payload.get("type") == "resize":
                    pty_proc.resize(
                        max(1, min(int(payload.get("cols", cols)), 1000)),
                        max(1, min(int(payload.get("rows", rows)), 1000)),
                    )
        except WebSocketDisconnect:
            pass
        finally:
            pty_proc.close()
            try:
                await asyncio.wait_for(forwarding, timeout=2.0)
            except (asyncio.TimeoutError, Exception):
                forwarding.cancel()

    # ── Static Prebuilt Next.js UI Mount ──
    dist_dir = ui_dist or find_ui_dist()
    if dist_dir and dist_dir.is_dir():
        if eval_mode:
            @app.get("/", include_in_schema=False)
            async def root_eval_redirect(request: Request):
                if "eval" not in request.query_params:
                    return RedirectResponse(url="/?eval=1", status_code=307)
                index_file = dist_dir / "index.html"
                return Response(content=index_file.read_text(encoding="utf-8"), media_type="text/html")

        app.mount("/", StaticFiles(directory=str(dist_dir), html=True), name="archon-ui")

    return app


def _probe_existing_archon_ui(port: int) -> bool:
    try:
        resp = httpx.get(f"http://127.0.0.1:{port}/status", timeout=0.6)
        return resp.status_code == 200 and (resp.json().get("runner") == "archon")
    except Exception:
        return False


def _port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.25)
        return sock.connect_ex((host, port)) == 0


def serve_ui(
    workspace: Optional[Path] = None,
    port: int = 8420,
    host: str = "127.0.0.1",
    eval_mode: bool = False,
    dev_mode: bool = False,
    open_browser: bool = True,
    echo=print,
) -> None:
    """Launch unified native Archon Web UI + API on a single port (or attach to live instance)."""
    import uvicorn

    ws = Path(workspace or os.getcwd()).resolve()
    query_suffix = "?eval=1" if eval_mode else ""

    if not dev_mode and _probe_existing_archon_ui(port):
        try:
            httpx.post(
                f"http://127.0.0.1:{port}/api/workspace/open-project",
                json={"path": str(ws)},
                timeout=3.0,
            )
        except Exception:
            pass
        target_url = f"http://{host}:{port}/{query_suffix}"
        echo(f"Archon UI already running at http://{host}:{port} — switched workspace to {ws}")
        if open_browser:
            webbrowser.open(target_url)
        return

    chosen_port = port
    while _port_in_use(host, chosen_port) and chosen_port < port + 16:
        chosen_port += 1

    dist_dir = None if dev_mode else (find_ui_dist() or _auto_build_ui_dist(echo=echo))
    app = build_unified_app(workspace=ws, eval_mode=eval_mode, ui_dist=dist_dir)

    if dev_mode:
        frontend_dir = REPO_ROOT / "copilot_ide" / "frontend"
        env = dict(os.environ)
        env["NEXT_PUBLIC_API_URL"] = f"http://{host}:{chosen_port}"
        env["NEXT_PUBLIC_ARCGEN_API_URL"] = f"http://{host}:{chosen_port}"
        env["NEXT_PUBLIC_RUNNER_URL"] = f"http://{host}:{chosen_port}"
        next_proc = subprocess.Popen(["npm", "run", "dev"], cwd=str(frontend_dir), env=env)
        target_url = f"http://localhost:3000/{query_suffix}"
        echo(f"Archon Backend on http://{host}:{chosen_port}")
        echo(f"Archon Dev UI on {target_url}")
        if open_browser:
            threading.Timer(2.0, lambda: webbrowser.open(target_url)).start()
        try:
            uvicorn.run(app, host=host, port=chosen_port, log_level="warning")
        finally:
            next_proc.terminate()
        return

    if not dist_dir:
        echo("Prebuilt static UI bundle not found; serving API + runner only. Build with: cd copilot_ide/frontend && npm run build:static")

    target_url = f"http://{host}:{chosen_port}/{query_suffix}"
    echo(f"Archon UI on http://{host}:{chosen_port}")
    echo(f"  workspace  {ws}")
    echo(f"  studio     {target_url}")
    echo("Press Ctrl+C to stop.")
    if open_browser and dist_dir:
        threading.Timer(0.6, lambda: webbrowser.open(target_url)).start()
    uvicorn.run(app, host=host, port=chosen_port, log_level="warning")
