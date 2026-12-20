"""Authentication routes: register, login, logout, session check, and profile management."""

from __future__ import annotations

import re
import sqlite3
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..services.auth_deps import extract_bearer_token, is_auth_required, require_user
from ..services.memory_db import (
    authenticate_user,
    change_user_password,
    create_session,
    create_user,
    ensure_local_bypass_user,
    get_user_for_token,
    has_any_users,
    revoke_session,
    update_user_profile,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])

_USERNAME_RE = re.compile(r"^[a-zA-Z0-9._-]{3,32}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class RegisterRequest(BaseModel):
    username: str
    email: str
    password: str
    display_name: Optional[str] = ""


class LoginRequest(BaseModel):
    identifier: str
    password: str


class ProfileUpdateRequest(BaseModel):
    display_name: Optional[str] = None
    current_password: Optional[str] = None
    new_password: Optional[str] = None


@router.get("/status")
def auth_status():
    return {
        "auth_required": is_auth_required(),
        "has_users": has_any_users(),
    }


@router.post("/register")
def register(req: RegisterRequest, request: Request):
    username = (req.username or "").strip()
    email = (req.email or "").strip().lower()
    password = req.password or ""
    display_name = (req.display_name or "").strip()

    if not _USERNAME_RE.match(username):
        raise HTTPException(
            status_code=400,
            detail="Username must be 3-32 characters (letters, numbers, '.', '_', '-').",
        )
    if not _EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="Enter a valid email address.")
    if len(password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters.")

    try:
        user = create_user(username=username, email=email, password=password, display_name=display_name)
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="Username or email is already registered.")

    token, expires_at = create_session(user["id"], user_agent=request.headers.get("user-agent", ""))
    return {
        "token": token,
        "expires_at": expires_at,
        "user": user,
        "auth_required": is_auth_required(),
    }


@router.post("/login")
def login(req: LoginRequest, request: Request):
    user = authenticate_user(req.identifier or "", req.password or "")
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid username/email or password.")
    token, expires_at = create_session(user["id"], user_agent=request.headers.get("user-agent", ""))
    return {
        "token": token,
        "expires_at": expires_at,
        "user": user,
        "auth_required": is_auth_required(),
    }


@router.get("/me")
def get_me(request: Request):
    required = is_auth_required()
    token = extract_bearer_token(request)
    if token:
        user = get_user_for_token(token)
        if user is not None:
            return {
                "authenticated": True,
                "auth_required": required,
                "bypass": False,
                "user": user,
            }
    if not required:
        return {
            "authenticated": True,
            "auth_required": False,
            "bypass": True,
            "user": ensure_local_bypass_user(),
        }
    return {
        "authenticated": False,
        "auth_required": True,
        "bypass": False,
        "user": None,
    }


@router.post("/logout")
def logout(request: Request):
    token = extract_bearer_token(request)
    if token:
        revoke_session(token)
    return {"status": "logged_out"}


@router.put("/profile")
def update_profile(req: ProfileUpdateRequest, user: dict = Depends(require_user)):
    updated = user
    if req.display_name is not None and req.display_name.strip():
        res = update_user_profile(user["id"], req.display_name.strip())
        if res is not None:
            updated = res

    if req.new_password is not None and req.new_password != "":
        if len(req.new_password) < 6:
            raise HTTPException(status_code=400, detail="New password must be at least 6 characters.")
        if not req.current_password:
            raise HTTPException(status_code=400, detail="Current password is required to change password.")
        if not change_user_password(user["id"], req.current_password, req.new_password):
            raise HTTPException(status_code=401, detail="Current password is incorrect.")

    return {"user": updated}
