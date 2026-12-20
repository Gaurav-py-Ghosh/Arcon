"""Embedded SQLite persistence for user accounts, sessions, and per-user Archon memory."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_DB_LOCK = threading.RLock()
_INITIALIZED_PATHS: set[str] = set()

_LOCAL_USER_ID = "local-user"
_MAX_MESSAGES_PER_THREAD = 200
_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32


def get_db_path() -> Path:
    """Resolve SQLite database path for Docker, local archon ui, or tests."""
    explicit = (os.getenv("ARCHON_DB_PATH") or "").strip()
    if explicit:
        path = Path(explicit).expanduser()
    else:
        archon_home = (os.getenv("ARCHON_HOME") or "").strip()
        if archon_home:
            path = Path(archon_home).expanduser() / "archon_memory.db"
        else:
            app_data = Path("/app/data")
            if app_data.is_dir() and os.access(app_data, os.W_OK):
                path = app_data / "archon_memory.db"
            else:
                path = Path.home() / ".archon" / "archon_memory.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path.resolve()


def _connect() -> sqlite3.Connection:
    db_path = get_db_path()
    conn = sqlite3.connect(str(db_path), timeout=5.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    default_mode = "DELETE" if os.getenv("CONTAINER_APP_NAME") else "WAL"
    journal_mode = (os.getenv("ARCHON_SQLITE_JOURNAL_MODE") or default_mode).strip().upper()
    if journal_mode not in ("DELETE", "TRUNCATE", "PERSIST", "MEMORY", "WAL", "OFF"):
        journal_mode = default_mode
    try:
        conn.execute(f"PRAGMA journal_mode={journal_mode};")
    except sqlite3.OperationalError:
        conn.execute("PRAGMA journal_mode=DELETE;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


def init_db() -> Path:
    """Idempotently initialize SQLite schema for the currently resolved database path."""
    db_path = get_db_path()
    key = str(db_path)
    with _DB_LOCK:
        if key in _INITIALIZED_PATHS and db_path.is_file():
            return db_path
        conn = _connect()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    display_name TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    last_login_at REAL
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    last_seen_at REAL NOT NULL,
                    user_agent TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS user_memory (
                    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                    last_project_path TEXT DEFAULT '',
                    last_project_name TEXT DEFAULT '',
                    last_project_kind TEXT DEFAULT 'local',
                    last_github_repo_json TEXT DEFAULT '',
                    last_studio_route TEXT DEFAULT '/ide',
                    selected_model TEXT DEFAULT '',
                    permission_mode TEXT DEFAULT 'approval',
                    editor_prefs_json TEXT DEFAULT '{}',
                    ui_prefs_json TEXT DEFAULT '{}',
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS recent_projects (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    project_key TEXT NOT NULL,
                    project_path TEXT NOT NULL,
                    project_name TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'local',
                    git_branch TEXT DEFAULT 'main',
                    github_meta_json TEXT DEFAULT '',
                    open_tabs_json TEXT DEFAULT '[]',
                    active_tab_path TEXT DEFAULT '',
                    last_opened_at REAL NOT NULL,
                    UNIQUE(user_id, project_key)
                );

                CREATE TABLE IF NOT EXISTS chat_threads (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    project_key TEXT NOT NULL,
                    title TEXT NOT NULL,
                    messages_json TEXT NOT NULL DEFAULT '[]',
                    message_count INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_chat_threads_user_proj
                    ON chat_threads(user_id, project_key, updated_at DESC);

                CREATE TABLE IF NOT EXISTS studio_snapshots (
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    studio TEXT NOT NULL,
                    snapshot_key TEXT NOT NULL DEFAULT 'latest',
                    title TEXT NOT NULL DEFAULT '',
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (user_id, studio, snapshot_key)
                );
                """
            )
            conn.commit()
            _INITIALIZED_PATHS.add(key)
        finally:
            conn.close()
    return db_path


