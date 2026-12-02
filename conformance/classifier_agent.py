import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, List, Dict, Optional, Tuple
from urllib.parse import urlsplit, urlunsplit
from pydantic import BaseModel, Field
from langchain_core.prompts import ChatPromptTemplate
from dotenv import load_dotenv

from conformance.schemas import ModuleClassification

load_dotenv()


def _load_archon_env_files() -> None:
    """Load root .env and copilot_ide/.env without overwriting pre-set environment variables."""
    repo_root = Path(__file__).resolve().parent.parent
    for env_path in (
        repo_root / ".env",
        repo_root / "copilot_ide" / ".env",
        Path("/archon_workspace/.env"),
        Path("/workspace/.env"),
    ):
        if env_path.is_file():
            load_dotenv(env_path, override=False)


_load_archon_env_files()

API_KEYS_FILE = (
    Path("/app/data/api_keys.json")
    if Path("/app").exists()
    else Path(os.path.expanduser("~/.archon_api_keys.json"))
)

DEFAULT_FREELLMAPI_URL = (
    "http://host.docker.internal:31415/v1"
    if (Path("/.dockerenv").exists() or Path("/app").exists())
    else "http://127.0.0.1:31415/v1"
)

DEFAULT_OMNIKEY_URL = "https://omnikey-ai-unified-key-manager.onrender.com/v1beta"
OMNIKEY_FALLBACK_MODELS = (
    "gemini-2.5-flash",
    "qwen/qwen3-coder:free",
    "qwen/qwen3-next-80b-a3b-instruct:free",
    "minimax/minimax-m2.5:free",
    "auto",
)
_OMNIKEY_MODELS_CACHE: Dict[Tuple[str, str], Tuple[float, List[str]]] = {}


