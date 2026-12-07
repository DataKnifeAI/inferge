from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field


class BoardColumn(StrEnum):
    ideas = "Ideas"
    ready = "Ready"
    claimed = "Claimed"
    verify = "Verify"
    review = "Review"
    learn = "Learn"
    done = "Done"


class Card(BaseModel):
    id: str = Field(default_factory=lambda: uuid4().hex)
    title: str
    outcome: str = ""
    repo: str = ""
    acceptance: str = ""
    priority: int = Field(default=3, ge=1, le=5)
    column: BoardColumn = BoardColumn.ideas
    source: str = "human"  # human | forge | ci | pulseblade | tang | scout
    issue_url: str = ""
    claimed_by: str = ""
    job_id: str = ""
    links: dict[str, str] = Field(default_factory=dict)
    extra: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    def touch(self) -> None:
        self.updated_at = datetime.now(UTC)


class CardCreate(BaseModel):
    title: str
    outcome: str = ""
    repo: str = ""
    acceptance: str = ""
    priority: int = Field(default=3, ge=1, le=5)
    source: str = "human"
    issue_url: str = ""
    links: dict[str, str] = Field(default_factory=dict)


class CardPromote(BaseModel):
    """Steerer promote Ideas → Ready. Requires acceptance + repo (+ verify path)."""

    acceptance: str | None = None
    repo: str | None = None
    verify_path: str | None = None  # e.g. make verify / tang verify present
