from __future__ import annotations

from slashbay.board.models import BoardColumn
from slashbay.board.service import BoardService
from slashbay.board.store import MemoryBoardStore
from slashbay.config import Settings
from slashbay.jobs.queue import JobsQueue
from slashbay.learn.service import Learner
from slashbay.state.models import IssueRef, Run, RunStatus
from slashbay.state.store import MemoryStore
from slashbay.webhooks.events import IssueEvent


class RecordingPublisher:
    async def comment(self, issue: IssueEvent, body: str) -> None:
        return None

    async def label(self, issue: IssueEvent, labels: list[str]) -> None:
        return None


def test_learner_creates_learn_card_and_dedupes() -> None:
    board = BoardService(MemoryBoardStore())
    learner = Learner(board, settings=Settings(learner_daily_budget=5))
    run = Run(
        issue=IssueRef(
            platform="github",
            owner="DataKnifeAI",
            repo="slashbay",
            number=9,
            url="https://github.com/DataKnifeAI/slashbay/issues/9",
        ),
        status=RunStatus.failed,
        error="verify failed",
        extra={"verify": {"ok": False, "command": "make verify", "output": "boom"}},
    )
    first = learner.on_job_failed(run)
    assert first is not None
    assert first.column is BoardColumn.learn
    assert "harden_prompt" in first.extra
    second = learner.on_job_failed(run)
    assert second is not None
    assert second.id == first.id
    assert len(board.list()) == 1


def test_learner_enqueues_harden_job_within_budget() -> None:
    board = BoardService(MemoryBoardStore())
    settings = Settings(learner_daily_budget=5, require_verify_on_complete=True)
    store = MemoryStore()
    queue = JobsQueue(settings, store, RecordingPublisher())
    learner = Learner(board, settings=settings, queue=queue)
    queue.learner = learner
    run = Run(
        issue=IssueRef(
            platform="github",
            owner="DataKnifeAI",
            repo="slashbay",
            number=12,
            url="https://github.com/DataKnifeAI/slashbay/issues/12",
        ),
        status=RunStatus.failed,
        error="verify failed",
        extra={
            "verify": {"ok": False, "command": "make verify", "output": "boom"},
            "issue": {
                "clone_url": "https://github.com/DataKnifeAI/slashbay.git",
                "title": "x",
                "body": "y",
                "labels": [],
                "action": "opened",
                "project_id": "",
            },
        },
    )
    card = learner.on_job_failed(run)
    assert card is not None
    assert card.column is BoardColumn.ready
    assert card.extra.get("harden_run_id")
    harden = store.get(card.extra["harden_run_id"])
    assert harden is not None
    assert harden.status is RunStatus.queued
    assert harden.extra.get("learn_card_id") == card.id
    assert "tang-harden" in harden.extra["dispatch"]["env"]["SLASHBAY_PROMPT"]


def test_learner_skips_recursion_on_harden_run() -> None:
    board = BoardService(MemoryBoardStore())
    learner = Learner(board, settings=Settings())
    run = Run(
        issue=IssueRef(
            platform="github",
            owner="DataKnifeAI",
            repo="slashbay",
            number=13,
            url="https://github.com/DataKnifeAI/slashbay/issues/13",
        ),
        status=RunStatus.failed,
        delivery_id="harden:abc:def",
        extra={"learn_card_id": "abc"},
    )
    assert learner.on_job_failed(run) is None
