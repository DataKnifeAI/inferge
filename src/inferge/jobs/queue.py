from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime

from fastapi import HTTPException

from inferge.coder.client import CoderClient, CoderError
from inferge.config import Settings
from inferge.dispatch.contract import DispatchPlan, build_dispatch_plan
from inferge.jobs.models import CompleteBody, JobView, ProgressBody
from inferge.state.models import IN_FLIGHT, IssueRef, Run, RunStatus, WorkspaceRef
from inferge.state.store import Store
from inferge.webhooks.events import IssueEvent

log = logging.getLogger(__name__)

_HEARTBEATS = {"cloning", "agent_running"}
_TERMINAL = {
    RunStatus.done,
    RunStatus.failed,
    RunStatus.ignored,
    RunStatus.skipped,
    RunStatus.needs_info,
    RunStatus.commented,
}


def snapshot_issue(issue: IssueEvent) -> dict[str, object]:
    return {
        "action": issue.action,
        "title": issue.title,
        "body": issue.body,
        "labels": list(issue.labels),
        "clone_url": issue.clone_url,
        "project_id": issue.project_id,
    }


def issue_event_from_run(run: Run) -> IssueEvent:
    snap = run.extra.get("issue") if isinstance(run.extra.get("issue"), dict) else {}
    labels = snap.get("labels") or []
    return IssueEvent(
        platform=run.issue.platform,
        action=str(snap.get("action") or "opened"),
        owner=run.issue.owner,
        repo=run.issue.repo,
        number=run.issue.number,
        title=str(snap.get("title") or ""),
        body=str(snap.get("body") or ""),
        url=run.issue.url,
        labels=tuple(str(item) for item in labels),
        clone_url=str(snap.get("clone_url") or ""),
        project_id=str(snap.get("project_id") or ""),
    )


def job_view(run: Run) -> JobView:
    plan = DispatchPlan.model_validate(run.extra.get("dispatch") or {})
    return JobView(
        id=run.id,
        run_id=run.id,
        prompt=plan.env.get("INFERGE_PROMPT")
        or plan.env.get("SLASHBAY_PROMPT")
        or (plan.command[2] if len(plan.command) > 2 else ""),
        git_url=plan.git_url,
        issue_url=run.issue.url,
        command=plan.command,
        verify_command=plan.verify_command or "make verify",
    )


