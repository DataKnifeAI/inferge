from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest
from starlette.testclient import TestClient

from inferge.mcp_http import InfergeApi, _dump, build_mcp, create_http_app


@pytest.fixture(autouse=True)
def _mcp_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("INFERGE_API_URL", "http://inferge.test")
    monkeypatch.setenv("INFERGE_MCP_ALLOW_UNAUTHENTICATED", "true")
    monkeypatch.setenv(
        "INFERGE_MCP_ALLOWED_HOSTS", "testserver,testserver:*,localhost,127.0.0.1"
    )
    monkeypatch.delenv("INFERGE_MCP_TOKEN", raising=False)
    monkeypatch.delenv("INFERGE_WORKER_TOKEN", raising=False)


def test_healthz() -> None:
    with TestClient(create_http_app()) as client:
        response = client.get("/healthz")
        assert response.status_code == 200
        assert response.json()["service"] == "inferge-mcp"


def test_mcp_requires_bearer_when_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("INFERGE_MCP_ALLOW_UNAUTHENTICATED", "false")
    monkeypatch.setenv("INFERGE_MCP_TOKEN", "secret-mcp")
    with TestClient(create_http_app()) as client:
        denied = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
        assert denied.status_code == 401
        ok_health = client.get("/healthz")
        assert ok_health.status_code == 200


@pytest.mark.asyncio
async def test_build_mcp_tools_call_api() -> None:
    api = InfergeApi("http://inferge.test")
    api._json = AsyncMock(  # type: ignore[method-assign]
        return_value={"cards": [{"id": "c1", "title": "t", "column": "Ideas"}]}
    )
    mcp = build_mcp(api)
    tools = await mcp.list_tools()
    names = {t.name for t in tools}
    assert "board_list" in names
    assert "board_chat" in names
    assert "board_accept_tasks" in names

    # call via registered tool function path
    result = await mcp.call_tool("board_list", {"limit": 10})
    # MCPServer returns CallToolResult-like; stringify covers content
    text = _dump(result) if not isinstance(result, str) else result
    assert "c1" in text or "cards" in text or "Ideas" in text
    await api.aclose()


def test_dump_roundtrip() -> None:
    payload: dict[str, Any] = {"tasks": [{"title": "x"}]}
    assert "title" in _dump(payload)
