"""List allowlisted GitHub repos for board pickers."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from inferge.config import Settings
from inferge.webhooks.events import repo_allowed

log = logging.getLogger(__name__)

# Offline / no-token fallback so the picker is never empty in dry-run labs.
_FALLBACK = (
    "DataKnifeAI/inferge",
    "DataKnifeAI/tang",
    "DataKnifeAI/billet",
    "DataKnifeAI/bolster",
    "DataKnifeAI/hamon",
    "DataKnifeAI/pulseblade",
    "DataKnifeAI/freya",
    "DataKnifeAI/freya-api",
    "DataKnifeAI/freya-web",
    "DataKnifeAI/gitops-dev",
    "DataKnifeAI/agent-skills",
    "DataKnifeAI/agent-workspace",
)


def _orgs_from_allowlist(patterns: list[str]) -> list[str]:
    orgs: list[str] = []
    for pat in patterns:
        if "/" not in pat:
            continue
        org = pat.split("/", 1)[0].strip()
        if org and org not in orgs:
            orgs.append(org)
    return orgs


async def list_allowlisted_repos(settings: Settings) -> list[dict[str, Any]]:
    """Return `{full_name, description, private}` for picker UI."""
    patterns = settings.allowlist_patterns()
    concrete = [p for p in patterns if "/" in p and not p.endswith("/*")]
    if concrete:
        return [{"full_name": name, "description": "", "private": False} for name in concrete]

    if not settings.github_token:
        log.warning("GITHUB_TOKEN unset; using fallback repo catalog")
        return [
            {"full_name": name, "description": "", "private": False}
            for name in _FALLBACK
            if repo_allowed(name, patterns)
        ]

    repos: list[dict[str, Any]] = []
    seen: set[str] = set()
    async with httpx.AsyncClient(
        base_url=settings.github_api_url.rstrip("/"),
        headers={
            "Authorization": f"Bearer {settings.github_token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        timeout=30.0,
    ) as client:
        for org in _orgs_from_allowlist(patterns) or ["DataKnifeAI"]:
            page = 1
            while page <= 5:
                response = await client.get(
                    f"/orgs/{org}/repos",
                    params={"per_page": 100, "page": page, "type": "all", "sort": "updated"},
                )
                if response.status_code != 200:
                    log.warning("github list repos org=%s status=%s", org, response.status_code)
                    break
                batch = response.json()
                if not isinstance(batch, list) or not batch:
                    break
                for item in batch:
                    name = str(item.get("full_name") or "")
                    if not name or name in seen:
                        continue
                    if not repo_allowed(name, patterns):
                        continue
                    seen.add(name)
                    repos.append(
                        {
                            "full_name": name,
                            "description": str(item.get("description") or "")[:160],
                            "private": bool(item.get("private")),
                        }
                    )
                if len(batch) < 100:
                    break
                page += 1

    if not repos:
        repos = [
            {"full_name": name, "description": "", "private": False}
            for name in _FALLBACK
            if repo_allowed(name, patterns)
        ]
    repos.sort(key=lambda r: r["full_name"].lower())
    return repos