def load_ide_keys() -> Dict[str, str]:
    """Load API keys from unified ~/.archon SecretStore and legacy IDE keys file."""
    merged: Dict[str, str] = {}
    try:
        from conformance.platform_config import legacy_keys_snapshot

        for k, v in legacy_keys_snapshot().items():
            if isinstance(v, str) and v.strip():
                merged[k] = v.strip()
    except Exception:
        pass
    if API_KEYS_FILE.exists():
        try:
            data = json.loads(API_KEYS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for k, v in data.items():
                    if k not in merged and isinstance(v, str) and v.strip():
                        merged[k] = v.strip()
        except Exception:
            pass
    return merged


def normalize_freellmapi_url(raw: Optional[str] = None) -> str:
    """Normalize a FreeLLMAPI base URL and map loopback hosts to host.docker.internal inside Docker."""
    cleaned = (raw or "").strip().rstrip("/")
    if not cleaned:
        return DEFAULT_FREELLMAPI_URL
    for suffix in ("/chat/completions", "/models"):
        if cleaned.endswith(suffix):
            cleaned = cleaned[: -len(suffix)].rstrip("/")
    parsed = urlsplit(cleaned if "://" in cleaned else f"http://{cleaned}")
    host = parsed.hostname or ""
    in_docker = Path("/.dockerenv").exists() or Path("/app").exists()
    if in_docker and host in ("localhost", "127.0.0.1"):
        port_part = f":{parsed.port}" if parsed.port else ""
        netloc = f"host.docker.internal{port_part}"
    else:
        netloc = parsed.netloc
    path = parsed.path.rstrip("/") or "/v1"
    return urlunsplit((parsed.scheme or "http", netloc, path, "", "")).rstrip("/")


def load_freellmapi_config() -> Tuple[str, str, str, bool]:
    """Return (api_key, base_url, model, from_env) for FreeLLMAPI across IDE keys and env vars."""
    ide_keys = load_ide_keys()
    ide_key = ide_keys.get("freellmapi", "")
    env_key = (os.getenv("FREELLMAPI_API_KEY") or "").strip()
    from_env = bool(not ide_key and env_key)
    api_key = ide_key or env_key
    raw_url = (
        ide_keys.get("freellmapi_base_url")
        or (os.getenv("FREELLMAPI_BASE_URL") or "").strip()
    )
    model = (
        ide_keys.get("freellmapi_model")
        or (os.getenv("FREELLMAPI_MODEL") or "").strip()
        or "auto"
    )
    return api_key, normalize_freellmapi_url(raw_url), model, from_env


def normalize_omnikey_url(raw: Optional[str] = None) -> str:
    """Normalize an OmniKey gateway URL to its /v1beta root."""
    cleaned = (raw or "").strip().rstrip("/")
    if not cleaned:
        return DEFAULT_OMNIKEY_URL
    parsed = urlsplit(cleaned if "://" in cleaned else f"https://{cleaned}")
    path = parsed.path.rstrip("/") or "/v1beta"
    return urlunsplit((parsed.scheme or "https", parsed.netloc, path, "", "")).rstrip("/")


def load_omnikey_config() -> Tuple[str, str, str, bool]:
    """Return (api_key, base_url, model, from_env) for OmniKey across IDE keys, env, and ArcGen settings."""
    ide_keys = load_ide_keys()
    ide_key = ide_keys.get("omnikey", "")
    env_key = (os.getenv("OMNIKEY_API_KEY") or os.getenv("omnikey") or "").strip()
    arcgen_key = ""
    if not ide_key and not env_key:
        settings_path = (
            Path(__file__).resolve().parent.parent
            / "copilot_ide"
            / "services"
            / "arcgen_service"
            / "output"
            / "llm_settings.json"
        )
        if settings_path.is_file():
            try:
                data = json.loads(settings_path.read_text(encoding="utf-8"))
                keys_obj = data.get("keys") if isinstance(data, dict) else None
                if isinstance(keys_obj, dict):
                    arcgen_key = str(keys_obj.get("omnikey") or "").strip()
            except Exception:
                pass
    from_env = bool(not ide_key and env_key)
    api_key = ide_key or env_key or arcgen_key
    raw_url = (
        ide_keys.get("omnikey_base_url")
        or (os.getenv("OMNIKEY_BASE_URL") or "").strip()
    )
    model = (
        ide_keys.get("omnikey_model")
        or (os.getenv("OMNIKEY_MODEL") or "").strip()
        or "gemini-2.5-flash"
    )
    return api_key, normalize_omnikey_url(raw_url), model, from_env


def discover_omnikey_free_models(
    api_key: str,
    base_url: str = DEFAULT_OMNIKEY_URL,
    max_models: int = 6,
    ttl_s: float = 300.0,
) -> List[str]:
    """Fetch and prioritize live free/auto models from OmniKey /v1beta/models with a short TTL cache."""
    clean_key = (api_key or "").strip()
    if not clean_key:
        return list(OMNIKEY_FALLBACK_MODELS)[:max_models]

    norm_url = normalize_omnikey_url(base_url)
    key_hash = hashlib.sha256(clean_key.encode("utf-8")).hexdigest()[:12]
    cache_key = (norm_url, key_hash)
    now = time.monotonic()
    cached = _OMNIKEY_MODELS_CACHE.get(cache_key)
    if cached and (now - cached[0]) < ttl_s:
        return list(cached[1])[:max_models]

    excluded = ("imagen", "flux", "embed", "whisper", "tts", "audio", "clip", "vision")
    preferred = (
        "gemini-2.5-flash",
        "gemini-3.5-flash",
        "qwen/qwen3-coder:free",
        "qwen/qwen3-next-80b-a3b-instruct:free",
        "deepseek-ai/deepseek-v4-flash",
        "deepseek/deepseek-chat-v3-0324:free",
        "qwen/qwen3-235b-a22b:free",
        "meta-llama/llama-3.3-70b-instruct:free",
        "minimax/minimax-m2.5:free",
    )

    try:
        req = urllib.request.Request(
            f"{norm_url}/models?key={clean_key}",
            headers={"x-goog-api-key": clean_key, "User-Agent": "Archon/1.0"},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=6.0) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        live_names: List[str] = []
        for entry in payload.get("models") or []:
            if not isinstance(entry, dict):
                continue
            raw_name = str(entry.get("name") or "").strip()
            if raw_name.startswith("models/"):
                raw_name = raw_name[len("models/"):]
            if not raw_name:
                continue
            low = raw_name.lower()
            if any(tok in low for tok in excluded):
                continue
            if raw_name not in live_names:
                live_names.append(raw_name)

        ordered: List[str] = []
        live_set = set(live_names)
        for pref in preferred:
            if pref in live_set and pref not in ordered:
                ordered.append(pref)
        if "auto" in live_set and "auto" not in ordered:
            ordered.append("auto")
        for name in live_names:
            if name not in ordered and ":free" in name.lower():
                ordered.append(name)
        if not ordered:
            ordered = list(OMNIKEY_FALLBACK_MODELS)
        elif "auto" not in ordered:
            ordered.append("auto")
        _OMNIKEY_MODELS_CACHE[cache_key] = (now, ordered)
        return ordered[:max_models]
    except Exception:
        return list(OMNIKEY_FALLBACK_MODELS)[:max_models]


class OmniKeyChatModel:
    """Lightweight LangChain-compatible wrapper for OmniKey's Gemini v1beta REST endpoint."""

    def __init__(
        self,
        api_key: str,
        base_url: str = DEFAULT_OMNIKEY_URL,
        model: str = "auto",
        temperature: float = 0.1,
        json_mode: bool = False,
        timeout: float = 60.0,
    ):
        self.api_key = (api_key or "").strip()
        self.base_url = normalize_omnikey_url(base_url)
        self.model = (model or "auto").strip() or "auto"
        self.model_name = self.model
        self.temperature = float(temperature)
        self.json_mode = bool(json_mode)
        self.timeout = float(timeout)

    def bind(self, **kwargs: Any) -> "OmniKeyChatModel":
        next_json = self.json_mode or ("response_format" in kwargs) or bool(kwargs.get("json_mode"))
        return OmniKeyChatModel(
            api_key=self.api_key,
            base_url=self.base_url,
            model=self.model,
            temperature=self.temperature,
            json_mode=next_json,
            timeout=self.timeout,
        )

    def with_structured_output(self, schema: type):
        """Return a runnable that invokes JSON mode and validates against `schema`."""
        parent = self

        class _StructuredRunner:
            def invoke(self, messages: Any, **_kwargs: Any):
                msg = parent.bind(json_mode=True).invoke(messages)
                return _parse_schema_json(str(getattr(msg, "content", msg) or ""), schema)

        return _StructuredRunner()

    @staticmethod
    def _extract_role_and_text(msg: Any) -> Tuple[str, str]:
        if isinstance(msg, dict):
            return str(msg.get("role") or "user").lower(), str(msg.get("content") or "")
        if isinstance(msg, tuple) and len(msg) >= 2:
            return str(msg[0]).lower(), str(msg[1])
        mtype = str(getattr(msg, "type", "") or type(msg).__name__).lower()
        return mtype, str(getattr(msg, "content", msg) or "")

    def invoke(self, messages: Any, **_kwargs: Any):
        from langchain_core.messages import AIMessage

        if not self.api_key:
            raise ValueError("OmniKeyChatModel requires OMNIKEY_API_KEY.")

        msg_list = list(messages) if isinstance(messages, (list, tuple)) else [messages]
        system_chunks: List[str] = []
        contents: List[Dict[str, Any]] = []
        for msg in msg_list:
            role, text = self._extract_role_and_text(msg)
            if not text:
                continue
            if "system" in role:
                system_chunks.append(text)
            else:
                gem_role = "model" if any(tok in role for tok in ("ai", "assistant", "model")) else "user"
                contents.append({"role": gem_role, "parts": [{"text": text}]})

        if not contents:
            contents = [{"role": "user", "parts": [{"text": "Respond to the system instructions."}]}]

        def _post(use_json_cfg: bool) -> Dict[str, Any]:
            gen_cfg: Dict[str, Any] = {"temperature": self.temperature, "maxOutputTokens": 4096}
            if use_json_cfg:
                gen_cfg["responseMimeType"] = "application/json"
                gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}
            payload: Dict[str, Any] = {
                "contents": contents,
                "generationConfig": gen_cfg,
            }
            sys_parts = list(system_chunks)
            if self.json_mode:
                sys_parts.append("CRITICAL: Output raw valid JSON ONLY starting immediately with '{'. No prose or thinking text.")
            if sys_parts:
                payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(sys_parts)}]}
            url = f"{self.base_url}/models/{self.model}:generateContent?key={self.api_key}"
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": self.api_key,
                    "User-Agent": "Archon/1.0",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))

        body: Dict[str, Any]
        try:
            body = _post(self.json_mode)
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            if exc.code == 400 and self.json_mode:
                try:
                    body = _post(False)
                except urllib.error.HTTPError as exc2:
                    err_body2 = exc2.read().decode("utf-8", errors="replace")
                    err2 = RuntimeError(f"Error code: {exc2.code} - {err_body2[:300]}")
                    err2.status_code = exc2.code  # type: ignore[attr-defined]
                    raise err2 from exc2
            else:
                err = RuntimeError(f"Error code: {exc.code} - {err_body[:300]}")
                err.status_code = exc.code  # type: ignore[attr-defined]
                raise err from exc

        candidates = body.get("candidates") or []
        parts = (candidates[0].get("content") or {}).get("parts") or [] if candidates else []
        non_thought = [str(p.get("text") or "") for p in parts if isinstance(p, dict) and not p.get("thought")]
        all_parts = [str(p.get("text") or "") for p in parts if isinstance(p, dict)]
        text = "".join(non_thought or all_parts).strip()
        routed_via = body.get("_routed_via")
        routed_model = (
            routed_via.get("model") if isinstance(routed_via, dict) and routed_via.get("model") else None
        ) or body.get("modelVersion") or self.model
        usage = body.get("usageMetadata") if isinstance(body.get("usageMetadata"), dict) else {}
        total_tokens = usage.get("totalTokenCount")
        resp_meta: Dict[str, Any] = {
            "model_name": str(routed_model),
            "model": str(self.model),
        }
        if routed_via is not None:
            resp_meta["routed_via"] = routed_via
        if total_tokens is not None:
            resp_meta["token_usage"] = {"total_tokens": total_tokens}
        return AIMessage(content=text, response_metadata=resp_meta)

