"""Unified Archon platform configuration (~/.archon/config.toml), SecretStore, and workspace session sync."""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, Field

try:
    import tomllib  # Python 3.11+
except ImportError:  # pragma: no cover - Python 3.10 fallback
    import tomli as tomllib  # type: ignore[no-redef]


KEYRING_SERVICE = "archon"
DEFAULT_OMNIKEY_URL = "https://omnikey-ai-unified-key-manager.onrender.com/v1beta"
DEFAULT_OPENROUTER_URL = "https://openrouter.ai/api/v1"
ALL_CLOUD_PROVIDERS: Tuple[str, ...] = (
    "openai",
    "anthropic",
    "gemini",
    "groq",
    "omnikey",
    "openrouter",
    "nvidia",
    "freellmapi",
)

ENV_KEY_MAP: Dict[str, Tuple[str, ...]] = {
    "openai": ("OPENAI_API_KEY",),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "gemini": ("GOOGLE_API_KEY", "GEMINI_API_KEY"),
    "groq": ("GROQ_API_KEY", "GROQ_API_KEY_2", "groq"),
    "omnikey": ("OMNIKEY_API_KEY", "omnikey"),
    "openrouter": ("OPENROUTER_API_KEY",),
    "nvidia": ("NVIDIA_API_KEY",),
    "freellmapi": ("FREELLMAPI_API_KEY",),
    "discord_bot_token": ("DISCORD_BOT_TOKEN",),
    "discord_webhook_url": ("DISCORD_WEBHOOK_URL",),
    "ci_secret": ("ARCHON_CI_SECRET",),
}


def archon_home() -> Path:
    """Return global Archon configuration directory (~/.archon or $ARCHON_HOME)."""
    override = (os.environ.get("ARCHON_HOME") or "").strip()
    return Path(override).expanduser() if override else (Path.home() / ".archon")


def _default_ollama_url() -> str:
    url_file = Path("/tmp/ollama_url.txt")
    if url_file.is_file():
        try:
            val = url_file.read_text(encoding="utf-8").strip()
            if val.startswith("http"):
                return val.rstrip("/")
        except OSError:
            pass
    return (os.getenv("OLLAMA_URL") or os.getenv("OLLAMA_HOST") or "http://127.0.0.1:11434").strip().rstrip("/")


def normalize_runtime_url(url: str, default_path: str = "") -> str:
    """Normalize endpoint URLs and translate loopback hosts only when inside a Docker container."""
    cleaned = (url or "").strip().rstrip("/")
    if not cleaned:
        return ""
    parsed = urlsplit(cleaned if "://" in cleaned else f"http://{cleaned}")
    host = parsed.hostname or ""
    in_docker = Path("/.dockerenv").exists()
    if in_docker and host in ("localhost", "127.0.0.1"):
        port_part = f":{parsed.port}" if parsed.port else ""
        netloc = f"host.docker.internal{port_part}"
    else:
        netloc = parsed.netloc
    path = parsed.path.rstrip("/") or default_path
    return urlunsplit((parsed.scheme or "http", netloc, path, "", "")).rstrip("/")


def _mask_secret(val: str) -> str:
    clean = (val or "").strip()
    if not clean:
        return ""
    if len(clean) > 10:
        return clean[:6] + "..." + clean[-4:]
    return "***"


