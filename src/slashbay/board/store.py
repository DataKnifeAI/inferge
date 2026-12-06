from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Protocol
from urllib.parse import urlparse

from slashbay.board.models import BoardColumn, Card


class BoardStore(Protocol):
    def put(self, card: Card) -> Card: ...
    def get(self, card_id: str) -> Card | None: ...
    def list(
        self, *, column: BoardColumn | None = None, limit: int = 200
    ) -> list[Card]: ...
    def delete(self, card_id: str) -> bool: ...


class MemoryBoardStore:
    def __init__(self) -> None:
        self._cards: dict[str, Card] = {}

    def put(self, card: Card) -> Card:
        card.touch()
        self._cards[card.id] = card
        return card

    def get(self, card_id: str) -> Card | None:
        return self._cards.get(card_id)

    def list(self, *, column: BoardColumn | None = None, limit: int = 200) -> list[Card]:
        cards = list(self._cards.values())
        if column is not None:
            cards = [c for c in cards if c.column is column]
        cards.sort(key=lambda c: (c.priority, c.created_at))
        return cards[:limit]

    def delete(self, card_id: str) -> bool:
        return self._cards.pop(card_id, None) is not None


class SqliteBoardStore:
    def __init__(self, path: str) -> None:
        self._path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS board_cards (
                    id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    column_name TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._path)
        conn.row_factory = sqlite3.Row
        return conn

    def put(self, card: Card) -> Card:
        card.touch()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO board_cards (id, payload, column_name, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    payload=excluded.payload,
                    column_name=excluded.column_name
                """,
                (
                    card.id,
                    card.model_dump_json(),
                    card.column.value,
                    card.created_at.isoformat(),
                ),
            )
        return card

    def get(self, card_id: str) -> Card | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload FROM board_cards WHERE id = ?", (card_id,)
            ).fetchone()
        if row is None:
            return None
        return Card.model_validate_json(row["payload"])

    def list(self, *, column: BoardColumn | None = None, limit: int = 200) -> list[Card]:
        with self._connect() as conn:
            if column is None:
                rows = conn.execute(
                    "SELECT payload FROM board_cards ORDER BY created_at ASC LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT payload FROM board_cards
                    WHERE column_name = ?
                    ORDER BY created_at ASC LIMIT ?
                    """,
                    (column.value, limit),
                ).fetchall()
        cards = [Card.model_validate_json(row["payload"]) for row in rows]
        cards.sort(key=lambda c: (c.priority, c.created_at))
        return cards[:limit]

    def delete(self, card_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM board_cards WHERE id = ?", (card_id,))
            return cur.rowcount > 0


def build_board_store(state_dsn: str) -> BoardStore:
    if state_dsn.startswith("memory:"):
        return MemoryBoardStore()
    if state_dsn.startswith("sqlite:"):
        parsed = urlparse(state_dsn)
        # sqlite:///./slashbay.db → path; share file, separate table
        path = parsed.path
        if path.startswith("/") and parsed.netloc in ("", "."):
            # sqlite:///./foo → /./foo on some parsers; normalize
            path = path.lstrip("/")
            if path.startswith("./"):
                path = path[2:]
            elif path.startswith("."):
                path = path[1:].lstrip("/") or path
        if not path:
            path = "slashbay.db"
        # Prefer sibling board file next to runs DB when absolute-ish path given
        if path.endswith(".db"):
            board_path = path[:-3] + ".board.db"
        else:
            board_path = path + ".board.db"
        return SqliteBoardStore(board_path)
    # Fallback: in-memory (unknown DSN)
    return MemoryBoardStore()