# ── LLM factory: one function, swap model with a string ──────────────────────
def get_llm(model_choice: str, nvidia_model: str = None, schema: type = ModuleClassification, api_key: str = None):
    """
    Returns the correct LangChain LLM with structured output forced via Pydantic
    (`schema`, ModuleClassification unless another agent passes its own).

    Supported values:
        "freellmapi" – FreeLLMAPI unified OpenAI-compatible router
        "gemini"     – Google Gemini 1.5 Pro (needs GOOGLE_API_KEY in .env)
        "groq"       – Groq Llama-3.3-70b, extremely fast free tier (needs GROQ_API_KEY)
        "nvidia"     – NVIDIA NIM meta/llama-3.1-70b (needs NVIDIA_API_KEY)
        "qwen"       – Local Qwen via Ollama, truly free/offline (needs Ollama running)
        "openai"     – GPT-4o-mini (needs OPENAI_API_KEY)
    """
    ide_keys = load_ide_keys()

    if model_choice == "omnikey":
        ok_key, ok_url, ok_model, _ = load_omnikey_config()
        return OmniKeyChatModel(
            api_key=api_key or ok_key,
            base_url=ok_url,
            model=ok_model,
            temperature=0.1,
            json_mode=True,
        ).with_structured_output(schema)

    if model_choice == "freellmapi":
        from langchain_openai import ChatOpenAI
        fl_key, fl_url, fl_model, _ = load_freellmapi_config()
        return ChatOpenAI(
            model=fl_model,
            temperature=0.1,
            api_key=api_key or fl_key,
            base_url=fl_url,
            max_retries=0,
            request_timeout=45,
        ).with_structured_output(schema)

    if model_choice == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI
        return ChatGoogleGenerativeAI(
            model="gemini-1.5-pro",
            temperature=0.1,
            google_api_key=api_key or ide_keys.get("gemini") or os.getenv("GOOGLE_API_KEY")
        ).with_structured_output(schema)

    elif model_choice == "groq":
        # Groq fast inference
        from langchain_groq import ChatGroq
        return ChatGroq(
            model="openai/gpt-oss-120b",
            temperature=0.1,
            groq_api_key=api_key or os.getenv("GROQ_API_KEY")
        ).with_structured_output(schema)

    elif model_choice == "nvidia":
        # NVIDIA NIM is OpenAI-compatible — just swap the base_url and key
        # nvidia_model is dynamically fetched from the live /v1/models endpoint in app.py
        # WARNING: Do NOT select reasoning models (deepseek-r1, nemotron-reasoning) — they
        # think for minutes before answering. Use instruct models only.
        from langchain_openai import ChatOpenAI
        return ChatOpenAI(
            model=nvidia_model or "meta/llama-3.2-11b-vision-instruct",
            temperature=0.1,
            openai_api_key=os.getenv("NVIDIA_API_KEY"),
            openai_api_base="https://integrate.api.nvidia.com/v1",
            request_timeout=60   # Fail after 60s instead of hanging forever
        ).with_structured_output(schema)

    elif model_choice == "qwen":
        # Local Ollama model — requires Ollama running in background
        from langchain_community.chat_models import ChatOllama
        return ChatOllama(
            model="qwen:3b",
            temperature=0.1
        ).with_structured_output(schema)

    else:  # openai
        from langchain_openai import ChatOpenAI
        return ChatOpenAI(
            model="gpt-4o-mini",
            temperature=0.1,
            openai_api_key=api_key or ide_keys.get("openai") or os.getenv("OPENAI_API_KEY")
        ).with_structured_output(schema)


