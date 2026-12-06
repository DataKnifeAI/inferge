"""Idea scouts — external systems post Ideas only (never skip Ready)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from slashbay.board.models import CardCreate
from slashbay.board.service import BoardService
from slashbay.config import Settings
from slashbay.jobs.auth import verify_worker_bearer
from slashbay.scouts_tang import scan_tang_gaps

ALLOWED_SOURCES = {"ci", "pulseblade", "tang", "scout", "human", "forge", "learner"}


class TangScanBody(BaseModel):
    repos: list[str] = Field(default_factory=list)


def build_scouts_router(board: BoardService, settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/v1/scouts", tags=["scouts"])

    @router.post("/{source}/ideas")
    async def post_idea(
        source: str,
        body: CardCreate,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        verify_worker_bearer(authorization, settings.worker_token)
        source_norm = source.strip().lower()
        if source_norm not in ALLOWED_SOURCES:
            raise HTTPException(
                status_code=400,
                detail=f"unknown scout source (allowed: {sorted(ALLOWED_SOURCES)})",
            )
        payload = body.model_copy(update={"source": source_norm})
        if not payload.title.strip():
            raise HTTPException(status_code=400, detail="title required")
        card = board.create(payload)
        return card.model_dump(mode="json")

    @router.post("/tang/scan")
    async def tang_scan(
        body: TangScanBody,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        verify_worker_bearer(authorization, settings.worker_token)
        repos = body.repos or settings.allowlist_patterns()
        # Expand owner/* is not supported here — require explicit owner/name list.
        concrete = [r for r in repos if "/" in r and not r.endswith("/*")]
        if not concrete:
            raise HTTPException(
                status_code=400,
                detail="repos must be explicit owner/name entries (no wildcards)",
            )
        try:
            results = await scan_tang_gaps(settings, board, repos=concrete)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"results": results}

    return router
