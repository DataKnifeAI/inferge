from __future__ import annotations

import logging

from slashbay.board.models import CardCreate
from slashbay.board.service import BoardService
from slashbay.config import Settings
from slashbay.jobs.queue import JobsQueue, issue_ref
from slashbay.state.models import Run, RunStatus
from slashbay.state.store import Store
from slashbay.triage.models import TriageAction
from slashbay.triage.providers import TriageProvider
from slashbay.webhooks.events import IssueEvent, repo_allowed

log = logging.getLogger(__name__)

LABEL = {
    TriageAction.actionable: "slashbay:queued",
    TriageAction.needs_info: "slashbay:needs-info",
    TriageAction.skip: "slashbay:skipped",
}

QUEUED_COMMENT = "queued for a warm worker"


class Herald:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        triage: TriageProvider,
        publisher,
        queue: JobsQueue,
        board: BoardService | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.triage = triage
        self.publisher = publisher
        self.queue = queue
        self.board = board

    async def handle(self, issue: IssueEvent | None, *, delivery_id: str = "") -> Run | None:
        if issue is None:
            return None
        run = self.queue.reserve(Run(issue=issue_ref(issue), delivery_id=delivery_id))
        # Another delivery already reserved / finished this issue.
        if run.status not in {RunStatus.received}:
            return run

        if not repo_allowed(issue.full_name, self.settings.allowlist_patterns()):
            run.status = RunStatus.ignored
            run.error = f"repo {issue.full_name} not allowlisted"
            return self.store.put(run)
        if issue.action.lower() not in self.settings.trigger_event_set():
            run.status = RunStatus.ignored
            run.error = f"action {issue.action!r} not in trigger set"
            return self.store.put(run)
        required = self.settings.trigger_label.strip()
        if required and required not in issue.labels:
            run.status = RunStatus.ignored
            run.error = f"missing trigger label {required!r}"
            return self.store.put(run)

        result = await self.triage.triage(issue)
        # Retries during triage should hit the reserved row, not insert a twin.
        again = self.queue.existing(delivery_id=delivery_id, issue_key=run.issue.key)
        if again is not None and again.id != run.id:
            return again
        if again is not None and again.status is not RunStatus.received:
            return again

        run.triage = result
        run.status = RunStatus.triaged

        if result.action is TriageAction.skip:
            run.status = RunStatus.skipped
        elif result.action is TriageAction.needs_info:
            run.status = RunStatus.needs_info
        elif result.start_workspace or result.action is TriageAction.actionable:
            self._scout_idea(issue)
            run = await self.queue.enqueue(run, issue)

        self.store.put(run)
        await self._publish(issue, run)
        return self.store.put(run)

    def _scout_idea(self, issue: IssueEvent) -> None:
        """Forge scout: actionable issues become Ideas (steerer still promotes Ready)."""
        if self.board is None:
            return
        try:
            card = self.board.create(
                CardCreate(
                    title=issue.title.strip() or f"{issue.full_name}#{issue.number}",
                    outcome=(issue.body or "")[:2000],
                    repo=issue.full_name,
                    acceptance="",
                    priority=3,
                    source="forge",
                    issue_url=issue.url,
                    links={"platform": issue.platform},
                )
            )
            log.info("board idea from forge card=%s issue=%s", card.id, issue.url)
        except Exception:  # noqa: BLE001 — scout must not break intake
            log.exception("board scout failed for %s", issue.url)

    async def _publish(self, issue: IssueEvent, run: Run) -> None:
        if run.status is RunStatus.ignored:
            return
        if run.status is RunStatus.queued:
            comment = QUEUED_COMMENT
            if "queued" in run.commented_keys():
                return
        else:
            comment = (run.triage.comment if run.triage else "") or run.error
        if comment:
            await self.publisher.comment(issue, comment)
            if run.status is RunStatus.queued:
                run.mark_commented("queued")
        label = LABEL.get(run.triage.action) if run.triage else None
        if run.status is RunStatus.failed:
            label = "slashbay:failed"
        if label:
            await self.publisher.label(issue, [label])
        if run.status not in {
            RunStatus.failed,
            RunStatus.queued,
            RunStatus.claimed,
            RunStatus.cloning,
            RunStatus.agent_running,
            RunStatus.done,
        }:
            run.status = RunStatus.commented
