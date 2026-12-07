"""OpenAI-compatible coding turn for warm workers.

Tools are repo-scoped: list/read/write files and run shell under the clone root.
Uses the same /v1 protocol as triage (OpenRouter now, Billet later).
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List files under a relative path in the repo.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "default": "."}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a text file relative to the repo root.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Write/overwrite a text file relative to the repo root.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_shell",
            "description": "Run a shell command inside the repo (cwd=repo root).",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "timeout_seconds": {"type": "integer", "default": 120},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "finish",
            "description": "End the coding turn with a short summary of what changed.",
            "parameters": {
                "type": "object",
                "properties": {"summary": {"type": "string"}},
                "required": ["summary"],
            },
        },
    },
]


@dataclass
class ActResult:
    ok: bool
    summary: str
    turns: int
    error: str = ""


def _safe_path(repo: Path, rel: str) -> Path:
    target = (repo / rel).resolve()
    root = repo.resolve()
    if root != target and root not in target.parents:
        raise ValueError(f"path escapes repo: {rel}")
    return target


def _tool_list_dir(repo: Path, path: str = ".") -> str:
    target = _safe_path(repo, path or ".")
    if not target.exists():
        return f"missing: {path}"
    if target.is_file():
        return target.name
    entries = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
    lines = []
    for entry in entries[:200]:
        suffix = "/" if entry.is_dir() else ""
        lines.append(f"{entry.name}{suffix}")
    return "\n".join(lines) or "(empty)"


def _tool_read_file(repo: Path, path: str) -> str:
    target = _safe_path(repo, path)
    if not target.is_file():
        return f"not a file: {path}"
    data = target.read_text(encoding="utf-8", errors="replace")
    if len(data) > 100_000:
        return data[:100_000] + "\n… truncated …"
    return data


def _tool_write_file(repo: Path, path: str, content: str) -> str:
    target = _safe_path(repo, path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return f"wrote {path} ({len(content)} bytes)"


def _tool_run_shell(repo: Path, command: str, timeout_seconds: int = 120) -> str:
    proc = subprocess.run(
        ["bash", "-lc", command],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=max(1, min(timeout_seconds, 600)),
        check=False,
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    if len(out) > 20_000:
        out = out[-20_000:]
    return f"exit={proc.returncode}\n{out}"


def dispatch_tool(repo: Path, name: str, arguments: dict[str, Any]) -> tuple[str, bool]:
    """Returns (result_text, finished). finished True when finish tool called."""
    if name == "list_dir":
        return _tool_list_dir(repo, str(arguments.get("path") or ".")), False
    if name == "read_file":
        return _tool_read_file(repo, str(arguments["path"])), False
    if name == "write_file":
        return _tool_write_file(
            repo, str(arguments["path"]), str(arguments.get("content") or "")
        ), False
    if name == "run_shell":
        return _tool_run_shell(
            repo,
            str(arguments["command"]),
            int(arguments.get("timeout_seconds") or 120),
        ), False
    if name == "finish":
        return str(arguments.get("summary") or "done"), True
    return f"unknown tool: {name}", False


ChatFn = Callable[..., Any]


async def run_coding_turn(
    *,
    repo: Path,
    prompt: str,
    api_key: str,
    base_url: str,
    model: str,
    max_turns: int = 12,
    chat_create: ChatFn | None = None,
) -> ActResult:
    if not api_key:
        return ActResult(
            ok=False,
            summary="",
            turns=0,
            error="no LLM api key (OPENROUTER_API_KEY / OPENAI_API_KEY)",
        )

    if chat_create is None:
        from openai import AsyncOpenAI

        client = AsyncOpenAI(api_key=api_key, base_url=base_url or None)

        async def chat_create(**kwargs: Any) -> Any:
            return await client.chat.completions.create(**kwargs)

    system = (
        "You are inferge-worker, a coding agent for DataKnifeAI repos. "
        "Use tools to inspect and edit the repository. Prefer small focused changes. "
        "Do not invent secrets. When done, call finish with a short summary. "
        "A separate verify step runs after you finish."
    )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system},
        {"role": "user", "content": prompt},
    ]

    summary = ""
    for turn in range(1, max_turns + 1):
        response = await chat_create(
            model=model,
            messages=messages,
            tools=TOOLS,
            tool_choice="auto",
            temperature=0.2,
        )
        message = response.choices[0].message
        tool_calls = getattr(message, "tool_calls", None) or []
        assistant_payload: dict[str, Any] = {"role": "assistant", "content": message.content}
        if tool_calls:
            assistant_payload["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.function.name,
                        "arguments": tc.function.arguments or "{}",
                    },
                }
                for tc in tool_calls
            ]
        messages.append(assistant_payload)

        if not tool_calls:
            summary = (message.content or "").strip() or "no tool calls; stopping"
            return ActResult(ok=True, summary=summary, turns=turn)

        finished = False
        for tc in tool_calls:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            try:
                result, done = dispatch_tool(repo, tc.function.name, args)
            except Exception as exc:  # noqa: BLE001
                result, done = f"tool error: {exc}", False
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": result,
                }
            )
            if done:
                summary = result
                finished = True
        if finished:
            return ActResult(ok=True, summary=summary, turns=turn)

    return ActResult(
        ok=False,
        summary=summary,
        turns=max_turns,
        error=f"max turns ({max_turns}) exceeded without finish",
    )


def llm_settings_from_env() -> tuple[str, str, str, int]:
    api_key = (
        os.environ.get("OPENROUTER_API_KEY", "").strip()
        or os.environ.get("OPENAI_API_KEY", "").strip()
    )
    base_url = os.environ.get("OPENAI_BASE_URL", "https://openrouter.ai/api/v1").strip()
    model = (
        os.environ.get("INFERGE_ACT_MODEL")
        or os.environ.get("SLASHBAY_ACT_MODEL")
        or os.environ.get("INFERGE_TRIAGE_MODEL")
        or os.environ.get("SLASHBAY_TRIAGE_MODEL")
        or "openrouter/auto"
    )
    max_turns = int(
        os.environ.get("INFERGE_ACT_MAX_TURNS")
        or os.environ.get("SLASHBAY_ACT_MAX_TURNS")
        or "12"
    )
    return api_key, base_url, model, max_turns
