"""Board assist — Freya-style prompt→tasks and summaries (cheap LLM + fallback)."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from pydantic import BaseModel, Field

from inferge.board.models import Card
from inferge.config import Settings

log = logging.getLogger(__name__)

GENERATE_SYSTEM = """You help DataKnifeAI operators line up Inferge board work for coding agents.
Given a freeform directive, return JSON with key "tasks" (array of objects).
Each task object fields: title, outcome, acceptance, repo (owner/name or empty),
priority (1-5), verify_path (default make verify).
Rules:
- 2 to 5 focused tasks agents can execute in the background
- Prefer concrete acceptance criteria and make verify when unsure
- Only suggest repos in the provided allowlist; leave repo empty if unclear
- priority 1=urgent … 5=low; default 3
- No secrets. No fluff.
"""

SUMMARIZE_SYSTEM = """You summarize an Inferge work board for a human operator.
Return JSON keys: headline (short), summary (3-6 sentences),
focus (array of next actions), risks (optional array).
Be concrete. Mention column counts and blocked/ready work. No secrets.
"""


class TaskSuggestion(BaseModel):
    title: str
    outcome: str = ""
    acceptance: str = ""
    repo: str = ""
    priority: int = Field(default=3, ge=1, le=5)
    verify_path: str = "make verify"


class GenerateBody(BaseModel):
    prompt: str
    repo: str = ""
    count: int = Field(default=4, ge=1, le=8)


class SummarizeBody(BaseModel):
    card_id: str | None = None


class ChatMessage(BaseModel):
    role: str  # user | assistant
    content: str


class ChatBody(BaseModel):
    message: str
    history: list[ChatMessage] = Field(default_factory=list)
    repo: str = ""


CHAT_SYSTEM = """You are Inferge Assist — a Freya-style intake bot for DataKnifeAI's work board.
Help the operator line up coding work for background agents.

Return JSON only with keys:
- reply: short operator-facing message
- questions: array of {id, text, choices[]}
- tasks: array of {title, outcome, acceptance, repo, priority, verify_path}
- ready: boolean