class JobsQueue:
    """In-process + DB serialized job queue. Safe with SQLite while replicas=1."""

    def __init__(
        self,
        settings: Settings,
        store: Store,
        publisher,
        coder: CoderClient | None = None,
        learner=None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.publisher = publisher
        self.coder = coder
        self.learner = learner
        self._lock = threading.Lock()

    def existing(self, *, delivery_id: str, issue_key: str) -> Run | None:
        if delivery_id:
            found = self.store.get_by_delivery_id(delivery_id)
            if found is not None:
                return found
        return self.store.get_active_by_issue_key(issue_key)

    def reserve(self, run: Run) -> Run:
        """Persist delivery/issue reservation before slow triage (dedup under lock)."""
        with self._lock:
            existing = self.existing(delivery_id=run.delivery_id, issue_key=run.issue.key)
            if existing is not None:
                return existing
            run.status = RunStatus.received
            return self.store.put(run)

    async def enqueue(self, run: Run, issue: IssueEvent) -> Run:
        with self._lock:
            existing = self.existing(delivery_id=run.delivery_id, issue_key=run.issue.key)
            if existing is not None and existing.id != run.id:
                return existing
            plan = build_dispatch_plan(
                issue, run_id=run.id, workspace_name="", settings=self.settings
            )
            run.extra["dispatch"] = plan.model_dump()
            run.extra["issue"] = snapshot_issue(issue)
            run.status = RunStatus.queued
            if self.store.count_active() > self.settings.max_concurrent:
                log.warning(
                    "queue depth above INFERGE_MAX_CONCURRENT=%s; still enqueueing",
                    self.settings.max_concurrent,
                )
            self.store.put(run)
        await self._maybe_log_coder_capacity()
        return run

    async def _maybe_log_coder_capacity(self) -> None:
        if self.coder is None:
            return
        try:
            workspaces = await self.coder.list_workspaces()
            log.info("coder workspaces visible=%s (capacity check only)", len(workspaces))
        except CoderError:
            log.warning("coder list/health failed; enqueue continues")

    async def claim(self, worker: str) -> JobView | None:
        with self._lock:
            run = self.store.claim_next(worker, self.settings.job_lease_seconds)
            if run is None:
                return None
            run.workspace = WorkspaceRef(
                id=worker,
                name=worker,
                template=self.settings.coder_template or "inferge-worker",
                status="claimed",
            )
            self.store.put(run)
        await self._comment_once(
            run,
            "claimed",
            f"claimed by {worker}",
            labels=["inferge:running"],
        )
        return job_view(run)

    async def progress(self, job_id: str, body: ProgressBody) -> Run:
        with self._lock:
            run = self._require_active_claim(job_id, body.worker_name())
            worker = body.worker_name() or run.claimed_by
            if body.status == "failed":
                run.status = RunStatus.failed
                run.error = body.detail or "worker reported failed"
            elif body.status != "mr_url":
                run.status = RunStatus(body.status)
            if worker:
                run.claimed_by = worker
                run.workspace = WorkspaceRef(
                    id=worker,
                    name=worker,
                    template=self.settings.coder_template or "inferge-worker",
                    status=body.status,
                )
            if body.mr_url:
                run.extra["mr_url"] = body.mr_url
            run.last_progress_at = datetime.now(UTC)
            self.store.put(run)

        if body.status in _HEARTBEATS:
            return run
        if body.status == "claimed":
            name = worker or run.claimed_by or "worker"
            await self._comment_once(
                run, "claimed", f"claimed by {name}", labels=["inferge:running"]
            )
            return run
        if body.status == "mr_url":
            url = body.mr_url or ""
            await self._comment_once(
                run, "mr_url", f"Merge request: {url}" if url else (body.detail or "")
            )
            return run
        if body.status == "failed":
            await self._comment_once(
                run,
                "failed",
                run.error or body.detail or "job failed",
                labels=["inferge:failed"],
            )
        return run

    async def complete(self, job_id: str, body: CompleteBody) -> Run:
        if (
            body.ok
            and self.settings.require_verify_on_complete
            and body.verify_ok is not True
        ):
            raise HTTPException(
                status_code=400,
                detail=(
                    "complete ok=true requires verify_ok=true "
                    f"(run `{self.settings.verify_command}` first)"
                ),
            )

        with self._lock:
            run = self._require_active_claim(job_id, body.worker_name())
            if body.mr_url:
                run.extra["mr_url"] = body.mr_url
            run.extra["verify"] = {
                "ok": body.verify_ok,
                "output": (body.verify_output or "")[:8000],
                "command": body.verify_command or self.settings.verify_command,
            }
            if body.ok:
                run.status = RunStatus.done
                run.error = ""
            else:
                run.status = RunStatus.failed
                run.error = body.error or "job failed"
            run.last_progress_at = datetime.now(UTC)
            self.store.put(run)

        if body.ok:
            summary = body.summary or "done"
            extra = f"\n\n{body.mr_url}" if body.mr_url else ""
            await self._comment_once(run, "done", f"{summary}{extra}", labels=["inferge:done"])
            self._advance_learn_card(run, ok=True, mr_url=body.mr_url)
        else:
            await self._comment_once(
                run,
                "failed",
                body.error or run.error or "job failed",
                labels=["inferge:failed"],
            )
            self._advance_learn_card(run, ok=False, mr_url=body.mr_url)
            if self.learner is not None:
                try:
                    self.learner.on_job_failed(run)
                except Exception:  # noqa: BLE001
                    log.exception("learner failed for job=%s", run.id)
        return run

    def _advance_learn_card(self, run: Run, *, ok: bool, mr_url: str | None) -> None:
        card_id = str(
            run.extra.get("learn_card_id")
            or run.extra.get("board_card_id")
            or ""
        )
        if not card_id or self.learner is None or self.learner.board is None:
            return
        try:
            from inferge.board.models import BoardColumn

            card = self.learner.board.get(card_id)
            if ok:
                card.column = BoardColumn.review if mr_url else BoardColumn.done
                if mr_url:
                    card.links["mr_url"] = mr_url
            elif run.extra.get("learn_card_id"):
                card.column = BoardColumn.learn
            else:
                # Board cards: requeue only while under attempt cap (Pulseblade
                # max_runs_per_resource_per_day analogue). Exhausted → Learn.
                attempts = int(card.extra.get("attempt_count") or 0)
                max_attempts = max(1, int(self.settings.card_max_attempts))
                if attempts >= max_attempts:
                    card.column = BoardColumn.learn
                    card.extra["attempt_exhausted"] = True
                    card.extra["parked_reason"] = "max_attempts"
                    card.claimed_by = ""
                else:
                    card.column = BoardColumn.ready
                    card.claimed_by = ""
            self.learner.board.store.put(card)
        except Exception:  # noqa: BLE001
            log.exception("learn card advance failed card=%s", card_id)

    def _require(self, job_id: str) -> Run:
        run = self.store.get(job_id)
        if run is None:
            raise HTTPException(status_code=404, detail="job not found")
        return run

    def _require_active_claim(self, job_id: str, worker: str | None) -> Run:
        run = self._require(job_id)
        if run.status in _TERMINAL:
            raise HTTPException(
                status_code=409,
                detail=f"job is terminal ({run.status})",
            )
        if run.status not in IN_FLIGHT and run.status is not RunStatus.queued:
            raise HTTPException(
                status_code=409,
                detail=f"job not in claimable lifecycle ({run.status})",
            )
        if not run.claimed_by:
            raise HTTPException(status_code=409, detail="job not claimed")
        if not worker:
            raise HTTPException(status_code=400, detail="worker required")
        if worker != run.claimed_by:
            raise HTTPException(
                status_code=403,
                detail="worker does not hold this job claim",
            )
        return run

    async def _comment_once(
        self,
        run: Run,
        key: str,
        body: str,
        labels: list[str] | None = None,
    ) -> None:
        with self._lock:
            fresh = self.store.get(run.id) or run
            if key in fresh.commented_keys():
                return
            issue = issue_event_from_run(fresh)
        if body:
            await self.publisher.comment(issue, body)
        if labels:
            await self.publisher.label(issue, labels)
        with self._lock:
            fresh = self.store.get(run.id) or run
            if key in fresh.commented_keys():
                return
            fresh.mark_commented(key)
            self.store.put(fresh)


def issue_ref(issue: IssueEvent) -> IssueRef:
    return IssueRef(
        platform=issue.platform,
        owner=issue.owner,
        repo=issue.repo,
        number=issue.number,
        url=issue.url,
    )
