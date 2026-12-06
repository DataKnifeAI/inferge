from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from slashbay.worker.act import ActResult, dispatch_tool, run_coding_turn


def test_dispatch_write_and_read(tmp_path: Path) -> None:
    out, done = dispatch_tool(
        tmp_path, "write_file", {"path": "a.txt", "content": "hello"}
    )
    assert "wrote" in out and done is False
    text, _ = dispatch_tool(tmp_path, "read_file", {"path": "a.txt"})
    assert text == "hello"


def test_dispatch_rejects_escape(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        dispatch_tool(tmp_path, "read_file", {"path": "../outside"})


@pytest.mark.asyncio
async def test_coding_turn_finish(tmp_path: Path) -> None:
    calls = {"n": 0}

    async def fake_chat(**kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            tc = SimpleNamespace(
                id="1",
                function=SimpleNamespace(
                    name="write_file",
                    arguments='{"path":"x.txt","content":"ok"}',
                ),
            )
            msg = SimpleNamespace(content=None, tool_calls=[tc])
            return SimpleNamespace(choices=[SimpleNamespace(message=msg)])
        tc = SimpleNamespace(
            id="2",
            function=SimpleNamespace(
                name="finish",
                arguments='{"summary":"added x.txt"}',
            ),
        )
        msg = SimpleNamespace(content=None, tool_calls=[tc])
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

    result = await run_coding_turn(
        repo=tmp_path,
        prompt="add x.txt",
        api_key="sk-test",
        base_url="https://openrouter.ai/api/v1",
        model="test",
        chat_create=fake_chat,
    )
    assert isinstance(result, ActResult)
    assert result.ok is True
    assert result.summary == "added x.txt"
    assert (tmp_path / "x.txt").read_text() == "ok"
