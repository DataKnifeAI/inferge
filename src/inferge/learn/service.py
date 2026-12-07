from __future__ import annotations

import hashlib
import logging
from datetime import UTC, datetime

from inferge.board.models import BoardColumn, Card, CardCreate
from inferge.board.service import BoardService
from inferge.config import Settings
from inferge.dispatch.contract import build_dispatch_plan
from inferge.jobs.queue import JobsQueue, issue_ref, snapshot_issue
from inferge.state.models import Run, RunStatus
from inferge.webhooks.events import IssueEvent

log = logging.getLogger(__name__)


class Learner:
    """On red verify / failed jobs: Learn card + harden job enqueue (budgeted)."""

    def __init__(
        self,
        board: BoardService | None,
        *,
        settings: Settings | None = None,
        queue: JobsQueue | None = None,
    ) -> None:
        self.board = board
        self.settings = settings
        self.queue = queue

    def on_job_failed(self, run: Run) -> Card | None:
        if self.board is None:
            return None
        # Do not recurse: harden jobs themselves failing should not spawn endlessly.
        if run.extra.get("learn_card_id") or run.delivery_id.startswith("harden:"):
            log.info("skip learner recursion for harden run=%s", run.id)
            return None

        verify = run.extra.get("verify") if isinstance(run.extra.get("verify"), dict) else {}
        output = str(verify.get("output") or run.error or "")
        command = str(verify.get("command") or "make verify")
        fingerprint = hashlib.sha256(
            f"{run.issue.key}:{command}:{output[:500]}".encode()
        ).hexdigest()[:16]
        quiet = max(0, int(getattr(self.settings, "learn_quiet_secs", 3600) or 0))
        now = datetime.now(UTC)
        for card in self.board.list(limit=200):
            if card.extra.get("learn_fingerprint") != fingerprint:
                continue
            if card.column in {
                BoardColumn.ideas,
                BoardColumn.learn,
                BoardColumn.ready,
                BoardColumn.claimed,
                BoardColumn.verify,
                BoardColumn.review,
            }:
                log.info("learner dedupe hit fingerprint=%s card=%s", fingerprint, card.id)
                return card
            # Pulseblade REPEAT_QUIET: same failure fingerprint in Done stays quiet.
            if quiet and card.column is BoardColumn.done:
                updated = card.updated_at
                if updated.tzinfo is None:
                    updated = updated.replace(tzinfo=UTC)
                if (now - updated).total_seconds() < quiet:
                    log.info(
                        "learner quiet window fingerprint=%s card=%s",
                        fingerprint,
                        card.id,
                    )
                    return card

        title = f"Harden verify: {run.issue.owner}/{run.issue.repo}#{run.issue.number}"
        outcome = (
            "Encode this failure as a Tang pack check (failing + passing case). "
            "Do not only comment — add a lint/test."
        )
        acceptance = f"`{command}` catches the regression; project verify gate is green."
        harden_prompt = (
            "You are running tang-harden for DataKnifeAI.\n"
            "Turn the verify failure below into a durable check in this repository.\n"
            "Add a minimal failing case and a passing case (pytest/ruff/clippy/etc).\n"
            "Do not add long prose warnings; the check is the documentation.\n"
            "Stay in-repo. After edits: create branch inferge/harden-<short>, commit, "
            "push, and open a GitHub PR with `gh pr create` (or the API). "
            "Include the PR URL in your finish summary.\n\n"
            f"issue: {run.issue.url}\n"
            f"command: {command}\n\n"
            f"verify output:\n{output[:3000]}"
        )
        card = self.board.create(
            CardCreate(
                title=title,
                outcome=outcome,
                repo=f"{run.issue.owner}/{run.issue.repo}",
                acceptance=acceptance,
                priority=2,
                source="learner",
                issue_url=run.issue.url,
                links={
                    "verify_command": command,
                    "job_id": run.id,
                    "verify_path": command,
                },
            )
        )
        card.column = BoardColumn.learn
        card.extra["learn_fingerprint"] = fingerprint
        card.extra["verify_output"] = output[:4000]
        card.extra["harden_prompt"] = harden_prompt
        card.extra["budget_day"] = datetime.now(UTC).strftime("%Y-%m-%d")
        card = self.board.store.put(card)

        if (
            self.queue is not None
            and self.settings is not None
            and self._within_budget()
        ):
            try:
                harden_run = self._enqueue_harden_job(run, harden_prompt, card.id)
                card.extra["harden_run_id"] = harden_run.id
                card.column = BoardColumn.ready
                card = self.board.store.put(card)
            except Exception:  # noqa: BLE001
                log.exception("harden enqueue failed for learn card=%s", card.id)
        else:
            log.warning("learner budget/queue unavailable; Learn card only id=%s", card.id)
        return card

    def _enqueue_harden_job(self, failed: Run, prompt: str, card_id: str) -> Run:
        assert self.queue is not None
        assert self.settings is not None
        snap = failed.extra.get("issue") if isinstance(failed.extra.get("issue"), dict) else {}
        clone_url = str(snap.get("clone_url") or "") or (
            f"https://github.com/{failed.issue.owner}/{failed.issue.repo}.git"
        )
        issue = IssueEvent(
            platform=failed.issue.platform,
            action="opened",
            owner=failed.issue.owner,
            repo=failed.issue.repo,
            number=failed.issue.number,
            title=f"[harden] {failed.issue.owner}/{failed.issue.repo}#{failed.issue.number}",
            body=prompt,
            url=failed.issue.url,
            clone_url=clone_url,
            labels=("inferge:learn",),
            project_id=str(snap.get("project_id") or ""),
        )
        run = Run(
            issue=issue_ref(issue),
            status=RunStatus.queued,
            delivery_id=f"harden:{card_id}:{failed.id}",
        )
        plan = build_dispatch_plan(
            issue, run_id=run.id, workspace_name="", settings=self.settings
        )
        plan.env["INFERGE_PROMPT"] = prompt
        plan.env["INFERGE_LEARN_CARD"] = card_id
        plan.env["INFERGE_HARDEN"] = "1"
        # Prompt in JobView comes from env; keep command dispatch generic.
        run.extra["dispatch"] = plan.model_dump()
        run.extra["issue"] = snapshot_issue(issue)
        run.extra["learn_card_id"] = card_id
        run.extra["parent_run_id"] = failed.id
        self.queue.store.put(run)
        return run

    def _within_budget(self) -> bool:
        if self.settings is None or self.board is None:
            return False
        day = datetime.now(UTC).strftime("%Y-%m-%d")
        used = 0
        for card in self.board.list(limit=500):
            if (
                card.source == "learner"
                and card.extra.get("budget_day") == day
                and card.extra.get("harden_run_id")
            ):
                used += 1
        return used < self.settings.learner_daily_budget
