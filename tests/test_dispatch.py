from __future__ import annotations

from inferge.config import Settings
from inferge.dispatch.contract import build_dispatch_plan
from inferge.webhooks.events import IssueEvent


def test_dispatch_plan_uses_inferge_worker() -> None:
    issue = IssueEvent(
        platform="github",
        action="opened",
        owner="DataKnifeAI",
        repo="inferge",
        number=4,
        title="Add healthz",
        body="Return JSON status ok.",
        url="https://github.com/DataKnifeAI/inferge/issues/4",
        clone_url="https://github.com/DataKnifeAI/inferge.git",
    )
    settings = Settings(verify_command="make verify", coder_template="inferge-worker")
    plan = build_dispatch_plan(issue, run_id="abc123", workspace_name="w1", settings=settings)
    assert plan.command[0:2] == ["inferge-worker", "run"]
    assert plan.verify_command == "make verify"
    assert plan.template == "inferge-worker"
    assert "cursor_api_key" not in plan.rich_parameters
    assert plan.env["INFERGE_DISPATCH"] == "1"
    assert plan.env["INFERGE_RUN_ID"] == "abc123"
    assert plan.env["INFERGE_VERIFY_COMMAND"] == "make verify"
    assert "MUST run `make verify`" in plan.env["INFERGE_PROMPT"]