Rules:
- If detail is thin, ask 1-3 multiple-choice questions (chips) before inventing tasks.
- When enough detail exists, set ready=true and propose 1-5 concrete tasks.
- Only suggest repos from the allowlist; leave repo empty if unclear.
- Prefer make verify. No secrets. Keep reply under 80 words.
"""


def _heuristic_chat(message: str, *, repo: str) -> dict[str, Any]:
    text = message.strip()
    low = text.lower()
    if len(text) < 24 or any(
        tok in low for tok in ("help", "not sure", "idk", "?", "what should")
    ):
        return {
            "reply": "Need a bit more signal. Pick a chip or describe the outcome.",
            "questions": [
                {
                    "id": "kind",
                    "text": "What kind of work is this?",
                    "choices": ["bug fix", "feature", "harden verify", "docs/chore"],
                },
                {
                    "id": "scope",
                    "text": "How wide should agents go?",
                    "choices": ["single repo", "a few related repos", "org-wide scan"],
                },
            ],
            "tasks": [],
            "ready": False,
        }
    tasks = _heuristic_tasks(text, repo=repo, count=3)
    return {
        "reply": "Enough to draft tasks. Accept chips to drop Ideas on the board.",
        "questions": [],
        "tasks": [t.model_dump() for t in tasks],
        "ready": True,
    }


def _heuristic_tasks(prompt: str, *, repo: str, count: int) -> list[TaskSuggestion]:
    chunks = [c.strip(" -•\t") for c in re.split(r"[\n;]+|(?:\d+[\).])", prompt) if c.strip()]
    if len(chunks) <= 1:
        chunks = [prompt.strip()]
        # Split on "and" lightly for short directives
        if " and " in prompt.lower() and len(prompt) < 200:
            chunks = [p.strip() for p in re.split(r"\band\b", prompt, flags=re.I) if p.strip()]
    tasks: list[TaskSuggestion] = []
    for i, chunk in enumerate(chunks[:count]):
        title = chunk[:80] if chunk else f"Task {i + 1}"
        tasks.append(
            TaskSuggestion(
                title=title[0].upper() + title[1:] if title else f"Task {i + 1}",
                outcome=chunk,
                acceptance="make verify passes; change is reviewable",
                repo=repo,
                priority=3,
                verify_path="make verify",
            )
        )
    if not tasks:
        tasks.append(
            TaskSuggestion(
                title="Clarify directive",
                outcome=prompt or "Need a clearer goal",
                acceptance="Operator provides acceptance + repo",
                repo=repo,
                priority=2,
            )
        )
    return tasks


def _heuristic_summary(cards: list[Card]) -> dict[str, Any]:
    by: dict[str, int] = {}
    for c in cards:
        by[c.column.value] = by.get(c.column.value, 0) + 1
    ready = by.get("Ready", 0)
    ideas = by.get("Ideas", 0)
    claimed = by.get("Claimed", 0)
    learn = by.get("Learn", 0)
    headline = f"{len(cards)} cards · {ready} ready · {ideas} ideas"
    summary = (
        f"Board holds {len(cards)} directives. "
        f"{ready} Ready for workers, {claimed} Claimed in flight, "
        f"{ideas} Ideas waiting promotion, {learn} in Learn. "
        "Promote Ideas with acceptance + repo + verify path so agents can run."
    )
    focus: list[str] = []
    if ideas:
        focus.append(f"Promote up to {min(ideas, 3)} Ideas with clear acceptance")
    if ready:
        focus.append(f"Leave workers warm — {ready} Ready cards queued")
    if learn:
        focus.append("Triage Learn cards (harden or cancel)")
    if not focus:
        focus.append("Issue a new directive or generate tasks from a prompt")
    risks = []
    if claimed > ready + 2:
        risks.append("More Claimed than Ready — check stuck agent loops")
    return {"headline": headline, "summary": summary, "focus": focus, "risks": risks}


async def generate_tasks(settings: Settings, body: GenerateBody) -> list[TaskSuggestion]:
    prompt = body.prompt.strip()
    if not prompt:
        return []
    if not settings.llm_api_key:
        return _heuristic_tasks(prompt, repo=body.repo.strip(), count=body.count)

    from openai import AsyncOpenAI

    client = AsyncOpenAI(
        api_key=settings.llm_api_key,
        base_url=settings.openai_base_url or None,
    )
    allow = ", ".join(settings.allowlist_patterns())
    user = (
        f"allowlist: {allow}\n"
        f"preferred_repo: {body.repo or '(none)'}\n"
        f"max_tasks: {body.count}\n\n"
        f"directive:\n{prompt}"
    )
    try:
        response = await client.chat.completions.create(
            model=settings.triage_model,
            temperature=0.2,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": GENERATE_SYSTEM},
                {"role": "user", "content": user},
            ],
        )
        raw = json.loads(response.choices[0].message.content or "{}")
        items = raw.get("tasks") if isinstance(raw, dict) else None
        if not isinstance(items, list):
            return _heuristic_tasks(prompt, repo=body.repo.strip(), count=body.count)
        out: list[TaskSuggestion] = []
        for item in items[: body.count]:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            out.append(
                TaskSuggestion(
                    title=title[:120],
                    outcome=str(item.get("outcome") or "")[:500],
                    acceptance=str(item.get("acceptance") or "")[:500],
                    repo=str(item.get("repo") or body.repo or "").strip(),
                    priority=max(1, min(5, int(item.get("priority") or 3))),
                    verify_path=str(item.get("verify_path") or "make verify").strip()
                    or "make verify",
                )
            )
        return out or _heuristic_tasks(prompt, repo=body.repo.strip(), count=body.count)
    except Exception:  # noqa: BLE001
        log.exception("assist generate failed; heuristic fallback")
        return _heuristic_tasks(prompt, repo=body.repo.strip(), count=body.count)


async def chat_assist(settings: Settings, body: ChatBody) -> dict[str, Any]:
    message = body.message.strip()
    if not message:
        return {
            "reply": "Say what you want built, fixed, or hardened.",
            "questions": [],
            "tasks": [],
            "ready": False,
        }
    if not settings.llm_api_key:
        return _heuristic_chat(message, repo=body.repo.strip())

    from openai import AsyncOpenAI

    client = AsyncOpenAI(
        api_key=settings.llm_api_key,
        base_url=settings.openai_base_url or None,
    )
    allow = ", ".join(settings.allowlist_patterns())
    messages: list[dict[str, str]] = [
        {"role": "system", "content": CHAT_SYSTEM},
        {
            "role": "system",
            "content": f"allowlist: {allow}\npreferred_repo: {body.repo or '(none)'}",
        },
    ]
    for turn in body.history[-12:]:
        role = "assistant" if turn.role == "assistant" else "user"
        content = turn.content.strip()
        if content:
            messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": message})
    try:
        response = await client.chat.completions.create(
            model=settings.triage_model,
            temperature=0.3,
            response_format={"type": "json_object"},
            messages=messages,
        )
        raw = json.loads(response.choices[0].message.content or "{}")
        if not isinstance(raw, dict):
            return _heuristic_chat(message, repo=body.repo.strip())
        questions = raw.get("questions") if isinstance(raw.get("questions"), list) else []
        tasks_raw = raw.get("tasks") if isinstance(raw.get("tasks"), list) else []
        tasks: list[dict[str, Any]] = []
        for item in tasks_raw[:5]:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            tasks.append(
                TaskSuggestion(
                    title=title[:120],
                    outcome=str(item.get("outcome") or "")[:500],
                    acceptance=str(item.get("acceptance") or "")[:500],
                    repo=str(item.get("repo") or body.repo or "").strip(),
                    priority=max(1, min(5, int(item.get("priority") or 3))),
                    verify_path=str(item.get("verify_path") or "make verify").strip()
                    or "make verify",
                ).model_dump()
            )
        clean_q = []
        for q in questions[:3]:
            if not isinstance(q, dict):
                continue
            text = str(q.get("text") or "").strip()
            if not text:
                continue
            choices = [str(c) for c in (q.get("choices") or []) if str(c).strip()][:6]
            clean_q.append(
                {
                    "id": str(q.get("id") or f"q{len(clean_q)+1}"),
                    "text": text[:200],
                    "choices": choices,
                }
            )
        return {
            "reply": str(raw.get("reply") or "")[:500]
            or "Standing by for more detail.",
            "questions": clean_q,
            "tasks": tasks,
            "ready": bool(raw.get("ready")) and bool(tasks),
        }
    except Exception:  # noqa: BLE001
        log.exception("assist chat failed; heuristic fallback")
        return _heuristic_chat(message, repo=body.repo.strip())


async def summarize_board(settings: Settings, cards: list[Card]) -> dict[str, Any]:
    if not settings.llm_api_key:
        return _heuristic_summary(cards)

    from openai import AsyncOpenAI

    client = AsyncOpenAI(
        api_key=settings.llm_api_key,
        base_url=settings.openai_base_url or None,
    )
    lines = []
    for c in cards[:80]:
        lines.append(
            f"- [{c.column.value}] p{c.priority} {c.repo or '—'} :: {c.title}"
            f" :: {(c.outcome or '')[:80]}"
        )
    try:
        response = await client.chat.completions.create(
            model=settings.triage_model,
            temperature=0.2,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": SUMMARIZE_SYSTEM},
                {"role": "user", "content": "Board:\n" + "\n".join(lines) or "(empty)"},
            ],
        )
        raw = json.loads(response.choices[0].message.content or "{}")
        if not isinstance(raw, dict):
            return _heuristic_summary(cards)
        return {
            "headline": str(raw.get("headline") or "")[:160]
            or _heuristic_summary(cards)["headline"],
            "summary": str(raw.get("summary") or "")[:2000],
            "focus": [str(x) for x in (raw.get("focus") or [])][:6],
            "risks": [str(x) for x in (raw.get("risks") or [])][:6],
        }
    except Exception:  # noqa: BLE001
        log.exception("assist summarize failed; heuristic fallback")
        return _heuristic_summary(cards)
