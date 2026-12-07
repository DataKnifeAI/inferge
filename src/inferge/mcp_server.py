"""Minimal MCP stdio server for the Inferge work board.

Exposes board + assist tools so Cursor, Hermes, or other MCP clients can
list/create/promote/cancel work and draft Ideas without wrapping Cursor as
the coding worker.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from typing import Any

from inferge.assist import ChatBody, ChatMessage, GenerateBody, chat_assist, generate_tasks
from inferge.board.models import BoardColumn, CardCreate, CardPromote
from inferge.board.service import BoardService
from inferge.board.store import build_board_store
from inferge.config import get_settings
from inferge.repos import list_allowlisted_repos


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


TOOLS = [
    {
        "name": "board_list",
        "description": "List Inferge board cards, optionally filtered by column.",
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
        "name": "board_list_repos",
        "description": "List allowlisted GitHub repos for task/repo pickers.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "board_create_idea",
        "description": "Create an Ideas card on the Inferge board.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "outcome": {"type": "string"},
                "repo": {"type": "string"},
                "acceptance": {"type": "string"},
                "priority": {"type": "integer"},
                "verify_path": {"type": "string"},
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
    {
        "name": "board_cancel",
        "description": "Cancel a board card (Done/cancelled).",
        "inputSchema": {
            "type": "object",
            "properties": {"card_id": {"type": "string"}},
            "required": ["card_id"],
        },
    },
    {
        "name": "board_generate_tasks",
        "description": (
            "Draft task suggestions from a freeform directive (does not create cards). "
            "Operator/agent should call board_accept_tasks to drop selected Ideas."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "repo": {"type": "string"},
                "count": {"type": "integer", "default": 4},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "board_chat",
        "description": (
            "Freya-style intake chat when detail is thin. Returns reply, interview "
            "question chips, and optional task drafts (ready=true when tasks are solid)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "message": {"type": "string"},
                "repo": {"type": "string"},
                "history": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "role": {"type": "string"},
                            "content": {"type": "string"},
                        },
                    },
                },
            },
            "required": ["message"],
        },
    },
    {
        "name": "board_accept_tasks",
        "description": "Accept task drafts as Ideas cards (batch create).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tasks": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "outcome": {"type": "string"},
                            "acceptance": {"type": "string"},
                            "repo": {"type": "string"},
                            "priority": {"type": "integer"},
                            "verify_path": {"type": "string"},
                        },
                        "required": ["title"],
                    },
                },
            },
            "required": ["tasks"],
        },
    },
]


def _call_tool(name: str, arguments: dict[str, Any]) -> Any:
    settings = get_settings()
    svc = BoardService(build_board_store(settings.state_dsn))
    if name == "board_list":
        col = BoardColumn(arguments["column"]) if arguments.get("column") else None
        cards = svc.list(column=col, limit=int(arguments.get("limit") or 50))
        return [c.model_dump(mode="json") for c in cards]
    if name == "board_list_repos":
        return _run(list_allowlisted_repos(settings))
    if name == "board_create_idea":
        links: dict[str, str] = {}
        verify = str(arguments.get("verify_path") or "").strip()
        if verify:
            links["verify_path"] = verify
        card = svc.create(
            CardCreate(
                title=str(arguments["title"]),
                outcome=str(arguments.get("outcome") or ""),
                repo=str(arguments.get("repo") or ""),
                acceptance=str(arguments.get("acceptance") or ""),
                priority=int(arguments.get("priority") or 3),
                source="mcp",
                links=links,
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
    if name == "board_cancel":
        return svc.cancel(str(arguments["card_id"])).model_dump(mode="json")
    if name == "board_generate_tasks":
        tasks = _run(
            generate_tasks(
                settings,
                GenerateBody(
                    prompt=str(arguments["prompt"]),
                    repo=str(arguments.get("repo") or ""),
                    count=int(arguments.get("count") or 4),
                ),
            )
        )
        return {"tasks": [t.model_dump() for t in tasks]}
    if name == "board_chat":
        history_raw = arguments.get("history") or []
        history: list[ChatMessage] = []
        if isinstance(history_raw, list):
            for turn in history_raw[-12:]:
                if not isinstance(turn, dict):
                    continue
                history.append(
                    ChatMessage(
                        role=str(turn.get("role") or "user"),
                        content=str(turn.get("content") or ""),
                    )
                )
        return _run(
            chat_assist(
                settings,
                ChatBody(
                    message=str(arguments["message"]),
                    history=history,
                    repo=str(arguments.get("repo") or ""),
                ),
            )
        )
    if name == "board_accept_tasks":
        raw_tasks = arguments.get("tasks")
        if not isinstance(raw_tasks, list) or not raw_tasks:
            raise ValueError("tasks required")
        created: list[dict[str, Any]] = []
        for item in raw_tasks[:12]:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            links = {}
            verify = str(item.get("verify_path") or "").strip()
            if verify:
                links["verify_path"] = verify
            card = svc.create(
                CardCreate(
                    title=title,
                    outcome=str(item.get("outcome") or ""),
                    repo=str(item.get("repo") or ""),
                    acceptance=str(item.get("acceptance") or ""),
                    priority=max(1, min(5, int(item.get("priority") or 3))),
                    source="mcp",
                    links=links,
                )
            )
            created.append(card.model_dump(mode="json"))
        return {"cards": created}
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
    transport = (os.environ.get("MCP_TRANSPORT") or "stdio").strip().lower()
    if transport in {"http", "streamable-http", "sse"}:
        from inferge.mcp_http import main as http_main

        http_main()
        return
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
                        "serverInfo": {"name": "inferge-board", "version": "0.3.0"},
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
