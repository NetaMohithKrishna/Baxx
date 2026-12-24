"""Unit tests for TaskState checkpoint/resume & continuation wiring in AgentExecutor."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.agents.agent_executor import AgentExecutor
from core.agents.todo import TodoItem, TodoKind, TodoList, TodoStatus


def test_agent_executor_checkpoints_and_resumes_done_items(tmp_path: Path):
    ws = tmp_path / "ws"
    ckpt = tmp_path / "ckpt"
    ws.mkdir()

    seen: list[str] = []

    class _CountingExecutor(AgentExecutor):
        def _execute_item(self, item: TodoItem) -> None:
            seen.append(str(item.id))
            item.start()
            item.final_output = "ok " + ("x" * 260)
            item.status = TodoStatus.DONE

    todo = TodoList(
        source_prompt="build demo",
        items=[
            TodoItem(id=1, description="step one", kind=TodoKind.INFO),
            TodoItem(id=2, description="step two", kind=TodoKind.INFO),
        ],
    )
    ex = _CountingExecutor(workspace=ws, interactive=False, checkpoint_dir=ckpt, max_workers=1)
    res = ex.run(todo)
    assert res.success is True
    assert seen == ["1", "2"]
    assert (ckpt / "task_state.json").is_file()
    assert (ckpt / "artifacts" / "item_1.txt").is_file()

    # Re-run with fresh TodoList pointing at same checkpoint_dir -> skips already-done items!
    seen.clear()
    todo2 = TodoList(
        source_prompt="build demo",
        items=[
            TodoItem(id=1, description="step one", kind=TodoKind.INFO),
            TodoItem(id=2, description="step two", kind=TodoKind.INFO),
            TodoItem(id=3, description="step three", kind=TodoKind.INFO),
        ],
    )
    ex2 = _CountingExecutor(workspace=ws, interactive=False, checkpoint_dir=ckpt, max_workers=1)
    res2 = ex2.run(todo2)
    assert res2.success is True
    assert seen == ["3"]
    assert todo2.items[0].status == TodoStatus.DONE
    assert todo2.items[1].status == TodoStatus.DONE


def test_agent_executor_continue_coding_output_stitches_fenced_code():
    chunks = iter([
        ("```python\ndef add(a, b):\n", True),
        ("    return a + b\n```", False),
    ])
    res = AgentExecutor.continue_coding_output(lambda _p: next(chunks), "write add", fmt="markdown")
    assert res.complete is True
    assert res.valid_structure is True
    assert res.chunks == 2
    assert "return a + b" in res.text
