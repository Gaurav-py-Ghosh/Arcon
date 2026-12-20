"""Pure ASGI authentication guard middleware and FastAPI dependencies."""

from __future__ import annotations

import json
import os
from http.cookies import SimpleCookie
from typing import Any, Dict, Iterable, Mapping, Optional, Tuple

from fastapi import HTTPException, Request

from .memory_db import ensure_local_bypass_user, get_user_for_token

_PUBLIC_API_PREFIXES: Tuple[str, ...] = (
    "/api/auth",
    "/api/ci/approvals",
    "/api/health",
)


def is_auth_required() -> bool:
    """Require login only on the online/hosted platform unless explicitly overridden."""
    explicit = os.getenv("ARCHON_AUTH_REQUIRED")
    if explicit is not None and explicit.strip() != "":
        return explicit.strip().lower() not in ("0", "false", "no", "off")
    if os.getenv("CONTAINER_APP_NAME") or os.getenv("CONTAINER_APP_ENV_DNS_SUFFIX"):
        return True
    online = (os.getenv("ARCHON_ONLINE_MODE") or "").strip().lower()
    return online in ("1", "true", "yes", "on")


def _extract_token_from_mapping(headers: Mapping[str, str]) -> Optional[str]:
    auth = headers.get("authorization", "").strip()
    if auth.lower().startswith("bearer "):
        tok = auth[7:].strip()
        if tok:
            return tok

    x_tok = headers.get("x-archon-token", "").strip()
    if x_tok:
        return x_tok

    raw_cookie = headers.get("cookie", "")
    if raw_cookie:
        try:
            jar = SimpleCookie()
            jar.load(raw_cookie)
            morsel = jar.get("archon_session")
            if morsel and morsel.value.strip():
                return morsel.value.strip()
        except Exception:
            pass
    return None


def extract_bearer_token(request_or_headers: Any) -> Optional[str]:
    """Extract auth token from a FastAPI Request, Starlette Headers, dict, or raw ASGI header list."""
    if hasattr(request_or_headers, "headers"):
        hdrs = request_or_headers.headers
    else:
        hdrs = request_or_headers

    if isinstance(hdrs, Mapping):
        lowered = {str(k).lower(): str(v) for k, v in hdrs.items()}
        return _extract_token_from_mapping(lowered)

    if isinstance(hdrs, Iterable):
        lowered = {}
        for k, v in hdrs:
            key = k.decode("latin-1").lower() if isinstance(k, (bytes, bytearray)) else str(k).lower()
            val = v.decode("latin-1") if isinstance(v, (bytes, bytearray)) else str(v)
            lowered[key] = val
        return _extract_token_from_mapping(lowered)

    return None


def resolve_user_from_token(token: Optional[str]) -> Optional[Dict[str, Any]]:
    if token:
        user = get_user_for_token(token)
        if user is not None:
            return user
    if not is_auth_required():
        return ensure_local_bypass_user()
    return None


def require_user(request: Request) -> Dict[str, Any]:
    """FastAPI dependency returning the authenticated user or raising 401."""
    user = getattr(request.state, "user", None)
    if user is not None:
        return user
    resolved = resolve_user_from_token(extract_bearer_token(request))
    if resolved is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    request.state.user = resolved
    return resolved


def _is_public_api_path(path: str) -> bool:
    for prefix in _PUBLIC_API_PREFIXES:
        if path == prefix or path.startswith(prefix + "/"):
            return True
    return False


class AuthGuardMiddleware:
    """Pure ASGI auth gate that avoids buffering SSE StreamingResponse payloads."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        if scope.get("method", "").upper() == "OPTIONS":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "") or ""
        if not path.startswith("/api/"):
            await self.app(scope, receive, send)
            return

        token = extract_bearer_token(scope.get("headers", []))
        user = resolve_user_from_token(token)
        scope.setdefault("state", {})["user"] = user

        if _is_public_api_path(path):
            await self.app(scope, receive, send)
            return

        if user is None and is_auth_required():
            body = json.dumps({"detail": "Authentication required"}).encode("utf-8")
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode("ascii")),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return

        await self.app(scope, receive, send)
