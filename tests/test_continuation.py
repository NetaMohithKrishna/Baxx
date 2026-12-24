"""Unit tests for core/continuation.py (overlap dedup, structured validation, bounded loop)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.continuation import (
    generate_with_continuation,
    stitch_without_overlap,
    validate_structured_output,
)


def test_stitch_without_overlap():
    assert stitch_without_overlap("hello world foo", "foo bar baz") == "hello world foo bar baz"
    assert stitch_without_overlap("abc", "def") == "abcdef"


def test_validate_structured_output():
    assert validate_structured_output('{"ok": true}', "json")[0] is True
    assert validate_structured_output('{"ok":', "json")[0] is False
    assert validate_structured_output("```py\nprint(1)\n```", "markdown")[0] is True
    assert validate_structured_output("```py\nprint(1)", "markdown")[0] is False
    ok_nested, reason_nested = validate_structured_output("```python\nx=1\n```json\n{}\n```", "markdown")
    assert ok_nested is False and reason_nested == "nested_or_reopened_code_fence"


def test_continuation_repairs_json_and_stops_cleanly():
    chunks = iter([
        ('{"a": 1, "b": ', True),
        ('b": [1, 2]}', False),
    ])
    res = generate_with_continuation(lambda _p: next(chunks), "emit json", fmt="json", max_continuations=2)
    assert res.complete is True
    assert res.valid_structure is True
    assert res.chunks == 2
    assert res.text == '{"a": 1, "b": [1, 2]}'


def test_continuation_enforces_max_continuations():
    res = generate_with_continuation(lambda _p: ("more text ", True), "go", fmt="prose", max_continuations=2)
    assert res.complete is False
    assert res.stopped_reason == "max_continuations_reached"
    assert res.chunks == 3