def _ensure_ready() -> sqlite3.Connection:
    init_db()
    return _connect()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n_s, r_s, p_s, salt_hex, dk_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(dk_hex)
        computed = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n_s),
            r=int(r_s),
            p=int(p_s),
            dklen=len(expected),
        )
        return hmac.compare_digest(computed, expected)
    except Exception:
        return False


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _safe_json_loads(raw: Optional[str], default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _public_user(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "username": row["username"],
        "email": row["email"],
        "display_name": row["display_name"],
        "created_at": row["created_at"],
        "last_login_at": row["last_login_at"],
    }


def _derive_thread_title(messages: List[Dict[str, Any]]) -> str:
    for msg in messages:
        if msg.get("role") == "user":
            text = str(msg.get("content") or "").strip()
            if text:
                first_line = text.splitlines()[0].strip()
                return (first_line[:60] + "…") if len(first_line) > 60 else first_line
    return "New chat"


def _message_preview(messages: List[Dict[str, Any]]) -> str:
    for msg in reversed(messages):
        text = str(msg.get("content") or "").strip()
        if text:
            flat = " ".join(text.split())
            return (flat[:120] + "…") if len(flat) > 120 else flat
    return ""


def _ensure_memory_row(conn: sqlite3.Connection, user_id: str) -> None:
    conn.execute(
        """
        INSERT OR IGNORE INTO user_memory (user_id, updated_at)
        VALUES (?, ?)
        """,
        (user_id, time.time()),
    )


def has_any_users() -> bool:
    conn = _ensure_ready()
    try:
        row = conn.execute("SELECT 1 FROM users WHERE id != ? LIMIT 1", (_LOCAL_USER_ID,)).fetchone()
        return row is not None
    finally:
        conn.close()


def create_user(
    username: str,
    email: str,
    password: str,
    display_name: str = "",
) -> Dict[str, Any]:
    now = time.time()
    user_id = str(uuid.uuid4())
    clean_username = username.strip()
    clean_email = email.strip().lower()
    clean_display = (display_name or clean_username).strip() or clean_username
    pw_hash = hash_password(password)

    with _DB_LOCK:
        conn = _ensure_ready()
        try:
            conn.execute(
                """
                INSERT INTO users (id, username, email, display_name, password_hash, created_at, last_login_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (user_id, clean_username, clean_email, clean_display, pw_hash, now, now),
            )
            _ensure_memory_row(conn, user_id)
            conn.commit()
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return _public_user(row)
        finally:
            conn.close()


def authenticate_user(identifier: str, password: str) -> Optional[Dict[str, Any]]:
    clean = identifier.strip()
    if not clean or not password:
        return None
    with _DB_LOCK:
        conn = _ensure_ready()
        try:
            row = conn.execute(
                """
                SELECT * FROM users
                WHERE username = ? COLLATE NOCASE OR email = ? COLLATE NOCASE
                LIMIT 1
                """,
                (clean, clean),
            ).fetchone()
            if row is None or not verify_password(password, row["password_hash"]):
                return None
            now = time.time()
            conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now, row["id"]))
            _ensure_memory_row(conn, row["id"])
            conn.commit()
            refreshed = conn.execute("SELECT * FROM users WHERE id = ?", (row["id"],)).fetchone()
            return _public_user(refreshed)
        finally:
            conn.close()


def get_user_by_id(user_id: str) -> Optional[Dict[str, Any]]:
    conn = _ensure_ready()
    try:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return _public_user(row) if row is not None else None
    finally:
        conn.close()


def update_user_profile(user_id: str, display_name: str) -> Optional[Dict[str, Any]]:
    clean = display_name.strip()
    if not clean:
        return get_user_by_id(user_id)
    with _DB_LOCK:
        conn = _ensure_ready()
        try:
            conn.execute("UPDATE users SET display_name = ? WHERE id = ?", (clean, user_id))
            conn.commit()
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return _public_user(row) if row is not None else None
        finally:
            conn.close()


def change_user_password(user_id: str, current_password: str, new_password: str) -> bool:
    with _DB_LOCK:
        conn = _ensure_ready()
        try:
            row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (user_id,)).fetchone()
            if row is None or not verify_password(current_password, row["password_hash"]):
                return False
            conn.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?",
                (hash_password(new_password), user_id),
            )
            conn.commit()
            return True
        finally:
            conn.close()


def ensure_local_bypass_user() -> Dict[str, Any]:
    """Return deterministic local profile used when ARCHON_AUTH_REQUIRED=0."""
    with _DB_LOCK:
        conn = _ensure_ready()
        try:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (_LOCAL_USER_ID,)).fetchone()
            if row is None:
                now = time.time()
                pw_hash = hash_password(secrets.token_urlsafe(32))
                conn.execute(
                    """
                    INSERT OR IGNORE INTO users
                        (id, username, email, display_name, password_hash, created_at, last_login_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (_LOCAL_USER_ID, "local", "local@archon.local", "Local Developer", pw_hash, now, now),
                )
                _ensure_memory_row(conn, _LOCAL_USER_ID)
                conn.commit()
                row = conn.execute("SELECT * FROM users WHERE id = ?", (_LOCAL_USER_ID,)).fetchone()
            return _public_user(row)
        finally:
            conn.close()


def create_session(user_id: str, user_agent: str = "", ttl_days: int = 30) -> Tuple[str, float]:
    raw_token = secrets.token_urlsafe(32)
    token_hash = hash_token(raw_token)
    now = time.time()
    expires_at = now + ttl_days * 86400
    with _DB_LOCK:
        conn = _ensure_ready()
        try:
            conn.execute(
                """
                INSERT INTO sessions (token_hash, user_id, created_at, expires_at, last_seen_at, user_agent)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (token_hash, user_id, now, expires_at, now, (user_agent or "")[:256]),
            )
            conn.commit()
        finally:
            conn.close()
    return raw_token, expires_at


def get_user_for_token(raw_token: str) -> Optional[Dict[str, Any]]:
    if not raw_token or not raw_token.strip():
        return None
    t_hash = hash_token(raw_token.strip())
    now = time.time()
    with _DB_LOCK:
        conn = _ensure_ready()
        try:
            row = conn.execute(
                """
                SELECT s.expires_at, s.last_seen_at, u.*
                FROM sessions s
                JOIN users u ON u.id = s.user_id
                WHERE s.token_hash = ?
                LIMIT 1
                """,
                (t_hash,),
            ).fetchone()
            if row is None:
                return None
            if float(row["expires_at"]) < now:
                conn.execute("DELETE FROM sessions WHERE token_hash = ?", (t_hash,))
                conn.commit()
                return None
            if now - float(row["last_seen_at"]) > 60.0:
                conn.execute("UPDATE sessions SET last_seen_at = ? WHERE token_hash = ?", (now, t_hash))
                conn.commit()
            return _public_user(row)
        finally:
            conn.close()


def revoke_session(raw_token: str) -> None:
    if not raw_token or not raw_token.strip():
        return
    t_hash = hash_token(raw_token.strip())
    with _DB_LOCK:
        conn = _ensure_ready()
        try:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (t_hash,))
            conn.commit()
        finally:
            conn.close()


def revoke_all_user_sessions(user_id: str) -> None:
    with _DB_LOCK:
        conn = _ensure_ready()
        try:
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
            conn.commit()
        finally:
            conn.close()


def _serialize_memory(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "last_project_path": row["last_project_path"] or "",
        "last_project_name": row["last_project_name"] or "",
        "last_project_kind": row["last_project_kind"] or "local",
        "last_github_repo": _safe_json_loads(row["last_github_repo_json"], None),
        "last_studio_route": row["last_studio_route"] or "/ide",
        "selected_model": row["selected_model"] or "",
        "permission_mode": row["permission_mode"] or "approval",
        "editor_prefs": _safe_json_loads(row["editor_prefs_json"], {}),
        "ui_prefs": _safe_json_loads(row["ui_prefs_json"], {}),
        "updated_at": row["updated_at"],
    }


def get_user_memory(user_id: str) -> Dict[str, Any]:
    with _DB_LOCK:
        conn = _ensure_ready()
        try:
            _ensure_memory_row(conn, user_id)
            conn.commit()
            row = conn.execute("SELECT * FROM user_memory WHERE user_id = ?", (user_id,)).fetchone()
            return _serialize_memory(row)
        finally:
            conn.close()


def patch_user_memory(user_id: str, patch: Dict[str, Any]) -> Dict[str, Any]:
    allowed_scalar = {
        "last_project_path": "last_project_path",
        "last_project_name": "last_project_name",
        "last_project_kind": "last_project_kind",
        "last_studio_route": "last_studio_route",
        "selected_model": "selected_model",
        "permission_mode": "permission_mode",
    }
    allowed_json = {
        "last_github_repo": ("last_github_repo_json", ""),
        "editor_prefs": ("editor_prefs_json", "{}"),
        "ui_prefs": ("ui_prefs_json", "{}"),
    }

    with _DB_LOCK:
        conn = _ensure_ready()
        try:
            _ensure_memory_row(conn, user_id)
            assignments: List[str] = []
            params: List[Any] = []

            for field, col in allowed_scalar.items():
                if field in patch and patch[field] is not None:
                    assignments.append(f"{col} = ?")
                    params.append(str(patch[field]))

            for field, (col, empty_val) in allowed_json.items():
                if field in patch:
                    val = patch[field]
                    assignments.append(f"{col} = ?")
                    params.append(empty_val if val is None else json.dumps(val))

            if assignments:
                assignments.append("updated_at = ?")
                params.append(time.time())
                params.append(user_id)
                conn.execute(
                    f"UPDATE user_memory SET {', '.join(assignments)} WHERE user_id = ?",
                    tuple(params),
                )
                conn.commit()

            row = conn.execute("SELECT * FROM user_memory WHERE user_id = ?", (user_id,)).fetchone()
            return _serialize_memory(row)
        finally:
            conn.close()


def _serialize_project(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "project_key": row["project_key"],
        "project_path": row["project_path"],
        "project_name": row["project_name"],
        "kind": row["kind"],
        "git_branch": row["git_branch"] or "main",
        "github_meta": _safe_json_loads(row["github_meta_json"], None),
        "open_tabs": _safe_json_loads(row["open_tabs_json"], []),
        "active_tab_path": row["active_tab_path"] or "",
        "last_opened_at": row["last_opened_at"],
    }


def list_recent_projects(user_id: str, limit: int = 20) -> List[Dict[str, Any]]:
    capped = max(1, min(int(limit), 100))
    conn = _ensure_ready()
    try:
        rows = conn.execute(
            """
            SELECT * FROM recent_projects
            WHERE user_id = ?
            ORDER BY last_opened_at DESC
            LIMIT ?
            """,
            (user_id, capped),
        ).fetchall()
        return [_serialize_project(r) for r in rows]
    finally:
        conn.close()


def upsert_recent_project(
    user_id: str,
    *,
    project_key: str,
    project_path: str,
    project_name: str,
    kind: str = "local",
    git_branch: str = "main",
    github_meta: Optional[Dict[str, Any]] = None,
    open_tabs: Optional[List[str]] = None,
    active_tab_path: Optional[str] = None,
    set_as_last: bool = True,
) -> Dict[str, Any]:
    now = time.time()
    clean_key = project_key.strip()
    clean_path = project_path.strip()
    clean_name = (project_name or Path(clean_path).name or clean_key).strip()
    clean_kind = kind if kind in ("local", "github", "uploaded") else "local"
    clean_branch = (git_branch or "main").strip()

    with _DB_LOCK:
        conn = _ensure_ready()
        try:
            _ensure_memory_row(conn, user_id)
            existing = conn.execute(
                """
                SELECT * FROM recent_projects
                WHERE user_id = ? AND project_key = ?
                """,
                (user_id, clean_key),
            ).fetchone()

            if existing is None:
                tabs_json = json.dumps(open_tabs if open_tabs is not None else [])
                active_tab = active_tab_path or ""
                gh_json = json.dumps(github_meta) if github_meta is not None else ""
                conn.execute(
                    """
                    INSERT INTO recent_projects (
                        user_id, project_key, project_path, project_name, kind,
                        git_branch, github_meta_json, open_tabs_json, active_tab_path, last_opened_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        user_id,
                        clean_key,
                        clean_path,
                        clean_name,
                        clean_kind,
                        clean_branch,
                        gh_json,
                        tabs_json,
                        active_tab,
                        now,
                    ),
                )
            else:
                tabs_json = json.dumps(open_tabs) if open_tabs is not None else existing["open_tabs_json"]
                active_tab = active_tab_path if active_tab_path is not None else existing["active_tab_path"]
                gh_json = json.dumps(github_meta) if github_meta is not None else existing["github_meta_json"]
                conn.execute(
                    """
                    UPDATE recent_projects
                    SET project_path = ?, project_name = ?, kind = ?, git_branch = ?,
                        github_meta_json = ?, open_tabs_json = ?, active_tab_path = ?, last_opened_at = ?
                    WHERE user_id = ? AND project_key = ?
                    """,
                    (
                        clean_path or existing["project_path"],
                        clean_name or existing["project_name"],
                        clean_kind,
                        clean_branch,
                        gh_json,
                        tabs_json,
                        active_tab,
                        now,
                        user_id,
                        clean_key,
                    ),
                )

            if set_as_last:
                gh_mem = json.dumps(github_meta) if github_meta is not None else ("" if clean_kind != "github" else existing["github_meta_json"] if existing else "")
                conn.execute(
                    """
                    UPDATE user_memory
                    SET last_project_path = ?, last_project_name = ?, last_project_kind = ?,
                        last_github_repo_json = ?, updated_at = ?
                    WHERE user_id = ?
                    """,
                    (clean_path, clean_name, clean_kind, gh_mem, now, user_id),
                )

            conn.commit()
            row = conn.execute(
                "SELECT * FROM recent_projects WHERE user_id = ? AND project_key = ?",
                (user_id, clean_key),
            ).fetchone()
            return _serialize_project(row)
        finally:
            conn.close()


def update_project_tabs(
    user_id: str,
    project_key: str,
    open_tabs: List[str],
    active_tab_path: str = "",
) -> Optional[Dict[str, Any]]:
    clean_key = project_key.strip()
    dedup_tabs = [t for t in dict.fromkeys(str(p).strip() for p in open_tabs) if t]
    with _DB_LOCK:
        conn = _ensure_ready()
        try:
            existing = conn.execute(
                "SELECT * FROM recent_projects WHERE user_id = ? AND project_key = ?",
                (user_id, clean_key),
            ).fetchone()
            if existing is None:
                return None
            conn.execute(
                """
                UPDATE recent_projects
                SET open_tabs_json = ?, active_tab_path = ?
                WHERE user_id = ? AND project_key = ?
                """,
                (json.dumps(dedup_tabs), active_tab_path or "", user_id, clean_key),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM recent_projects WHERE user_id = ? AND project_key = ?",
                (user_id, clean_key),
            ).fetchone()
            return _serialize_project(row)
        finally:
            conn.close()


def delete_recent_project(user_id: str, project_key: str) -> bool:
    with _DB_LOCK:
        conn = _ensure_ready()
        try:
            cur = conn.execute(
                "DELETE FROM recent_projects WHERE user_id = ? AND project_key = ?",
                (user_id, project_key.strip()),
            )
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


def list_chat_threads(
    user_id: str,
    project_key: Optional[str] = None,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    capped = max(1, min(int(limit), 200))
    conn = _ensure_ready()
    try:
        if project_key is not None and project_key.strip():
            rows = conn.execute(
                """
                SELECT id, project_key, title, messages_json, message_count, created_at, updated_at
                FROM chat_threads
                WHERE user_id = ? AND project_key = ?
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (user_id, project_key.strip(), capped),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id, project_key, title, messages_json, message_count, created_at, updated_at
                FROM chat_threads
                WHERE user_id = ?
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (user_id, capped),
            ).fetchall()

        results: List[Dict[str, Any]] = []
        for row in rows:
            msgs = _safe_json_loads(row["messages_json"], [])
            if not isinstance(msgs, list):
                msgs = []
            results.append({
                "id": row["id"],
                "project_key": row["project_key"],
                "title": row["title"],
                "message_count": row["message_count"],
                "preview": _message_preview(msgs),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            })
        return results
    finally:
        conn.close()


def get_chat_thread(user_id: str, thread_id: str) -> Optional[Dict[str, Any]]:
    conn = _ensure_ready()
    try:
        row = conn.execute(
            """
            SELECT id, project_key, title, messages_json, message_count, created_at, updated_at
            FROM chat_threads
            WHERE user_id = ? AND id = ?
            LIMIT 1
            """,
            (user_id, thread_id.strip()),
        ).fetchone()
        if row is None:
            return None
        msgs = _safe_json_loads(row["messages_json"], [])
        if not isinstance(msgs, list):
            msgs = []
        return {
            "id": row["id"],
            "project_key": row["project_key"],
            "title": row["title"],
            "messages": msgs,
            "message_count": row["message_count"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
    finally:
        conn.close()


def upsert_chat_thread(
    user_id: str,
    thread_id: str,
    *,
    project_key: str,
    messages: List[Dict[str, Any]],
    title: str = "",
) -> Dict[str, Any]:
    clean_id = thread_id.strip() or str(uuid.uuid4())
    clean_proj = project_key.strip()
    trimmed = [m for m in messages if isinstance(m, dict)][-_MAX_MESSAGES_PER_THREAD:]
    derived_title = (title or "").strip() or _derive_thread_title(trimmed)
    now = time.time()

    with _DB_LOCK:
        conn = _ensure_ready()
        try:
            owner_row = conn.execute(
                "SELECT user_id, created_at FROM chat_threads WHERE id = ?",
                (clean_id,),
            ).fetchone()
            if owner_row is not None and owner_row["user_id"] != user_id:
                raise PermissionError("Chat thread belongs to another user")

            if owner_row is None:
                conn.execute(
                    """
                    INSERT INTO chat_threads
                        (id, user_id, project_key, title, messages_json, message_count, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        clean_id,
                        user_id,
                        clean_proj,
                        derived_title,
                        json.dumps(trimmed),
                        len(trimmed),
                        now,
                        now,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE chat_threads
                    SET project_key = ?, title = ?, messages_json = ?, message_count = ?, updated_at = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (
                        clean_proj,
                        derived_title,
                        json.dumps(trimmed),
                        len(trimmed),
                        now,
                        clean_id,
                        user_id,
                    ),
                )
            conn.commit()
            return get_chat_thread(user_id, clean_id) or {}
        finally:
            conn.close()


def delete_chat_thread(user_id: str, thread_id: str) -> bool:
    with _DB_LOCK:
        conn = _ensure_ready()
        try:
            cur = conn.execute(
                "DELETE FROM chat_threads WHERE user_id = ? AND id = ?",
                (user_id, thread_id.strip()),
            )
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


def _serialize_snapshot(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "studio": row["studio"],
        "snapshot_key": row["snapshot_key"],
        "title": row["title"] or "",
        "payload": _safe_json_loads(row["payload_json"], {}),
        "updated_at": row["updated_at"],
    }


def get_studio_snapshot(user_id: str, studio: str, snapshot_key: str = "latest") -> Optional[Dict[str, Any]]:
    conn = _ensure_ready()
    try:
        row = conn.execute(
            """
            SELECT * FROM studio_snapshots
            WHERE user_id = ? AND studio = ? AND snapshot_key = ?
            LIMIT 1
            """,
            (user_id, studio, snapshot_key),
        ).fetchone()
        return _serialize_snapshot(row) if row is not None else None
    finally:
        conn.close()


def list_studio_snapshots(user_id: str, studio: str, limit: int = 20) -> List[Dict[str, Any]]:
    capped = max(1, min(int(limit), 100))
    conn = _ensure_ready()
    try:
        rows = conn.execute(
            """
            SELECT * FROM studio_snapshots
            WHERE user_id = ? AND studio = ?
            ORDER BY updated_at DESC
            LIMIT ?
            """,
            (user_id, studio, capped),
        ).fetchall()
        return [_serialize_snapshot(r) for r in rows]
    finally:
        conn.close()


def save_studio_snapshot(
    user_id: str,
    studio: str,
    payload: Dict[str, Any],
    snapshot_key: str = "latest",
    title: str = "",
) -> Dict[str, Any]:
    now = time.time()
    clean_key = (snapshot_key or "latest").strip() or "latest"
    clean_title = (title or "").strip()
    with _DB_LOCK:
        conn = _ensure_ready()
        try:
            conn.execute(
                """
                INSERT INTO studio_snapshots (user_id, studio, snapshot_key, title, payload_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, studio, snapshot_key) DO UPDATE SET
                    title = excluded.title,
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                (user_id, studio, clean_key, clean_title, json.dumps(payload), now),
            )
            conn.commit()
            row = conn.execute(
                """
                SELECT * FROM studio_snapshots
                WHERE user_id = ? AND studio = ? AND snapshot_key = ?
                """,
                (user_id, studio, clean_key),
            ).fetchone()
            return _serialize_snapshot(row)
        finally:
            conn.close()


def delete_studio_snapshot(user_id: str, studio: str, snapshot_key: str) -> bool:
    with _DB_LOCK:
        conn = _ensure_ready()
        try:
            cur = conn.execute(
                """
                DELETE FROM studio_snapshots
                WHERE user_id = ? AND studio = ? AND snapshot_key = ?
                """,
                (user_id, studio, snapshot_key.strip()),
            )
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


def get_memory_summary(user_id: str) -> Dict[str, Any]:
    conn = _ensure_ready()
    try:
        thread_count = conn.execute(
            "SELECT COUNT(*) AS c FROM chat_threads WHERE user_id = ?",
            (user_id,),
        ).fetchone()["c"]
        recent_count = conn.execute(
            "SELECT COUNT(*) AS c FROM recent_projects WHERE user_id = ?",
            (user_id,),
        ).fetchone()["c"]
        snapshot_count = conn.execute(
            "SELECT COUNT(*) AS c FROM studio_snapshots WHERE user_id = ?",
            (user_id,),
        ).fetchone()["c"]
        mem_row = conn.execute(
            "SELECT last_project_name, updated_at FROM user_memory WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        return {
            "thread_count": int(thread_count),
            "recent_projects_count": int(recent_count),
            "studio_snapshots_count": int(snapshot_count),
            "last_project_name": (mem_row["last_project_name"] if mem_row else "") or "",
            "updated_at": float(mem_row["updated_at"]) if mem_row else 0.0,
        }
    finally:
        conn.close()


def clear_user_memory(user_id: str) -> Dict[str, Any]:
    now = time.time()
    with _DB_LOCK:
        conn = _ensure_ready()
        try:
            conn.execute("DELETE FROM chat_threads WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM recent_projects WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM studio_snapshots WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM user_memory WHERE user_id = ?", (user_id,))
            conn.execute(
                "INSERT INTO user_memory (user_id, updated_at) VALUES (?, ?)",
                (user_id, now),
            )
            conn.commit()
        finally:
            conn.close()
    return {
        "memory": get_user_memory(user_id),
        "recent_projects": [],
        "summary": get_memory_summary(user_id),
    }
