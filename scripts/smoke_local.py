#!/usr/bin/env python3
"""Local RSI smoke: board + job claim/complete verify gate (heuristic triage)."""

from __future__ import annotations

import hashlib
import hmac
import json
import sys

from fastapi.testclient import TestClient

from inferge.app import create_app
from inferge.config import Settings

WORKER = "smoke-worker"
TOKEN = "smoke-token"
GITHUB_SECRET = "github-test-secret"


def github_signature(body: bytes, secret: str = GITHUB_SECRET) -> str:
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def main() -> int:
    settings = Settings(
        dry_run=True,
        state_dsn="memory://",
        worker_token=TOKEN,
        github_webhook_secret=GITHUB_SECRET,
        gitlab_webhook_token="gitlab-test-token",
        openai_api_key="",
        openrouter_api_key="",
        require_verify_on_complete=True,
    )
    client = TestClient(create_app(settings))

    health = client.get("/healthz")
    assert health.status_code == 200, health.text

    card = client.post(
        "/v1/board/cards",
        json={
            "title": "Local smoke idea",
            "repo": "DataKnifeAI/inferge",
            "outcome": "prove board + promote",
            "source": "scout",
        },
    ).json()
    promoted = client.post(
        f"/v1/board/cards/{card['id']}/promote",
        json={
            "acceptance": "make verify green",
            "repo": "DataKnifeAI/inferge",
            "verify_path": "make verify",
        },
    )
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["column"] == "Ready"

    payload = {
        "action": "opened",
        "issue": {
            "number": 4242,
            "title": "Smoke webhook enqueue",
            "body": "Enough detail for heuristic actionable triage to queue a job for workers.",
            "html_url": "https://github.com/DataKnifeAI/inferge/issues/4242",
            "labels": [],
        },
        "repository": {
            "full_name": "DataKnifeAI/inferge",
            "clone_url": "https://github.com/DataKnifeAI/inferge.git",
        },
    }
    body = json.dumps(payload).encode()
    wh = client.post(
        "/webhooks/github",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": github_signature(body),
            "X-GitHub-Event": "issues",
            "X-GitHub-Delivery": "smoke-delivery",
        },
    )
    assert wh.status_code == 200 and wh.json().get("accepted"), wh.text

    # Prefer forge job; also prove Ready board → job bridge.
    board_claim = client.get(
        "/v1/board/claim",
        params={"worker": WORKER},
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    assert board_claim.status_code == 200, board_claim.text
    assert board_claim.json()["job"]["command"][0] == "inferge-worker"

    claimed = client.get(
        "/v1/jobs/claim",
        params={"worker": WORKER},
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    assert claimed.status_code == 200, claimed.text
    job = claimed.json()
    assert job["command"][0] == "inferge-worker"
    assert job["verify_command"] == "make verify"

    bad = client.post(
        f"/v1/jobs/{job['id']}/complete",
        headers={"Authorization": f"Bearer {TOKEN}"},
        json={"ok": True, "summary": "no verify", "worker": WORKER},
    )
    assert bad.status_code == 400, bad.text

    good = client.post(
        f"/v1/jobs/{job['id']}/complete",
        headers={"Authorization": f"Bearer {TOKEN}"},
        json={
            "ok": True,
            "summary": "smoke ok",
            "verify_ok": True,
            "verify_output": "ok",
            "worker": WORKER,
        },
    )
    assert good.status_code == 200 and good.json()["status"] == "done", good.text

    board = client.get("/board")
    assert board.status_code == 200 and "Inferge board" in board.text

    print("smoke_local: ok")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except AssertionError as exc:
        print(f"smoke_local: FAIL {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
