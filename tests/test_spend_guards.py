"""Pulseblade-inspired spend / reclaim guards."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from inferge.app import create_app
from inferge.board.jobs import enqueue_job_for_card
from inferge.board.models import BoardColumn, Card, CardCreate, CardPromote
from inferge.board.service import BoardService
from inferge.board.store import MemoryBoardStore
from inferge.config import Settings
from inferge.spend import act_hour_blocked, count_act_runs_last_hour
from inferge.state.models import IssueRef, Run, RunStatus
from inferge.state.store import MemoryStore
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
        "card_max_attempts": 2,
        "max_act_runs_per_hour": 6,
    }
    values.update(overrides)
    return Settings(**values)


def _ready_card(svc: BoardService) -> Card:
    card = svc.create(
        CardCreate(
            title="Smoke",
            outcome="noop",
            repo="DataKnifeAI/inferge",
            source="human",
        )
    )
    return svc.promote(
        card.id,
        CardPromote(
            acceptance="make verify green",
            repo="DataKnifeAI/inferge",
            verify_path="make verify",
        ),
    )


def test_enqueue_does_not_resurrect_terminal_job() -> None:
    store = MemoryStore()
    board = BoardService(MemoryBoardStore())
    settings = _settings()
    card = _ready_card(board)
    claimed = board.claim_ready("w1")
    assert claimed is not None
    first = enqueue_job_for_card(
        card=claimed, store=store, settings=settings, worker="w1"
    )
    assert first is not None
    run = store.get(first.id)
    assert run is not None
    run.status = RunStatus.failed
    store.put(run)

    # Failure path would put card back Ready; claim again must mint a new run.
    claimed.column = BoardColumn.ready
    board.store.put(claimed)
    again = board.claim_ready("w2")
    assert again is not None
    second = enqueue_job_for_card(
        card=again, store=store, settings=settings, worker="w2"
    )
    assert second is not None
    assert second.id != first.id
    assert again.extra.get("attempt_count") == 2


def test_enqueue_parks_when_attempts_exhausted() -> None:
    store = MemoryStore()
    board = BoardService(MemoryBoardStore())
    settings = _settings(card_max_attempts=1)
    card = _ready_card(board)
    claimed = board.claim_ready("w1")
    assert claimed is not None
    assert (
        enqueue_job_for_card(card=claimed, store=store, settings=settings, worker="w1")
        is not None
    )
    claimed.column = BoardColumn.ready
    board.store.put(claimed)
    again = board.claim_ready("w2")
    assert again is not None
    assert (
        enqueue_job_for_card(card=again, store=store, settings=settings, worker="w2")
        is None
    )
    assert again.column is BoardColumn.learn
    assert again.extra.get("attempt_exhausted") is True


def test_act_hour_cap_blocks_board_claim() -> None:
    settings = _settings(max_act_runs_per_hour=1)
    client = TestClient(create_app(settings))
    created = client.post(
        "/v1/board/cards",
        json={
            "title": "One",
            "outcome": "x",
            "repo": "DataKnifeAI/inferge",
            "source": "human",
        },
    ).json()
    client.post(
        f"/v1/board/cards/{created['id']}/promote",
        json={
            "acceptance": "ok",
            "repo": "DataKnifeAI/inferge",
            "verify_path": "make verify",
        },
    )
    first = client.get(
        "/v1/board/claim",
        params={"worker": "w1"},
        headers={"Authorization": f"Bearer {WORKER_TOKEN}"},
    )
    assert first.status_code == 200

    created2 = client.post(
        "/v1/board/cards",
        json={
            "title": "Two",
            "outcome": "y",
            "repo": "DataKnifeAI/inferge",
            "source": "human",
        },
    ).json()
    client.post(
        f"/v1/board/cards/{created2['id']}/promote",
        json={
            "acceptance": "ok",
            "repo": "DataKnifeAI/inferge",
            "verify_path": "make verify",
        },
    )
    second = client.get(
        "/v1/board/claim",
        params={"worker": "w2"},
        headers={"Authorization": f"Bearer {WORKER_TOKEN}"},
    )
    assert second.status_code == 204


def test_count_act_runs_last_hour() -> None:
    store = MemoryStore()
    now = datetime.now(UTC)
    for i, age in enumerate([10, 30, 90]):
        store.put(
            Run(
                issue=IssueRef(
                    platform="github",
                    owner="DataKnifeAI",
                    repo="inferge",
                    number=i,
                ),
                status=RunStatus.done,
                created_at=now - timedelta(minutes=age),
            )
        )
    assert count_act_runs_last_hour(store, now=now) == 2
    assert act_hour_blocked(store, limit=2, now=now)
    assert act_hour_blocked(store, limit=3, now=now) is None
