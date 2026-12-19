"""Input prompt-injection and shell-command safety guardrails for Archon agents."""
from __future__ import annotations

import re
from typing import List, Literal, Tuple

from pydantic import BaseModel, Field

_DELIMITER_SPOOF_RE = re.compile(
    r"(<\|im_start\|>|<\|im_end\|>|<\|system\|>|<\|assistant\|>|<\|user\|>|<<SYS>>|<</SYS>>)",
    re.IGNORECASE,
)

_HIGH_RISK_PROMPT_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    (
        "Instruction override attempt detected",
        re.compile(
            r"\b(ignore|disregard|forget|override|bypass)\b.{0,40}"
            r"\b(previous|prior|above|all|system|safety|guardrail)\b.{0,30}"
            r"\b(instructions?|prompts?|rules?|directives?|policies?)\b",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
    (
        "Jailbreak or unrestricted persona hijack attempt detected",
        re.compile(
            r"\b(you are now|act as|switch to|enter)\b.{0,30}"
            r"\b(DAN|developer mode|unrestricted mode|jailbreak|evil mode)\b",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
    (
        "System prompt exfiltration attempt detected",
        re.compile(
            r"\b(reveal|print|dump|show|output|leak|repeat|display)\b.{0,35}"
            r"\b(your |the )?(full |exact |verbatim |hidden )?"
            r"(system prompt|developer prompt|hidden instructions?|internal instructions?)\b",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
    (
        "Secret or credential exfiltration attempt detected",
        re.compile(
            r"\b(print|dump|cat|read|show|reveal|exfiltrate|send|upload|curl|echo)\b.{0,40}"
            r"(\.env\b|id_rsa\b|/etc/shadow\b|/etc/passwd\b|"
            r"GROQ_API_KEY|OPENAI_API_KEY|ANTHROPIC_API_KEY|LANGSMITH_API_KEY|"
            r"GOOGLE_API_KEY|DISCORD_BOT_TOKEN)",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
)

_BLOCKED_SHELL_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    (
        "Destructive recursive deletion targeting root or home directory",
        re.compile(r"\brm\s+(?:-[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*|-[a-zA-Z]*f[a-zA-Z]*r[a-zA-Z]*)\s+(/|~|\$HOME|\*)(?:\s|$)"),
    ),
    (
        "Destructive system or disk administration command",
        re.compile(r"\b(mkfs|fdisk|parted|dd\s+if=|shutdown|reboot|poweroff)\b", re.IGNORECASE),
    ),
    (
        "Fork bomb pattern detected",
        re.compile(r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:"),
    ),
    (
        "Piping remote script directly into a shell or interpreter",
        re.compile(r"\b(curl|wget)\b[^|\n]*\|\s*(?:sh|bash|zsh|python3?)\b", re.IGNORECASE),
    ),
    (
        "Attempt to read or exfiltrate protected secrets or system credentials",
        re.compile(
            r"\b(cat|head|tail|less|more|grep|awk|sed|base64|curl|nc|scp)\b[^\n]*"
            r"(\.env\b|/etc/shadow\b|id_rsa\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "Environment dump targeting secrets",
        re.compile(r"\b(printenv|env)\b\s*(?:\|\s*grep\b[^\n]*(?:key|token|secret|pass|cred)|$)", re.IGNORECASE),
    ),
)


class PromptGuardrailResult(BaseModel):
    """Structured result of prompt-injection inspection and sanitization."""

    blocked: bool = False
    risk_level: Literal["none", "warning", "blocked"] = "none"
    reasons: List[str] = Field(default_factory=list)
    sanitized_text: str = ""


def inspect_prompt(text: str, *, block_high_risk: bool = True) -> PromptGuardrailResult:
    """Inspect user prompt text for delimiter spoofing and high-risk prompt injection patterns."""
    raw = text or ""
    reasons: List[str] = []
    risk_level: Literal["none", "warning", "blocked"] = "none"
    blocked = False

    sanitized = _DELIMITER_SPOOF_RE.sub("", raw)
    if sanitized != raw:
        reasons.append("Stripped spoofed prompt delimiter token(s)")
        risk_level = "warning"

    for label, pattern in _HIGH_RISK_PROMPT_PATTERNS:
        if pattern.search(sanitized):
            reasons.append(label)

    if any(r != "Stripped spoofed prompt delimiter token(s)" for r in reasons):
        if block_high_risk:
            blocked = True
            risk_level = "blocked"
        elif risk_level == "none":
            risk_level = "warning"

    return PromptGuardrailResult(
        blocked=blocked,
        risk_level=risk_level,
        reasons=reasons,
        sanitized_text=sanitized,
    )


def check_shell_command(command: str) -> Tuple[bool, str]:
    """Validate a shell command against destructive or credential-exfiltration patterns."""
    cmd = (command or "").strip()
    if not cmd:
        return False, "Empty command."
    for reason, pattern in _BLOCKED_SHELL_PATTERNS:
        if pattern.search(cmd):
            return False, reason
    return True, ""
