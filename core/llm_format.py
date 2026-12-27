"""Prompt formatting helper for raw llama-server completions."""

from __future__ import annotations

import re

def _format_chatml_if_raw(prompt: str) -> str:
    """Wrap raw User:/Assistant: prompts in ChatML tags so Instruct GGUF models stop cleanly at <|im_end|>."""
    p = (prompt or "").rstrip()
    if "<|im_start|>" in p or not p.endswith("Assistant:"):
        return prompt

    body = p[: -len("Assistant:")].rstrip()
    marker = "\n\nUser: "
    idx = body.rfind(marker)
    if idx == -1:
        if body.startswith("User: "):
            user_msg = body[len("User: ") :].strip()
            return (
                f"<|im_start|>user\n{user_msg}<|im_end|>\n"
                f"<|im_start|>assistant\n"
            )
        return prompt

    head = body[:idx].strip()
    cur_user = body[idx + len(marker) :].strip()

    prev_turn_blocks = ""
    recent_marker = "\n\nRecent conversation:\n"
    prev_marker = "\n\nPrevious exchange:\nUser: "
    ridx = head.rfind(recent_marker)
    pidx = head.rfind(prev_marker)

    if ridx != -1:
        sys_block = head[:ridx].strip()
        conv_text = head[ridx + len(recent_marker) :].strip()
        if conv_text:
            parsed_turns = []
            current_role = None
            current_lines = []
            for line in conv_text.splitlines():
                if line.startswith("User: "):
                    if current_role is not None:
                        parsed_turns.append((current_role, "\n".join(current_lines).strip()))
                    current_role = "user"
                    current_lines = [line[len("User: ") :]]
                elif line.startswith("Assistant: "):
                    if current_role is not None:
                        parsed_turns.append((current_role, "\n".join(current_lines).strip()))
                    current_role = "assistant"
                    current_lines = [line[len("Assistant: ") :]]
                else:
                    current_lines.append(line)
            if current_role is not None:
                parsed_turns.append((current_role, "\n".join(current_lines).strip()))

            prev_turn_blocks = "".join(
                f"<|im_start|>{role}\n{text}<|im_end|>\n"
                for role, text in parsed_turns
                if text
            )
    elif pidx != -1:
        sys_block = head[:pidx].strip()
        prev_rest = head[pidx + len(prev_marker) :]
        if "\nAssistant: " in prev_rest:
            pu, pa = prev_rest.split("\nAssistant: ", 1)
            prev_turn_blocks = (
                f"<|im_start|>user\n{pu.strip()}<|im_end|>\n"
                f"<|im_start|>assistant\n{pa.strip()}<|im_end|>\n"
            )
    else:
        sys_block = head

    parts = []
    if sys_block:
        parts.append(f"<|im_start|>system\n{sys_block}<|im_end|>\n")
    if prev_turn_blocks:
        parts.append(prev_turn_blocks)
    parts.append(f"<|im_start|>user\n{cur_user}<|im_end|>\n<|im_start|>assistant\n")
    return "".join(parts)