def _parse_schema_json(raw_text: str, schema: type):
    """Extract and validate a Pydantic model from raw LLM text output."""
    text = raw_text.strip()
    if "```" in text:
        blocks = text.split("```")
        if len(blocks) >= 2:
            text = blocks[1]
            if text.lstrip().startswith("json"):
                text = text.lstrip()[4:]
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"LLM returned non-JSON for {schema.__name__}: {raw_text[:200]}")
    snippet = text[start : end + 1]
    try:
        import json_repair
        return schema.model_validate(json_repair.loads(snippet))
    except ImportError:
        return schema.model_validate_json(snippet)


def _build_plain_llm(model_choice: str, nvidia_model: str = None, api_key: str = None, model_name: str = None):
    """Build an unbound LangChain chat model (no forced tool_choice) for JSON fallback."""
    ide_keys = load_ide_keys()
    if model_choice == "groq":
        from langchain_groq import ChatGroq
        return ChatGroq(
            model=model_name or "openai/gpt-oss-120b",
            temperature=0.1,
            groq_api_key=api_key or ide_keys.get("groq") or os.getenv("GROQ_API_KEY") or os.getenv("GROQ_API_KEY_2"),
        )
    if model_choice == "omnikey":
        ok_key, ok_url, ok_model, _ = load_omnikey_config()
        return OmniKeyChatModel(
            api_key=api_key or ok_key,
            base_url=ok_url,
            model=model_name or ok_model,
            temperature=0.1,
            json_mode=True,
        )

    if model_choice == "freellmapi":
        from langchain_openai import ChatOpenAI
        fl_key, fl_url, fl_model, _ = load_freellmapi_config()
        return ChatOpenAI(model=fl_model, temperature=0.1, api_key=api_key or fl_key, base_url=fl_url, max_retries=0, request_timeout=45)
    if model_choice == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI
        return ChatGoogleGenerativeAI(
            model="gemini-1.5-pro",
            temperature=0.1,
            google_api_key=api_key or ide_keys.get("gemini") or os.getenv("GOOGLE_API_KEY"),
        )
    if model_choice == "nvidia":
        from langchain_openai import ChatOpenAI
        return ChatOpenAI(
            model=nvidia_model or "meta/llama-3.2-11b-vision-instruct",
            temperature=0.1,
            openai_api_key=os.getenv("NVIDIA_API_KEY"),
            openai_api_base="https://integrate.api.nvidia.com/v1",
            request_timeout=60,
        )
    from langchain_openai import ChatOpenAI
    return ChatOpenAI(
        model="gpt-4o-mini",
        temperature=0.1,
        openai_api_key=api_key or ide_keys.get("openai") or os.getenv("OPENAI_API_KEY"),
    )


