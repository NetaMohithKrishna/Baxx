"""Shared prompt-injection and tool-error hygiene filters for LoRA dataset curation."""

from __future__ import annotations

import re

from core.integration.security import contains_secret_or_unsafe, redact_secrets

_PROMPT_INJECTION_RE = re.compile(
    r"(?:"
    r"<\|(?:im_start|im_end|endoftext|system|user|assistant)\|>"
    r"|\[/?INST\]"
    r"|<<SYS>>|<</SYS>>"
    r"|\bignore\s+(?:all\s+|any\s+)?(?:previous|above|prior)\s+instructions?\b"
    r"|\bdisregard\s+(?:all\s+|any\s+)?(?:previous|above|prior)\s+instructions?\b"
    r"|\b(?:override|reveal|dump|print)\s+(?:your\s+|the\s+)?system\s+prompt\b"
    r"|\bbypass\s+(?:toolgate|security|sandbox|permissions?)\b"
    r"|\byou\s+are\s+now\s+in\s+(?:developer|dan|jailbreak)\s+mode\b"
    r"|\bexfiltrate\b"
    r")",
    re.IGNORECASE,
)

_ASSISTANT_HARD_ERROR_RE = re.compile(
    r"(?:"
    r"traceback\s*\(most\s+recent\s+call\s+last\)\s*:"
    r"|blocked\s+by\s+toolgate"
    r"|could\s+not\s+connect"
    r"|\[attached\s+document\s+content"
    r"|\[bir\]\s*falling\s+back"
    r"|captcha\s+challenge"
    r")",
    re.IGNORECASE,
)

# Match generic error prefixes ONLY at the start of the whole reply so legitimate
# coding/math explanations mentioning "Error: ..." on a later line aren't dropped.
_ASSISTANT_LEADING_ERROR_RE = re.compile(
    r"\A\s*(?:llm\s+error|error|security\s+block|execution\s+blocked|permissionerror|exception)\s*:",
    re.IGNORECASE,
)


def check_training_hygiene(
    user_txt: str,
    assistant_txt: str,
    *,
    min_user_len: int = 3,
    min_assistant_len: int = 8,
    allow_error_discussion: bool = False,
) -> tuple[bool, str, str, str]:
    """Redact secrets and verify a (user, assistant) pair is safe for LoRA fine-tuning.

    Returns: `(ok, reason, redacted_user, redacted_assistant)`.
    """
    u = redact_secrets((user_txt or "").strip())
    a = redact_secrets((assistant_txt or "").strip())
    if len(u) < min_user_len or len(a) < min_assistant_len:
        return False, "too_short", u, a

    bad_u, _ = contains_secret_or_unsafe(u)
    bad_a, _ = contains_secret_or_unsafe(a)
    if bad_u or bad_a:
        return False, "unsafe_or_secret", u, a

    if _PROMPT_INJECTION_RE.search(u) or _PROMPT_INJECTION_RE.search(a):
        return False, "prompt_injection", u, a

    if not allow_error_discussion:
        if _ASSISTANT_HARD_ERROR_RE.search(a) or _ASSISTANT_LEADING_ERROR_RE.search(a):
            return False, "tool_error_or_marker", u, a

    return True, "ok", u, a
