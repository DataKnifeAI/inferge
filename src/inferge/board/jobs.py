"""Bridge Ready board cards into the warm-worker job queue."""

from __future__ import annotations

import logging

from inferge.board.models import BoardColumn, Card
from inferge.config import Settings
from inferge.dispatch.contract import DispatchPlan, build_dispatch_plan
from inferge.jobs.models import JobView
from inferge.jobs.queue import job_view, snapshot_issue
from inferge.state.models import IssueRef, Run, RunStatus
from inferge.state.store import Store
from inferge.webhooks.events import IssueEvent

log = logging.getLogger(__name__)

_TERMINAL = {
    RunStatus.done,
    RunStatus.failed,
    RunStatus.ignored,
    RunStatus.skipped,
    RunStatus.needs_info,
    RunStatus.commented,
}


def _git_url_for_card(card: Card, settings: Settings) -> str:
    if settings.workspace_git_url:
        return settings.workspace_git_url
    if card.links.get("git_url"):
        return card.links["git_url"]
    if card.issue_url and "github.com" in card.issue_url:
        # https://github.com/org/repo/issues/1 → https://github.com/org/repo.git
        parts = card.issue_url.rstrip("/").split("/")
        if len(parts) >= 5:
            return f"https://github.com/{parts[3]}/{parts[4]}.git"
    if "/" in card.repo:
        return f"https://github.com/{card.repo}.git"
    return ""


def _issue_from_card(card: Card, git_url: str) -> IssueEvent:
    owner, repo = ("DataKnifeAI", "inferge")
    if "/" in card.repo:
        owner, repo = card.repo.split("/", 1)
    number = 0
    if card.issue_url and "/issues/" in card.issue_url:
        try:
            number = int(card.issue_url.rstrip("/").split("/")[-1])
        except ValueError:
            number = 0
    prompt_body = (
        f"Board card {card.id} ({card.column.value})\n"
        f"Outcome: {card.outcome}\n"
        f"Acceptance: {card.acceptance}\n\n"
        f"{card.extra.get('harden_prompt') or ''}"
    ).strip()
    return IssueEvent(
        platform="github",
        action="opened",
        owner=owner,
        repo=repo,
        number=number or abs(hash(card.id)) % 1_000_000,
        title=card.title,
        body=prompt_body,
        url=card.issue_url or f"board://{card.id}",
        clone_url=git_url,
        labels=("inferge:board", f"source:{card.source}"),
    )


def _park_exhausted(card: Card, *, reason: str) -> None:
    card.column = BoardColumn.learn
    card.claimed_by = ""
    card.extra["attempt_exhausted"] = True
    card.extra["parked_reason"] = reason


def enqueue_job_for_card(
    *,
    card: Card,
    store: Store,
    settings: Settings,
    worker: str,
) -> JobView | None:
    """Create a claimed job for a board card so workers can act → verify → complete.

    Pulseblade-style guards:
    - never resurrect a terminal run (that was the OpenRouter burn loop)
    - per-card attempt cap → park in Learn instead of reclaiming forever
    """
    attempts = int(card.extra.get("attempt_count") or 0)
    max_attempts = max(1, int(settings.card_max_attempts))
    if attempts >= max_attempts:
        log.warning(
            "card %s attempt_count=%s >= max=%s; parking",
            card.id,
            attempts,
            max_attempts,
        )
        _park_exhausted(card, reason="max_attempts")
        return None

    if card.job_id:
        existing = store.get(card.job_id)
        if existing is not None and existing.status not in _TERMINAL:
            existing.claimed_by = worker
            if existing.status is RunStatus.queued:
                existing.status = RunStatus.claimed
            store.put(existing)
            card.claimed_by = worker
            return job_view(existing)
        # Terminal or missing — start a fresh attempt below.
        card.job_id = ""

    git_url = _git_url_for_card(card, settings)
    issue = _issue_from_card(card, git_url)
    run = Run(
        issue=IssueRef(
            platform=issue.platform,
            owner=issue.owner,
            repo=issue.repo,
            number=issue.number,
            url=issue.url,
        ),
        status=RunStatus.claimed,
        claimed_by=worker,
        delivery_id=f"board:{card.id}:{attempts + 1}",
    )
    plan = build_dispatch_plan(
        issue, run_id=run.id, workspace_name=worker, settings=settings
    )
    if card.extra.get("harden_prompt"):
        plan.env["INFERGE_PROMPT"] = str(card.extra["harden_prompt"])
        plan.env["INFERGE_HARDEN"] = "1"
    verify = card.links.get("verify_path") or settings.verify_command
    plan.verify_command = verify
    plan.env["INFERGE_VERIFY_COMMAND"] = verify
    plan.env["INFERGE_BOARD_CARD"] = card.id
    run.extra["dispatch"] = plan.model_dump()
    run.extra["issue"] = snapshot_issue(issue)
    run.extra["board_card_id"] = card.id
    run.extra["attempt"] = attempts + 1
    store.put(run)
    card.job_id = run.id
    card.claimed_by = worker
    card.extra["attempt_count"] = attempts + 1
    return job_view(run)


def dispatch_plan_from_run(run: Run) -> DispatchPlan:
    return DispatchPlan.model_validate(run.extra.get("dispatch") or {})
