from __future__ import annotations

from fastapi.testclient import TestClient

from slashbay.app import create_app
from slashbay.board.models import BoardColumn, CardCreate, CardPromote
from slashbay.board.service import BoardService
from slashbay.board.store import MemoryBoardStore
from slashbay.config import Settings
from tests.conftest import GITHUB_SECRET, GITLAB_TOKEN

WORKER_TOKEN = "worker-test-token"


def _settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "dry_run": True,
        "state_dsn": "memory://",
        "repo_allowlist": "DataKnifeAI/*",
        "github_webhook_secret": GITHUB_SECRET,
        "gitlab_webhook_token": GITLAB_TOKEN,
        "worker_token": WORKER_TOKEN,
        "openai_api_key": "",
        "openrouter_api_key": "",
    }
    values.update(overrides)
    return Settings(**values)


def test_board_ui_served() -> None:
    client = TestClient(create_app(_settings()))
    response = client.get("/board")
    assert response.status_code == 200
    assert "Slashbay board" in response.text


def test_board_create_promote_claim() -> None:
    client = TestClient(create_app(_settings()))
    created = client.post(
        "/v1/board/cards",
        json={
            "title": "Harden webhook dedupe",
            "outcome": "No duplicate jobs on retry",
            "repo": "DataKnifeAI/slashbay",
            "source": "human",
        },
    )
    assert created.status_code == 200
    card = created.json()
    assert card["column"] == "Ideas"
    card_id = card["id"]

    bad = client.post(
        f"/v1/board/cards/{card_id}/promote",
        json={"acceptance": "tests pass"},
    )
    assert bad.status_code == 400

    promoted = client.post(
        f"/v1/board/cards/{card_id}/promote",
        json={
            "acceptance": "pytest green; no duplicate enqueue",
            "repo": "DataKnifeAI/slashbay",
            "verify_path": "make verify",
        },
    )
    assert promoted.status_code == 200
    assert promoted.json()["column"] == "Ready"

    claimed = client.get(
        "/v1/board/claim",
        params={"worker": "w1"},
        headers={"Authorization": f"Bearer {WORKER_TOKEN}"},
    )
    assert claimed.status_code == 200
    payload = claimed.json()
    assert payload["card"]["column"] == "Claimed"
    assert payload["card"]["claimed_by"] == "w1"
    assert payload["job"]["id"]
    assert payload["job"]["git_url"].endswith("slashbay.git")
    assert payload["job"]["command"][0] == "slashbay-worker"
    assert payload["job"]["verify_command"] == "make verify"

    empty = client.get(
        "/v1/board/claim",
        params={"worker": "w2"},
        headers={"Authorization": f"Bearer {WORKER_TOKEN}"},
    )
    assert empty.status_code == 204


def test_board_store_keeps_absolute_sqlite_path(tmp_path) -> None:
    from slashbay.board.store import SqliteBoardStore, build_board_store

    db = tmp_path / "slashbay.db"
    store = build_board_store(f"sqlite:///{db}")
    assert isinstance(store, SqliteBoardStore)
    assert store._path == str(tmp_path / "slashbay.board.db")

    abs_store = build_board_store(f"sqlite:////{str(tmp_path).lstrip('/')}/runs.db")
    assert abs_store._path == str(tmp_path / "runs.board.db")


def test_board_service_promote_rules() -> None:
    svc = BoardService(MemoryBoardStore())
    card = svc.create(
        CardCreate(title="Adopt tang", repo="DataKnifeAI/pulseblade", source="tang")
    )
    assert card.column is BoardColumn.ideas
    try:
        svc.promote(card.id, CardPromote(acceptance="ok", repo="DataKnifeAI/pulseblade"))
        raise AssertionError("expected verify_path required")
    except Exception as exc:
        assert "verify_path" in str(exc.detail)
    ready = svc.promote(
        card.id,
        CardPromote(
            acceptance="make verify green",
            repo="DataKnifeAI/pulseblade",
            verify_path="make verify",
        ),
    )
    assert ready.column is BoardColumn.ready
