"""Tang gap scout — find allowlisted repos missing a verify gate."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from slashbay.board.models import CardCreate
from slashbay.board.service import BoardService
from slashbay.config import Settings

log = logging.getLogger(__name__)


async def scan_tang_gaps(
    settings: Settings,
    board: BoardService,
    *,
    repos: list[str],
) -> list[dict[str, Any]]:
    """Check GitHub for Makefile verify / .tang/manifest.yml; post Ideas for gaps."""
    if not settings.github_token:
        raise ValueError("GITHUB_TOKEN required for tang gap scout")
    results: list[dict[str, Any]] = []
    async with httpx.AsyncClient(
        base_url=settings.github_api_url.rstrip("/"),
        headers={
            "Authorization": f"Bearer {settings.github_token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        timeout=30.0,
    ) as client:
        for full in repos:
            full = full.strip()
            if "/" not in full:
                continue
            owner, repo = full.split("/", 1)
            has_makefile = await _has_path(client, owner, repo, "Makefile")
            has_verify = has_makefile and await _makefile_has_verify(
                client, owner, repo
            )
            has_tang = await _has_path(client, owner, repo, ".tang/manifest.yml")
            ok = bool(has_verify or has_tang)
            entry = {
                "repo": full,
                "has_make_verify": has_verify,
                "has_tang_manifest": has_tang,
                "ok": ok,
            }
            if not ok:
                card = board.create(
                    CardCreate(
                        title=f"Adopt Tang verify: {full}",
                        outcome=(
                            "Repo lacks `make verify` / `.tang/manifest.yml`. "
                            "Adopt Tang packs so Slashbay workers have a done gate."
                        ),
                        repo=full,
                        acceptance="`make verify` exists and passes on main",
                        priority=3,
                        source="tang",
                        links={"verify_path": "make verify"},
                    )
                )
                entry["card_id"] = card.id
            results.append(entry)
    return results


async def _has_path(client: httpx.AsyncClient, owner: str, repo: str, path: str) -> bool:
    response = await client.get(f"/repos/{owner}/{repo}/contents/{path}")
    return response.status_code == 200


async def _makefile_has_verify(
    client: httpx.AsyncClient, owner: str, repo: str
) -> bool:
    response = await client.get(f"/repos/{owner}/{repo}/contents/Makefile")
    if response.status_code != 200:
        return False
    data = response.json()
    import base64

    content = base64.b64decode(data.get("content") or "").decode("utf-8", errors="replace")
    return "verify:" in content or "verify :" in content
