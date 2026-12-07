"""Warm worker loop: claim → clone → coding turn → verify → complete."""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from inferge.worker.act import llm_settings_from_env, run_coding_turn
from inferge.worker.client import InfergeClient
from inferge.worker.verify import run_verify

log = logging.getLogger(__name__)

_PR_URL = re.compile(r"https://github\.com/[^\s]+/pull/\d+")


def _clone(git_url: str, dest: Path) -> None:
    subprocess.run(
        ["git", "clone", "--depth", "1", git_url, str(dest)],
        check=True,
        capture_output=True,
        text=True,
    )


async def run_once_async(client: InfergeClient, *, work_root: Path | None = None) -> bool:
    """Claim one job and process it. Returns True if a job was claimed."""
    job = client.claim_any()
    if job is None:
        return False

    job_id = job["id"]
    git_url = job.get("git_url") or ""
    prompt = job.get("prompt") or ""
    verify_command = job.get("verify_command") or os.environ.get(
        "INFERGE_VERIFY_COMMAND", "make verify"
    )
    log.info("claimed job=%s git=%s", job_id, git_url)
    client.progress(job_id, "claimed")

    root = Path(work_root) if work_root else Path(tempfile.mkdtemp(prefix="inferge-worker-"))
    repo_dir = root / "repo"
    try:
        client.progress(job_id, "cloning")
        if not git_url:
            client.complete(job_id, ok=False, error="missing git_url", verify_ok=False)
            return True
        _clone(git_url, repo_dir)
        client.progress(job_id, "agent_running", detail="coding turn")

        api_key, base_url, model, max_turns = llm_settings_from_env()
        dry_run = (
            os.environ.get("INFERGE_DRY_RUN")
            or os.environ.get("SLASHBAY_DRY_RUN")
            or ""
        ).lower() in {"1", "true", "yes"}
        skip_when_dry = (
            os.environ.get("INFERGE_SKIP_ACT_WHEN_DRY_RUN")
            or os.environ.get("SLASHBAY_SKIP_ACT_WHEN_DRY_RUN")
            or "true"
        ).lower() in {"1", "true", "yes"}
        skip_act = (
            os.environ.get("INFERGE_WORKER_SKIP_ACT")
            or os.environ.get("SLASHBAY_WORKER_SKIP_ACT")
            or ""
        ).lower() in {
            "1",
            "true",
            "yes",
        } or (dry_run and skip_when_dry)
        act_summary = ""
        if skip_act or not api_key:
            if not api_key:
                log.warning("no LLM key; skipping coding turn (verify-only)")
            elif dry_run and skip_when_dry:
                log.info("dry_run: skipping coding turn (no OpenRouter spend)")
            act_summary = "skipped coding turn"
        else:
            act = await run_coding_turn(
                repo=repo_dir,
                prompt=prompt,
                api_key=api_key,
                base_url=base_url,
                model=model,
                max_turns=max_turns,
            )
            if not act.ok:
                client.complete(
                    job_id,
                    ok=False,
                    error=act.error or "coding turn failed",
                    summary=act.summary or None,
                    verify_ok=False,
                )
                return True
            act_summary = act.summary

        result = run_verify(repo_dir, preferred=verify_command)
        if not result.ok:
            client.complete(
                job_id,
                ok=False,
                error=f"verify failed ({result.command}) exit={result.returncode}",
                summary=act_summary or None,
                verify_ok=False,
                verify_output=result.output,
                verify_command=result.command,
            )
            return True

        mr_match = _PR_URL.search(act_summary or "")
        client.complete(
            job_id,
            ok=True,
            summary=act_summary or "verify passed",
            mr_url=mr_match.group(0) if mr_match else None,
            verify_ok=True,
            verify_output=result.output,
            verify_command=result.command,
        )
        return True
    except Exception as exc:  # noqa: BLE001 — worker must report failure
        log.exception("job %s failed", job_id)
        try:
            client.complete(job_id, ok=False, error=str(exc), verify_ok=False)
        except Exception:  # noqa: BLE001
            client.progress(job_id, "failed", detail=str(exc))
        return True
    finally:
        if work_root is None:
            shutil.rmtree(root, ignore_errors=True)


def run_once(client: InfergeClient, *, work_root: Path | None = None) -> bool:
    import asyncio

    return asyncio.run(run_once_async(client, work_root=work_root))


def poll_forever(
    client: InfergeClient,
    *,
    idle_sleep: float = 5.0,
) -> None:
    log.info("inferge-worker starting worker=%s", client.worker)
    while True:
        try:
            worked = run_once(client)
        except Exception:  # noqa: BLE001 — stay warm through API blips
            log.exception("inferge-worker poll failed; retrying")
            time.sleep(idle_sleep)
            continue
        if not worked:
            time.sleep(idle_sleep)
