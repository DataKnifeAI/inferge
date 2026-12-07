from __future__ import annotations

from fastapi.testclient import TestClient

from inferge.app import create_app
from inferge.assist import _heuristic_chat, _heuristic_tasks
from inferge.config import Settings
from inferge.mcp_server import TOOLS, _call_tool
from tests.conftest import GITHUB_SECRET, GITLAB_TOKEN


def _settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "dry_run": True,
        "state_dsn": "memory://",
        "repo_allowlist": "DataKnifeAI/*",
        "github_webhook_secret": GITHUB_SECRET,
        "gitlab_webhook_token": GITLAB_TOKEN,
        "openai_api_key": "",
        "openrouter_api_key": "",
    }
    values.update(overrides)
    return Settings(**values)


def test_heuristic_chat_asks_when_thin() -> None:
    out = _heuristic_chat("help?", repo="")
    assert out["ready"] is False
    assert out["questions"]
    assert out["tasks"] == []


def test_heuristic_chat_drafts_when_rich() -> None:
    out = _heuristic_chat(
        "Harden Tang verify on inferge and document dry-run spend guards",
        repo="DataKnifeAI/inferge",
    )
    assert out["ready"] is True
    assert out["tasks"]


def test_assist_chat_and_generate_http() -> None:
    client = TestClient(create_app(_settings()))
    chat = client.post(
        "/v1/board/assist/chat",
        json={"message": "not sure what to do"},
    )
    assert chat.status_code == 200
    body = chat.json()
    assert "reply" in body
    assert body["ready"] is False

    gen = client.post(
        "/v1/board/assist/generate",
        json={
            "prompt": "Add spend guards and fix reclaim loop on inferge",
            "repo": "DataKnifeAI/inferge",
            "count": 3,
        },
    )
    assert gen.status_code == 200
    tasks = gen.json()["tasks"]
    assert 1 <= len(tasks) <= 3

    accepted = client.post(
        "/v1/board/assist/accept",
        json={"tasks": tasks[:2]},
    )
    assert accepted.status_code == 200
    assert len(accepted.json()["cards"]) == 2

    repos = client.get("/v1/board/repos")
    assert repos.status_code == 200
    assert any(
        (r.get("full_name") or "").startswith("DataKnifeAI/")
        for r in repos.json()["repos"]
    )


def test_board_ui_includes_chat_dock() -> None:
    client = TestClient(create_app(_settings()))
    html = client.get("/board").text
    assert 'id="chatFab"' in html
    assert 'id="chatDock"' in html
    assert "Forge from prompt" in html


def test_mcp_tools_include_chat_and_repos() -> None:
    names = {t["name"] for t in TOOLS}
    assert {
        "board_list",
        "board_list_repos",
        "board_create_idea",
        "board_promote",
        "board_hold",
        "board_cancel",
        "board_generate_tasks",
        "board_chat",
        "board_accept_tasks",
    } <= names

    from unittest.mock import patch

    settings = _settings(state_dsn="sqlite:////tmp/inferge-mcp-test.db")
    with patch("inferge.mcp_server.get_settings", return_value=settings):
        chat = _call_tool("board_chat", {"message": "help me plan work"})
        assert chat["ready"] is False
        drafted = _call_tool(
            "board_generate_tasks",
            {"prompt": "Fix reclaim burn and document guards", "count": 2},
        )
        assert drafted["tasks"]
        accepted = _call_tool("board_accept_tasks", {"tasks": drafted["tasks"]})
        assert accepted["cards"]
        listed = _call_tool("board_list", {"limit": 10})
        assert len(listed) >= 1
        repos = _call_tool("board_list_repos", {})
        assert repos


def test_heuristic_tasks_splits() -> None:
    tasks = _heuristic_tasks(
        "Harden verify\nDocument spend guards",
        repo="DataKnifeAI/inferge",
        count=4,
    )
    assert len(tasks) >= 2
