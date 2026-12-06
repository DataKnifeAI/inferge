"""Minimal MCP stdio server for the Slashbay work board.

Exposes board list/create/promote/hold tools so Cursor/Hermes can steer
without wrapping Cursor as the coding worker.
"""

from __future__ import annotations

import json
import sys
from typing import Any

from slashbay.board.models import BoardColumn, CardCreate, CardPromote
from slashbay.board.service import BoardService
from slashbay.board.store import build_board_store
from slashbay.config import get_settings


def _svc() -> BoardService:
    settings = get_settings()
    return BoardService(build_board_store(settings.state_dsn))


TOOLS = [
    {
        "name": "board_list",
        "description": "List Slashbay board cards, optionally filtered by column.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "column": {
                    "type": "string",
                    "enum": [c.value for c in BoardColumn],
                },
                "limit": {"type": "integer", "default": 50},
            },
        },
    },
    {
        "name": "board_create_idea",
        "description": "Create an Ideas card on the Slashbay board.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "outcome": {"type": "string"},
                "repo": {"type": "string"},
                "acceptance": {"type": "string"},
                "priority": {"type": "integer"},
            },
            "required": ["title"],
        },
    },
    {
        "name": "board_promote",
        "description": "Promote an Ideas card to Ready (requires acceptance, repo, verify_path).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "card_id": {"type": "string"},
                "acceptance": {"type": "string"},
                "repo": {"type": "string"},
                "verify_path": {"type": "string"},
            },
            "required": ["card_id", "acceptance", "repo", "verify_path"],
        },
    },
    {
        "name": "board_hold",
        "description": "Send a card back to Ideas.",
        "inputSchema": {
            "type": "object",
            "properties": {"card_id": {"type": "string"}},
            "required": ["card_id"],
        },
    },
]


def _call_tool(name: str, arguments: dict[str, Any]) -> Any:
    svc = _svc()
    if name == "board_list":
        col = BoardColumn(arguments["column"]) if arguments.get("column") else None
        cards = svc.list(column=col, limit=int(arguments.get("limit") or 50))
        return [c.model_dump(mode="json") for c in cards]
    if name == "board_create_idea":
        card = svc.create(
            CardCreate(
                title=str(arguments["title"]),
                outcome=str(arguments.get("outcome") or ""),
                repo=str(arguments.get("repo") or ""),
                acceptance=str(arguments.get("acceptance") or ""),
                priority=int(arguments.get("priority") or 3),
                source="mcp",
            )
        )
        return card.model_dump(mode="json")
    if name == "board_promote":
        card = svc.promote(
            str(arguments["card_id"]),
            CardPromote(
                acceptance=str(arguments["acceptance"]),
                repo=str(arguments["repo"]),
                verify_path=str(arguments["verify_path"]),
            ),
        )
        return card.model_dump(mode="json")
    if name == "board_hold":
        return svc.hold(str(arguments["card_id"])).model_dump(mode="json")
    raise ValueError(f"unknown tool: {name}")


def _respond(msg_id: Any, result: Any) -> None:
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": result}) + "\n")
    sys.stdout.flush()


def _error(msg_id: Any, code: int, message: str) -> None:
    sys.stdout.write(
        json.dumps(
            {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}
        )
        + "\n"
    )
    sys.stdout.flush()


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        msg_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {}
        try:
            if method == "initialize":
                _respond(
                    msg_id,
                    {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "slashbay-board", "version": "0.2.0"},
                    },
                )
            elif method == "notifications/initialized":
                continue
            elif method == "tools/list":
                _respond(msg_id, {"tools": TOOLS})
            elif method == "tools/call":
                name = params.get("name")
                arguments = params.get("arguments") or {}
                result = _call_tool(str(name), arguments)
                _respond(
                    msg_id,
                    {
                        "content": [
                            {"type": "text", "text": json.dumps(result, indent=2)}
                        ]
                    },
                )
            elif method == "ping":
                _respond(msg_id, {})
            else:
                _error(msg_id, -32601, f"method not found: {method}")
        except Exception as exc:  # noqa: BLE001
            _error(msg_id, -32000, str(exc))


if __name__ == "__main__":
    main()
