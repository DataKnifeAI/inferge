from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

ProgressStatus = Literal["claimed", "cloning", "agent_running", "mr_url", "failed"]


class JobView(BaseModel):
    """Body returned by GET /v1/jobs/claim."""

    id: str
    run_id: str
    prompt: str
    git_url: str
    issue_url: str
    command: list[str] = Field(default_factory=list)
    verify_command: str = "make verify"


class ProgressBody(BaseModel):
    status: ProgressStatus
    detail: str | None = None
    mr_url: str | None = None
    # Preferred identity for warm workers. ``workspace`` kept for older pullers.
    worker: str | None = None
    workspace: str | None = None

    def worker_name(self) -> str | None:
        name = (self.worker or self.workspace or "").strip()
        return name or None


class CompleteBody(BaseModel):
    ok: bool
    summary: str | None = None
    mr_url: str | None = None
    error: str | None = None
    # Workers must set verify_ok when reporting success (enforced by settings).
    verify_ok: bool | None = None
    verify_output: str | None = None
    verify_command: str | None = None
    worker: str | None = None
    workspace: str | None = None

    def worker_name(self) -> str | None:
        name = (self.worker or self.workspace or "").strip()
        return name or None

    @model_validator(mode="after")
    def _ok_implies_verify_reported(self) -> CompleteBody:
        # Soft check only; hard gate is in JobsQueue.complete using settings.
        return self
