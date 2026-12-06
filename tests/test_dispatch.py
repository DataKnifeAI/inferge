from __future__ import annotations

from slashbay.config import Settings
from slashbay.dispatch.contract import build_dispatch_plan
from slashbay.webhooks.events import IssueEvent


def test_dispatch_plan_uses_slashbay_worker() -> None:
    issue = IssueEvent(
        platform="github",
        action="opened",
        owner="DataKnifeAI",
        repo="slashbay",
        number=4,
        title="Add healthz",
        body="Return JSON status ok.",
        url="https://github.com/DataKnifeAI/slashbay/issues/4",
        clone_url="https://github.com/DataKnifeAI/slashbay.git",
    )
    settings = Settings(verify_command="make verify", coder_template="slashbay-worker")
    plan = build_dispatch_plan(issue, run_id="abc123", workspace_name="w1", settings=settings)
    assert plan.command[0:2] == ["slashbay-worker", "run"]
    assert plan.verify_command == "make verify"
    assert plan.template == "slashbay-worker"
    assert "cursor_api_key" not in plan.rich_parameters
    assert plan.env["SLASHBAY_DISPATCH"] == "1"
    assert plan.env["SLASHBAY_RUN_ID"] == "abc123"
    assert plan.env["SLASHBAY_VERIFY_COMMAND"] == "make verify"
    assert "MUST run `make verify`" in plan.env["SLASHBAY_PROMPT"]