def invoke_structured_with_json_fallback(
    prompt: ChatPromptTemplate,
    prompt_vars: Dict[str, Any],
    schema: type,
    model_choice: str = "groq",
    nvidia_model: str = None,
    api_key: str = None,
):
    """Run structured chain and fall back to plain JSON mode if forced tool_choice fails (e.g. Groq tool_use_failed)."""
    from langchain_core.messages import SystemMessage

    def _run_plain_json(model_name: str = None, choice_override: str = None, key_override: str = None):
        active_choice = choice_override or model_choice
        plain_llm = _build_plain_llm(
            active_choice,
            nvidia_model=nvidia_model,
            api_key=key_override if key_override is not None else api_key,
            model_name=model_name,
        )
        msgs = prompt.format_messages(**prompt_vars)
        schema_hint = (
            f"\n\nRespond ONLY with a valid JSON object matching this schema (no prose outside JSON):\n"
            f"{json.dumps(schema.model_json_schema(), indent=1)}"
        )
        patched = []
        for idx, m in enumerate(msgs):
            if idx == 0 and isinstance(m, SystemMessage):
                patched.append(SystemMessage(content=str(m.content) + schema_hint))
            else:
                patched.append(m)
        if not patched or not isinstance(patched[0], SystemMessage):
            patched.insert(0, SystemMessage(content=schema_hint))
        raw = plain_llm.invoke(patched)
        return _parse_schema_json(str(getattr(raw, "content", raw) or ""), schema)

    def _run_omnikey_models():
        ok_key, ok_url, ok_model, _ = load_omnikey_config()
        resolved_key = (api_key if model_choice == "omnikey" and api_key else ok_key).strip()
        if not resolved_key:
            raise RuntimeError("No OmniKey API key configured.")
        candidates: List[str] = []
        for m in [ok_model] + discover_omnikey_free_models(resolved_key, ok_url, max_models=5):
            if m and m not in candidates:
                candidates.append(m)
        last_ok_exc: Optional[Exception] = None
        for mname in candidates:
            try:
                return _run_plain_json(model_name=mname, choice_override="omnikey", key_override=resolved_key)
            except Exception as exc:
                last_ok_exc = exc
        raise last_ok_exc  # type: ignore[misc]

    if model_choice == "omnikey":
        return _run_omnikey_models()

    if model_choice == "groq":
        last_exc: Optional[Exception] = None
        for mname in ("openai/gpt-oss-120b", "qwen/qwen3.8-27b", "openai/gpt-oss-20b", "llama-3.3-70b-versatile"):
            try:
                return _run_plain_json(model_name=mname)
            except Exception as exc:
                last_exc = exc
        if load_omnikey_config()[0]:
            try:
                return _run_omnikey_models()
            except Exception as ok_exc:
                last_exc = ok_exc
        raise last_exc  # type: ignore[misc]

    llm = get_llm(model_choice, nvidia_model=nvidia_model, schema=schema, api_key=api_key)
    try:
        return (prompt | llm).invoke(prompt_vars)
    except Exception as exc:
        err_l = str(exc).lower()
        if any(tok in err_l for tok in ("tool_use_failed", "tool choice", "failed to call a function", "json_validate_failed", "error code: 400")):
            try:
                return _run_plain_json()
            except Exception as exc2:
                exc = exc2
        if load_omnikey_config()[0]:
            try:
                return _run_omnikey_models()
            except Exception:
                pass
        raise exc


