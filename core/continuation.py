"""Safe, bounded output continuation-anchor loop with structural validation.

Prevents silent mid-word cutoffs (like L01 truncating at `94. **Book`) without
bloating `n_predict` or corrupting structured outputs (JSON / fenced code).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Callable

# generate_fn(prompt) -> (chunk_text, hit_limit_bool)
GenerateChunkFn = Callable[[str], tuple[str, bool]]


@dataclass(frozen=True)
class ContinuationResult:
    text: str
    chunks: int
    complete: bool
    stopped_reason: str
    valid_structure: bool


def stitch_without_overlap(existing: str, addition: str, *, max_overlap: int = 120) -> str:
    """Append `addition` to `existing`, stripping any overlapping boundary text."""
    left = existing or ""
    right = addition or ""
    if not left:
        return right
    if not right:
        return left
    window = min(len(left), len(right), max(1, int(max_overlap)))
    for k in range(window, 0, -1):
        if left.endswith(right[:k]):
            return left + right[k:]
    return left + right


def validate_structured_output(text: str, fmt: str = "prose") -> tuple[bool, str]:
    """Validate structural integrity for 'prose', 'markdown', or 'json'."""
    body = (text or "").strip()
    if fmt == "json":
        try:
            json.loads(body)
            return True, "valid_json"
        except json.JSONDecodeError as exc:
            return False, f"invalid_json: {exc.msg}"
    if fmt in ("markdown", "prose"):
        in_fence = False
        for line in body.splitlines():
            stripped = line.lstrip()
            if stripped.startswith("```"):
                lang = stripped[3:].strip()
                if in_fence:
                    # A closing fence must not re-open with a language tag.
                    if lang:
                        return False, "nested_or_reopened_code_fence"
                    in_fence = False
                else:
                    in_fence = True
        if in_fence:
            return False, "unbalanced_code_fence"
        return True, "ok"
    return True, "ok"


def generate_with_continuation(
    generate_fn: GenerateChunkFn,
    prompt: str,
    *,
    fmt: str = "prose",
    max_continuations: int = 3,
    anchor_chars: int = 250,
) -> ContinuationResult:
    """Run generation with bounded tail-anchor continuation & structural validation."""
    text, hit_limit = generate_fn(prompt)
    chunks = 1
    valid, reason = validate_structured_output(text, fmt)

    while (hit_limit or (not valid and fmt in ("json", "markdown"))) and chunks <= max_continuations:
        anchor = text[-max(40, int(anchor_chars)) :]
        cont_prompt = (
            f"Continue strictly from the exact tail below without repeating any text above. "
            f"Keep the exact same {fmt} format and close any open structures cleanly.\n"
            f"TAIL:\n{anchor}\n"
            "CONTINUATION:"
        )
        addition, hit_limit = generate_fn(cont_prompt)
        if not (addition or "").strip():
            valid, reason = validate_structured_output(text, fmt)
            return ContinuationResult(
                text=text,
                chunks=chunks,
                complete=valid,
                stopped_reason="empty_continuation",
                valid_structure=valid,
            )
        text = stitch_without_overlap(text, addition)
        chunks += 1
        valid, reason = validate_structured_output(text, fmt)

    if hit_limit:
        return ContinuationResult(
            text=text,
            chunks=chunks,
            complete=False,
            stopped_reason="max_continuations_reached",
            valid_structure=valid,
        )
    return ContinuationResult(
        text=text,
        chunks=chunks,
        complete=valid,
        stopped_reason=("ok" if valid else reason),
        valid_structure=valid,
    )