class SecretStore:
    """Stores LLM API keys in OS keyring (with owner-only credentials.json fallback)."""

    def __init__(self, home: Optional[Path] = None, use_keyring: Optional[bool] = None):
        self.home = Path(home).expanduser() if home is not None else archon_home()
        self._explicit_home = home is not None or bool((os.environ.get("ARCHON_HOME") or "").strip())
        enable_keyring = (not self._explicit_home) if use_keyring is None else bool(use_keyring)
        self._keyring = None
        if enable_keyring:
            try:
                import keyring

                keyring.get_password(KEYRING_SERVICE, "llm:__probe__")
                self._keyring = keyring
            except Exception:
                self._keyring = None

    @property
    def credentials_file(self) -> Path:
        return self.home / "credentials.json"

    @property
    def backend(self) -> str:
        return "OS keychain" if self._keyring else str(self.credentials_file)

    @staticmethod
    def _account_name(provider: str) -> str:
        return f"llm:{provider.strip().lower()}"

    @staticmethod
    def _read_json(path: Path) -> Dict[str, Any]:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _write_private_json(path: Path, data: Dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    def _legacy_files(self) -> Tuple[Path, ...]:
        if self._explicit_home:
            return ()
        return (
            Path("/app/data/api_keys.json"),
            Path.home() / ".archon_api_keys.json",
        )

    def get_key(self, provider: str) -> Tuple[str, str]:
        """Return `(api_key, source)` where source is keyring | credentials | legacy | env | ''."""
        p = provider.strip().lower()
        if self._keyring is not None:
            try:
                val = self._keyring.get_password(KEYRING_SERVICE, self._account_name(p))
                if val and val.strip():
                    return val.strip(), "keyring"
            except Exception:
                pass

        creds = self._read_json(self.credentials_file)
        llm_keys = creds.get("llm") if isinstance(creds.get("llm"), dict) else {}
        stored = str(llm_keys.get(p) or creds.get(p) or "").strip()
        if stored:
            return stored, "credentials"

        for legacy in self._legacy_files():
            if legacy.is_file():
                val = str(self._read_json(legacy).get(p) or "").strip()
                if val:
                    return val, "legacy"

        for env_name in ENV_KEY_MAP.get(p, ()):
            val = (os.getenv(env_name) or "").strip()
            if val:
                return val, "env"

        return "", ""

    def set_key(self, provider: str, api_key: str) -> None:
        p = provider.strip().lower()
        clean = (api_key or "").strip()
        if not clean:
            self.clear_key(p)
            return

        if self._keyring is not None:
            try:
                self._keyring.set_password(KEYRING_SERVICE, self._account_name(p), clean)
            except Exception:
                self._keyring = None

        if self._keyring is None:
            creds = self._read_json(self.credentials_file)
            llm_keys = creds.get("llm") if isinstance(creds.get("llm"), dict) else {}
            llm_keys[p] = clean
            creds["llm"] = llm_keys
            self._write_private_json(self.credentials_file, creds)

        for legacy in self._legacy_files():
            if legacy.parent.exists() or legacy == Path.home() / ".archon_api_keys.json":
                try:
                    data = self._read_json(legacy)
                    data[p] = clean
                    self._write_private_json(legacy, data)
                except OSError:
                    pass

    def clear_key(self, provider: str) -> None:
        p = provider.strip().lower()
        if self._keyring is not None:
            try:
                self._keyring.delete_password(KEYRING_SERVICE, self._account_name(p))
            except Exception:
                pass

        if self.credentials_file.is_file():
            creds = self._read_json(self.credentials_file)
            llm_keys = creds.get("llm") if isinstance(creds.get("llm"), dict) else {}
            changed = False
            if p in llm_keys:
                llm_keys.pop(p, None)
                creds["llm"] = llm_keys
                changed = True
            if p in creds:
                creds.pop(p, None)
                changed = True
            if changed:
                self._write_private_json(self.credentials_file, creds)

        for legacy in self._legacy_files():
            if legacy.is_file():
                try:
                    data = self._read_json(legacy)
                    if p in data:
                        data.pop(p, None)
                        self._write_private_json(legacy, data)
                except OSError:
                    pass

    def status_map(self, providers: Tuple[str, ...] = ALL_CLOUD_PROVIDERS) -> Dict[str, Dict[str, Any]]:
        out: Dict[str, Dict[str, Any]] = {}
        for p in providers:
            key, source = self.get_key(p)
            out[p] = {
                "configured": bool(key),
                "masked_key": _mask_secret(key),
                "source": source,
            }
        return out


class LocalEndpointConfig(BaseModel):
    """Configuration for a local or self-hosted model endpoint (Ollama, LM Studio, vLLM, llama.cpp)."""

    name: str
    kind: Literal["ollama", "openai_compat"] = "openai_compat"
    base_url: str
    default_model: str = ""
    enabled: bool = True


def _default_local_endpoints() -> Dict[str, LocalEndpointConfig]:
    return {
        "ollama": LocalEndpointConfig(
            name="ollama",
            kind="ollama",
            base_url=_default_ollama_url(),
            default_model=os.getenv("DEFAULT_MODEL", "gemma3:4b"),
            enabled=True,
        ),
        "lmstudio": LocalEndpointConfig(
            name="lmstudio",
            kind="openai_compat",
            base_url="http://127.0.0.1:1234/v1",
            default_model="",
            enabled=True,
        ),
    }


def _default_provider_urls() -> Dict[str, str]:
    raw_ok = (os.getenv("OMNIKEY_BASE_URL") or "").strip()
    raw_fl = (os.getenv("FREELLMAPI_BASE_URL") or "").strip()
    raw_or = (os.getenv("OPENROUTER_BASE_URL") or "").strip()
    return {
        "omnikey": normalize_runtime_url(raw_ok, "/v1beta") if raw_ok else DEFAULT_OMNIKEY_URL,
        "freellmapi": normalize_runtime_url(raw_fl, "/v1") if raw_fl else normalize_runtime_url("http://127.0.0.1:31415/v1", "/v1"),
        "openrouter": normalize_runtime_url(raw_or, "/api/v1") if raw_or else DEFAULT_OPENROUTER_URL,
    }


class DiscordIntegrationConfig(BaseModel):
    """Non-secret Discord bot, invite, channel, and Gateway bridge settings stored in config.toml."""

    application_id: str = ""
    public_key: str = ""
    guild_id: str = ""
    channel_id: str = ""
    approver_ids: str = ""
    interactions_base_url: str = ""
    gateway_bridge_enabled: bool = False


class PlatformConfig(BaseModel):
    """Unified Archon platform settings stored in ~/.archon/config.toml (+ optional workspace override)."""

    active_model: str = "auto"
    roles: Dict[str, str] = Field(default_factory=lambda: {"coder": "", "architect": "", "classifier": ""})
    permission_mode: Literal["approval", "auto_edit", "full_auto"] = "approval"
    ui_port: int = 8420
    eval_mode: bool = False
    provider_urls: Dict[str, str] = Field(default_factory=_default_provider_urls)
    provider_models: Dict[str, str] = Field(default_factory=dict)
    local_endpoints: Dict[str, LocalEndpointConfig] = Field(default_factory=_default_local_endpoints)
    discord: DiscordIntegrationConfig = Field(default_factory=DiscordIntegrationConfig)


def global_config_path(home: Optional[Path] = None) -> Path:
    root = Path(home).expanduser() if home is not None else archon_home()
    return root / "config.toml"


def project_config_path(workspace: Path) -> Path:
    return Path(workspace).resolve() / ".archon" / "config.toml"


def _deep_merge_config_dicts(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _deep_merge_config_dicts(merged[k], v)
        else:
            merged[k] = v
    return merged


def _toml_value(val: Any) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        return repr(val)
    if isinstance(val, list):
        return "[" + ", ".join(_toml_value(item) for item in val) + "]"
    return json.dumps(str(val))


def dump_toml(data: Dict[str, Any]) -> str:
    """Serialize nested PlatformConfig dict to readable TOML."""
    lines: List[str] = []
    scalar_keys = [k for k, v in data.items() if not isinstance(v, dict)]
    for k in scalar_keys:
        lines.append(f"{k} = {_toml_value(data[k])}")

    for k, v in data.items():
        if not isinstance(v, dict):
            continue
        if k == "local_endpoints":
            for ep_name, ep_val in v.items():
                if not isinstance(ep_val, dict):
                    continue
                lines.append("")
                lines.append(f"[local_endpoints.{ep_name}]")
                for sub_k, sub_v in ep_val.items():
                    lines.append(f"{sub_k} = {_toml_value(sub_v)}")
        else:
            lines.append("")
            lines.append(f"[{k}]")
            for sub_k, sub_v in v.items():
                lines.append(f"{sub_k} = {_toml_value(sub_v)}")

    return "\n".join(lines).strip() + "\n"


def load_platform_config(workspace: Optional[Path] = None, home: Optional[Path] = None) -> PlatformConfig:
    """Load global ~/.archon/config.toml merged with optional <workspace>/.archon/config.toml."""
    base_data = PlatformConfig().model_dump(mode="python")

    g_path = global_config_path(home)
    if g_path.is_file():
        try:
            loaded = tomllib.loads(g_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                base_data = _deep_merge_config_dicts(base_data, loaded)
        except Exception:
            pass

    if workspace is not None:
        p_path = project_config_path(workspace)
        if p_path.is_file():
            try:
                loaded_proj = tomllib.loads(p_path.read_text(encoding="utf-8"))
                if isinstance(loaded_proj, dict):
                    base_data = _deep_merge_config_dicts(base_data, loaded_proj)
            except Exception:
                pass

    endpoints: Dict[str, LocalEndpointConfig] = {}
    for ep_name, ep_raw in (base_data.get("local_endpoints") or {}).items():
        if isinstance(ep_raw, LocalEndpointConfig):
            endpoints[ep_name] = ep_raw
        elif isinstance(ep_raw, dict):
            ep_dict = dict(ep_raw)
            ep_dict.setdefault("name", ep_name)
            endpoints[ep_name] = LocalEndpointConfig(**ep_dict)
    base_data["local_endpoints"] = endpoints
    raw_discord = base_data.get("discord")
    if isinstance(raw_discord, DiscordIntegrationConfig):
        base_data["discord"] = raw_discord
    elif isinstance(raw_discord, dict):
        base_data["discord"] = DiscordIntegrationConfig(**raw_discord)
    else:
        base_data["discord"] = DiscordIntegrationConfig()
    return PlatformConfig(**base_data)


def save_platform_config(
    cfg: PlatformConfig,
    project_workspace: Optional[Path] = None,
    home: Optional[Path] = None,
) -> Path:
    """Atomically write TOML config globally (~/.archon/config.toml) or per-project (<ws>/.archon/config.toml)."""
    target = project_config_path(project_workspace) if project_workspace is not None else global_config_path(home)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".toml.tmp")
    tmp.write_text(dump_toml(cfg.model_dump(mode="python")), encoding="utf-8")
    os.replace(tmp, target)
    return target


class WorkspaceSession(BaseModel):
    """Cross-surface session state stored at <workspace>/.archon/session.json."""

    workspace_path: str = ""
    blueprint: str = "clean"
    active_model: str = ""
    permission_mode: Literal["approval", "auto_edit", "full_auto"] = "approval"
    chat_history: List[Dict[str, Any]] = Field(default_factory=list)
    updated_at: float = 0.0


def session_file_path(workspace: Path) -> Path:
    return Path(workspace).resolve() / ".archon" / "session.json"


def _fallback_session_path(resolved: Path) -> Path:
    digest = hashlib.sha1(str(resolved).encode("utf-8")).hexdigest()[:16]
    return Path.home() / ".archon" / "sessions" / f"{digest}.json"


def _atomic_write_json_text(target: Path, text: str) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, target)
    return target


def load_workspace_session(workspace: Path) -> WorkspaceSession:
    resolved = Path(workspace).resolve()
    candidates = [p for p in (session_file_path(resolved), _fallback_session_path(resolved)) if p.is_file()]
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for path in candidates:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("workspace_path", str(resolved))
                return WorkspaceSession(**data)
        except Exception:
            pass
    default_bp = "archon" if (resolved / "conformance" / "fixtures" / "archon_architecture.json").is_file() else "clean"
    return WorkspaceSession(workspace_path=str(resolved), blueprint=default_bp)


def save_workspace_session(workspace: Path, session: WorkspaceSession) -> Path:
    resolved = Path(workspace).resolve()
    session.workspace_path = str(resolved)
    session.updated_at = time.time()
    session.chat_history = session.chat_history[-100:]
    payload_text = session.model_dump_json(indent=2)
    primary = session_file_path(resolved)
    try:
        return _atomic_write_json_text(primary, payload_text)
    except (PermissionError, OSError):
        return _atomic_write_json_text(_fallback_session_path(resolved), payload_text)


def legacy_keys_snapshot(
    store: Optional[SecretStore] = None,
    cfg: Optional[PlatformConfig] = None,
    workspace: Optional[Path] = None,
) -> Dict[str, Any]:
    """Build a backwards-compatible flat keys dict combining SecretStore and PlatformConfig metadata."""
    sec = store or SecretStore()
    conf = cfg or load_platform_config(workspace=workspace, home=sec.home)
    out: Dict[str, Any] = {}
    for p in ALL_CLOUD_PROVIDERS:
        val, _ = sec.get_key(p)
        if val:
            out[p] = val
    for prov in ("omnikey", "freellmapi", "openrouter"):
        url = (conf.provider_urls.get(prov) or "").strip()
        if url:
            out[f"{prov}_base_url"] = url
        mod = (conf.provider_models.get(prov) or "").strip()
        if mod:
            out[f"{prov}_model"] = mod
    return out
