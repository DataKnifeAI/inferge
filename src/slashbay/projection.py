"""Optional GitHub projection of board cards (visibility only — board remains SoT)."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from slashbay.board.models import Card
from slashbay.config import Settings

log = logging.getLogger(__name__)


class GitHubProjector:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._enabled = bool(
            settings.board_github_projection
            and settings.github_token
            and not settings.dry_run
        )
        self._repo = (settings.board_projection_repo or "").strip()
        self._client = httpx.AsyncClient(
            base_url=settings.github_api_url.rstrip("/"),
            headers={
                "Authorization": f"Bearer {settings.github_token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            timeout=20.0,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def project_card(self, card: Card, *, event: str) -> str | None:
        """Create or comment on a tracking issue. Returns issue URL if any."""
        if not self._enabled or not self._repo:
            return None
        if "/" not in self._repo:
            log.warning("board_projection_repo must be owner/name")
            return None
        owner, repo = self._repo.split("/", 1)
        existing = card.links.get("projection_issue") or card.issue_url
        body = (
            f"**Slashbay board projection** (`{event}`)\n\n"
            f"- column: `{card.column.value}`\n"
            f"- source: `{card.source}`\n"
            f"- repo: `{card.repo or '—'}`\n"
            f"- priority: `{card.priority}`\n"
            f"- card: `{card.id}`\n\n"
            f"{card.outcome or card.acceptance or ''}"
        )
        try:
            if existing and "github.com" in existing and "/issues/" in existing:
                number = existing.rstrip("/").split("/")[-1]
                await self._client.post(
                    f"/repos/{owner}/{repo}/issues/{number}/comments",
                    json={"body": body},
                )
                return existing
            response = await self._client.post(
                f"/repos/{owner}/{repo}/issues",
                json={
                    "title": f"[board] {card.title}"[:200],
                    "body": body,
                    "labels": ["slashbay:board"],
                },
            )
            response.raise_for_status()
            data: dict[str, Any] = response.json()
            url = str(data.get("html_url") or "")
            if url:
                card.links["projection_issue"] = url
            return url or None
        except Exception:  # noqa: BLE001 — projection must not break board
            log.exception("github projection failed card=%s", card.id)
            return None


def build_projector(settings: Settings) -> GitHubProjector | None:
    if not settings.board_github_projection:
        return None
    return GitHubProjector(settings)