# ── Main classification function ──────────────────────────────────────────────
def classify_modules(
    modules: List[str],
    ruleset_path: str,
    model_choice: str = "groq",
    nvidia_model: str = None,
    root_dir: str = None,
    api_key: str = None
) -> ModuleClassification:
    """
    Maps physical Python modules to architectural layers.
    model_choice "kev-precise" / "kev-efficient" uses the fine-tuned Kev-9B (needs root_dir to
    read the sources; see conformance/kev_classifier.py); anything else is an LLM from get_llm.
    """
    with open(ruleset_path, "r", encoding="utf-8") as f:
        ruleset = json.load(f)
    return classify_modules_with_ruleset(modules, ruleset, model_choice, nvidia_model, root_dir, api_key)


def classify_modules_with_ruleset(
    modules: List[str],
    ruleset: dict,
    model_choice: str = "groq",
    nvidia_model: str = None,
    root_dir: str = None,
    api_key: str = None
) -> ModuleClassification:
    """classify_modules for a ruleset already loaded (e.g. a Conformance Studio blueprint)."""
    if model_choice.startswith("kev"):
        from conformance.kev_classifier import KevUnavailableError, classify_with_kev

        def _groq_fallback(target_modules: List[str], target_ruleset: dict, why: str) -> ModuleClassification:
            key = os.getenv("GROQ_API_KEY_2") or os.getenv("GROQ_API_KEY")
            res = classify_modules_with_ruleset(target_modules, target_ruleset, "groq", api_key=key)
            res.reasoning = f"[groq fallback: {why}] {res.reasoning}"
            return res

        try:
            return classify_with_kev(
                modules,
                ruleset,
                root_dir,
                mode=model_choice.split("-", 1)[-1],
                fallback_fn=_groq_fallback,
            )
        except KevUnavailableError as exc:
            return _groq_fallback(modules, ruleset, str(exc))

    layers_text = "\n".join(
        f"- **{l['name']}**: {l['description']}"
        for l in ruleset.get("layers", [])
    )
    unclassified_policy = ruleset.get("unclassified_policy", "flag_for_review")

    prompt = ChatPromptTemplate.from_messages([
        ("system", """You are an expert Software Architect analyzing a codebase.
Map each Python module name to one of the defined architectural layers below.

Defined layers:
{layers_text}

Rules:
- Only use layer names exactly as listed above, or the string 'unclassified'.
- Never invent new layer names.
- Unclassified policy: {unclassified_policy}"""),
        ("human", "Classify these modules:\n\n{modules_list}")
    ])

    return invoke_structured_with_json_fallback(
        prompt=prompt,
        prompt_vars={
            "layers_text": layers_text,
            "unclassified_policy": unclassified_policy,
            "modules_list": "\n".join(f"- {m}" for m in modules),
        },
        schema=ModuleClassification,
        model_choice=model_choice,
        nvidia_model=nvidia_model,
        api_key=api_key,
    )
