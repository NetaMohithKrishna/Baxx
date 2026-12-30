"""End-to-end wiring tests for standard OpenAI/MCP-style tool schemas & executor."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from core.config import BASE_DIR
from core.memory import Memory
from core.tool_schemas import (
    STANDARD_TOOL_SCHEMAS,
    build_tool_schemas,
    execute_tool_call,
    parse_tool_call_response,
    run_one_hop_tool_call,
)


def _fake_model_msg(name: str, args: dict) -> dict:
    return {"tool_calls": [{"type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}


def test_standard_schemas_are_valid_openai_functions():
    names = []
    for item in STANDARD_TOOL_SCHEMAS:
        assert item["type"] == "function"
        fn = item["function"]
        assert fn["name"] and fn["description"]
        assert fn["parameters"]["type"] == "object"
        assert isinstance(fn["parameters"]["properties"], dict)
        names.append(fn["name"])
    assert set(names) == {"memory_save", "memory_delete", "memory_recall", "web_search", "run_coding_task"}


def test_end_to_end_tool_call_memory_lifecycle(tmp_path: Path):
    b = SimpleNamespace(memory=Memory(path=tmp_path / "memory.json"), _current_trace={})

    # save -> recall -> update -> delete -> recall
    for name, args, expected in [
        ("memory_save", {"key": "backup_primary", "value": "s3://alpha"}, "Saved: backup_primary=s3://alpha."),
        ("memory_save", {"key": "backup_secondary", "value": "s3://beta"}, "Saved: backup_secondary=s3://beta."),
        ("memory_recall", {"query": "backup_"}, "s3://alpha"),
        ("memory_save", {"key": "backup_primary", "value": "s3://gamma"}, "Saved: backup_primary=s3://gamma."),
        ("memory_delete", {"key": "backup_secondary"}, "Forgotten."),
    ]:
        parsed = parse_tool_call_response(_fake_model_msg(name, args))
        assert parsed is not None
        out = execute_tool_call(b, parsed[0], parsed[1])
        assert expected in out

    final = execute_tool_call(b, "memory_recall", {"query": ""})
    assert "backup_primary=s3://gamma" in final
    assert "backup_secondary" not in final
    assert len(b._current_trace.get("memory_ops", [])) == 4
    assert not (BASE_DIR / "structured_facts.db").exists()


def test_unknown_tool_and_malformed_args_fail_closed(tmp_path: Path):
    b = SimpleNamespace(memory=Memory(path=tmp_path / "memory.json"), _current_trace={})
    assert "unknown tool" in execute_tool_call(b, "nuke_everything", {})
    assert "requires" in execute_tool_call(b, "memory_save", {"key": "only_key"})
    assert parse_tool_call_response({"content": "plain text"}) is None


def test_run_one_hop_tool_call_live_wiring(tmp_path: Path):
    b = SimpleNamespace(memory=Memory(path=tmp_path / "memory.json"), _current_trace={"mcp_calls": []})

    def _model_calls_save(payload):
        assert len(payload["tools"]) == 5
        return {"choices": [{"message": _fake_model_msg("memory_save", {"key": "env", "value": "prod"})}]}

    handled, name, out = run_one_hop_tool_call(b, "Keep env as prod", chat_fn=_model_calls_save)
    assert handled is True and name == "memory_save" and out == "Saved: env=prod."
    assert b._current_trace["mcp_calls"][0]["tool"] == "native:memory_save"

    # Plain-text answer fails open cleanly
    handled2, name2, out2 = run_one_hop_tool_call(
        b, "Tell me a joke", chat_fn=lambda _p: {"choices": [{"message": {"content": "Why..."}}]}
    )
    assert (handled2, name2, out2) == (False, "", "")

    # Endpoint error fails open cleanly
    def _boom(_p):
        raise RuntimeError("timeout")

    assert run_one_hop_tool_call(b, "Hello", chat_fn=_boom) == (False, "", "")


def test_build_tool_schemas_auto_discovers_mcp_and_dispatches(tmp_path: Path):
    called: list[tuple[str, str, dict]] = []

    class _FakeMgr:
        _servers = {"calc": SimpleNamespace(enabled=True), "off": SimpleNamespace(enabled=False)}
        _tools_cache = {
            "calc": [
                SimpleNamespace(
                    server_name="calc",
                    name="add",
                    description="Add two numbers",
                    input_schema={"type": "object", "properties": {"a": {"type": "number"}, "b": {"type": "number"}}, "required": ["a", "b"]},
                )
            ],
            "off": [
                SimpleNamespace(server_name="off", name="hidden", description="Disabled tool", input_schema={})
            ],
        }

        def call_tool_result(self, srv, t_name, args, tool_gate=None):
            called.append((srv, t_name, dict(args)))
            return SimpleNamespace(ok=True, data=str(args["a"] + args["b"]), error="")

    b = SimpleNamespace(memory=Memory(path=tmp_path / "memory.json"), mcp_manager=_FakeMgr(), tool_gate=None, _current_trace={"mcp_calls": []})
    schemas = build_tool_schemas(b)
    names = {s["function"]["name"] for s in schemas}
    assert "mcp__calc__add" in names
    assert "mcp__off__hidden" not in names

    handled, t_name, out = run_one_hop_tool_call(
        b,
        "add 2 and 3",
        chat_fn=lambda p: {"choices": [{"message": _fake_model_msg("mcp__calc__add", {"a": 2, "b": 3})}]},
    )
    assert handled is True and t_name == "mcp__calc__add" and out == "5"
    assert called == [("calc", "add", {"a": 2, "b": 3})]
