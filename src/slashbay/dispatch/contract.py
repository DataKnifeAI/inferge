"""Dispatch contract: warm lightweight Python workers pull jobs and verify.

Slashbay is the queue + board plane. Warm workers (k8s Deployment or host
process) claim jobs and run a coding turn, then must pass ``make verify``
(or ``SLASHBAY_VERIFY_COMMAND``) before complete ok=true.

Cursor CLI and Coder are not on the RSI critical path.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from slashbay.config import Settings
from slashbay.webhooks.events import IssueEvent


class DispatchPlan(BaseModel):
    """Everything a warm worker needs after claiming a job."""

    worker_name: str = ""
    # Legacy alias kept for stored payloads / older pullers.
    workspace_name: str = ""
    template: str = "slashbay-worker"
    git_url: str
    command: list[str]
    verify_command: str = "make verify"
    env: dict[str, str] = Field(default_factory=dict)
    rich_parameters: dict[str, str] = Field(default_factory=dict)
    notes: str = ""


def prompt_for_issue(issue: IssueEvent, *, verify_command: str) -> str:
    return (
        f"Work this {issue.platform} issue in {issue.full_name}.\n"
        f"Issue: {issue.url}\n"
        f"Title: {issue.title}\n\n"
        f"{issue.body}\n\n"
        "Stay inside this repository. Open a focused change.\n"
        f"Before finishing you MUST run `{verify_command}` (or `tang verify` if present) "
        "and only report success when it exits 0. "
        "Do not invent secrets. Comment the result back on the issue."
    )


def build_dispatch_plan(
    issue: IssueEvent,
    *,
    run_id: str,
    workspace_name: str,
    settings: Settings,
) -> DispatchPlan:
    git_url = settings.workspace_git_url or issue.clone_url
    verify_command = settings.verify_command
    prompt = prompt_for_issue(issue, verify_command=verify_command)
    env = {
        "SLASHBAY_DISPATCH": "1",
        "SLASHBAY_RUN_ID": run_id,
        "SLASHBAY_ISSUE_URL": issue.url,
        "SLASHBAY_PROMPT": prompt,
        "SLASHBAY_VERIFY_COMMAND": verify_command,
        "SLASHBAY_GIT_URL": git_url,
        "OPENAI_BASE_URL": settings.openai_base_url,
    }
    # Worker entrypoint: claim payload tells pullers to run the Python worker loop.
    command = ["slashbay-worker", "run", "--run-id", run_id]
    return DispatchPlan(
        worker_name=workspace_name,
        workspace_name=workspace_name,
        template=settings.coder_template or "slashbay-worker",
        git_url=git_url,
        command=command,
        verify_command=verify_command,
        env=env,
        rich_parameters={},
        notes=(
            "Warm slashbay-worker pullers claim this job, apply a coding turn via "
            "OpenAI-compatible /v1, run the verify command, then complete. "
            "Coder/Cursor are not required."
        ),
    )
