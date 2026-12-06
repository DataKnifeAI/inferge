from __future__ import annotations

from fastapi import HTTPException

from slashbay.board.models import BoardColumn, Card, CardCreate, CardPromote
from slashbay.board.store import BoardStore


class BoardService:
    """Steer surface: scouts post Ideas; steerer promotes Ready; workers claim Ready."""

    def __init__(self, store: BoardStore) -> None:
        self.store = store

    def create(self, body: CardCreate) -> Card:
        card = Card(
            title=body.title.strip(),
            outcome=body.outcome.strip(),
            repo=body.repo.strip(),
            acceptance=body.acceptance.strip(),
            priority=body.priority,
            source=body.source.strip() or "human",
            issue_url=body.issue_url.strip(),
            links=dict(body.links),
            column=BoardColumn.ideas,
        )
        if not card.title:
            raise HTTPException(status_code=400, detail="title required")
        return self.store.put(card)

    def get(self, card_id: str) -> Card:
        card = self.store.get(card_id)
        if card is None:
            raise HTTPException(status_code=404, detail="card not found")
        return card

    def list(self, *, column: BoardColumn | None = None, limit: int = 200) -> list[Card]:
        return self.store.list(column=column, limit=limit)

    def promote(self, card_id: str, body: CardPromote) -> Card:
        card = self.get(card_id)
        if card.column is not BoardColumn.ideas:
            raise HTTPException(
                status_code=400,
                detail=f"only Ideas can be promoted (column={card.column.value})",
            )
        if body.acceptance is not None:
            card.acceptance = body.acceptance.strip()
        if body.repo is not None:
            card.repo = body.repo.strip()
        if body.verify_path is not None:
            card.links["verify_path"] = body.verify_path.strip()

        if not card.acceptance:
            raise HTTPException(status_code=400, detail="acceptance required to promote")
        if not card.repo:
            raise HTTPException(status_code=400, detail="repo required to promote")
        verify = card.links.get("verify_path") or body.verify_path
        if not verify:
            raise HTTPException(
                status_code=400,
                detail="verify_path required to promote (e.g. make verify)",
            )
        card.links["verify_path"] = verify
        card.column = BoardColumn.ready
        return self.store.put(card)

    def claim_ready(self, worker: str) -> Card | None:
        """Atomic-ish claim of highest-priority Ready card for a warm worker."""
        ready = self.store.list(column=BoardColumn.ready, limit=50)
        if not ready:
            return None
        card = ready[0]
        card.column = BoardColumn.claimed
        card.claimed_by = worker
        return self.store.put(card)

    def move(self, card_id: str, column: BoardColumn, *, worker: str | None = None) -> Card:
        card = self.get(card_id)
        card.column = column
        if worker:
            card.claimed_by = worker
        if column is BoardColumn.ideas:
            card.claimed_by = ""
        return self.store.put(card)

    def hold(self, card_id: str) -> Card:
        """Send card back to Ideas (steerer hold)."""
        return self.move(card_id, BoardColumn.ideas)

    def cancel(self, card_id: str) -> Card:
        card = self.get(card_id)
        card.column = BoardColumn.done
        card.extra["cancelled"] = True
        return self.store.put(card)
