"""Session record persistence for Conformance Studio and IDE."""

import json
import time
from pathlib import Path
from typing import Dict, Any, Optional

_pkg_root = Path(__file__).resolve().parent.parent.parent
if Path("/workspace/services").exists():
    SESSIONS_DIR = Path("/workspace/conformance_sessions")
elif (_pkg_root / "copilot_ide").exists():
    SESSIONS_DIR = _pkg_root / "copilot_ide" / "conformance_sessions"
else:
    SESSIONS_DIR = _pkg_root / "conformance_sessions"


_FALLBACK_SESSIONS_DIR = Path.home() / ".archon" / "conformance_sessions"


def _write_session_record(latest_file: Path, record: Dict[str, Any]) -> None:
    latest_file.parent.mkdir(parents=True, exist_ok=True)
    with open(latest_file, "w", encoding="utf-8") as f:
        json.dump(record, f, indent=2)


def save_session(data: Dict[str, Any]) -> str:
    """Saves the audit session to disk so a service restart doesn't lose it."""
    session_id = f"session_{int(time.time())}"
    record = {
        "sessionId": session_id,
        "savedAt": time.time(),
        **data
    }
    try:
        _write_session_record(SESSIONS_DIR / "latest.json", record)
        return session_id
    except (PermissionError, OSError):
        try:
            _write_session_record(_FALLBACK_SESSIONS_DIR / "latest.json", record)
            return session_id
        except Exception as e:
            print(f"Warning: Failed to save conformance session: {e}")
            return ""
    except Exception as e:
        print(f"Warning: Failed to save conformance session: {e}")
        return ""


def load_latest_session() -> Optional[Dict[str, Any]]:
    """Loads the most recent audit session from disk."""
    candidates = [
        p for p in (SESSIONS_DIR / "latest.json", _FALLBACK_SESSIONS_DIR / "latest.json")
        if p.exists()
    ]
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for latest_file in candidates:
        try:
            with open(latest_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            continue
    return None
