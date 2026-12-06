from __future__ import annotations

from fastapi.testclient import TestClient

from slashbay.app import create_app
from slashbay.config import Settings
from tests.conftest import GITHUB_SECRET, GITLAB_TOKEN

WORKER_TOKEN = "worker-test-token"


def test_scout_posts_idea() -> None:
    settings = Settings(
        dry_run=True,
        state_dsn="memory://",
        worker_token=WORKER_TOKEN,
        github_webhook_secret=GITHUB_SECRET,
        gitlab_webhook_token=GITLAB_TOKEN,
        openai_api_key="",
        openrouter_api_key="",
    )
    client = TestClient(create_app(settings))
    response = client.post(
        "/v1/scouts/pulseblade/ideas",
        headers={"Authorization": f"Bearer {WORKER_TOKEN}"},
        json={
            "title": "Disk filling on node-a",
            "outcome": "GitOps PVC size bump",
            "repo": "DataKnifeAI/gitops-dev",
            "priority": 2,
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["column"] == "Ideas"
    assert body["source"] == "pulseblade"
