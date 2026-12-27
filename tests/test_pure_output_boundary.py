"""Tests verifying decoupled output boundary (zero direct print() in core command/turn modules)."""

from __future__ import annotations

import io
import tokenize
from pathlib import Path

from core.output import capture_output, emit
from core.subsystem_commands import run_subsystem_command

ROOT = Path(__file__).resolve().parents[1]


def _direct_print_calls(path: Path) -> int:
    src = path.read_text(encoding="utf-8")
    tokens = list(tokenize.generate_tokens(io.StringIO(src).readline))
    count = 0
    for i, tok in enumerate(tokens):
        if (
            tok.type == tokenize.NAME
            and tok.string == "print"
            and i + 1 < len(tokens)
            and tokens[i + 1].type == tokenize.OP
            and tokens[i + 1].string == "("
        ):
            prev = tokens[i - 1] if i > 0 else None
            if prev is not None and prev.type == tokenize.OP and prev.string == ".":
                continue
            count += 1
    return count


def test_zero_direct_print_calls_in_turn_and_subsystem_modules():
    turn_dir = ROOT / "core" / "turn_handler"
    assert turn_dir.is_dir()
    for py_file in sorted(turn_dir.glob("*.py")):
        assert _direct_print_calls(py_file) == 0, f"direct print() found in {py_file}"
    sub_dir = ROOT / "core" / "subsystem_commands"
    assert sub_dir.is_dir()
    for py_file in sorted(sub_dir.glob("*.py")):
        assert _direct_print_calls(py_file) == 0, f"direct print() found in {py_file}"
    assert _direct_print_calls(ROOT / "core" / "providers" / "commands.py") == 0


def test_capture_output_returns_text_without_stdout(capsys):
    with capture_output() as buf:
        emit("hello", "world")
        emit("line 2")
    captured = capsys.readouterr()
    assert captured.out == ""
    assert buf.text() == "hello world\nline 2"


def test_run_subsystem_command_returns_tuple_without_stdout(capsys):
    class _FakeBaxx:
        pass

    handled, text = run_subsystem_command(_FakeBaxx(), "not a slash command")
    captured = capsys.readouterr()
    assert handled is False
    assert text == ""
    assert captured.out == ""
