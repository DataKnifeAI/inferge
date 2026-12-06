from __future__ import annotations

import pytest

from slashbay.board.models import BoardColumn, Card
from slashbay.config import Settings
from slashbay.projection import GitHubProjector


@pytest.mark.asyncio
async def test_projector_disabled_noop() -> None:
    settings = Settings(
        board_github_projection=False,
        github_token="tok",
        dry_run=False,
    )
    projector = GitHubProjector(settings)
    card = Card(title="x", column=BoardColumn.ideas)
    assert await projector.project_card(card, event="created") is None
    await projector.aclose()


@pytest.mark.asyncio
async def test_projector_dry_run_disabled() -> None:
    settings = Settings(
        board_github_projection=True,
        github_token="tok",
        dry_run=True,
        board_projection_repo="DataKnifeAI/slashbay",
    )
    projector = GitHubProjector(settings)
    assert projector._enabled is False
    await projector.aclose()
