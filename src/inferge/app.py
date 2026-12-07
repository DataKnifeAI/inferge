from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

from inferge.assist import (
    ChatBody,
    GenerateBody,
    SummarizeBody,
    chat_assist,
    generate_tasks,
    summarize_board,
)
from inferge.board.jobs import enqueue_job_for_card
from inferge.board.models import BoardColumn, CardCreate, CardPromote
from inferge.board.service import BoardService
from inferge.board.store import build_board_store
from inferge.coder.client import CoderClient
from inferge.comments.publisher import build_publisher
from inferge.config import Settings, get_settings
from inferge.jobs.auth import verify_worker_bearer
from inferge.jobs.models import CompleteBody, ProgressBody
from inferge.jobs.queue import JobsQueue
from inferge.learn.service import Learner
from inferge.projection import build_projector
from inferge.repos import list_allowlisted_repos
from inferge.scouts import build_scouts_router
from inferge.service import Herald
from inferge.spend import act_hour_blocked
from inferge.state.store import build_store
from inferge.triage.providers import build_triage
from inferge.webhooks.events import parse_github_issue_event, parse_gitlab_issue_event
from inferge.webhooks.signatures import verify_github_signature, verify_gitlab_token

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger(__name__)


def _board_html_path() -> Path | None:
    fallback = Path(__file__).resolve().parent / "static" / "board.html"
    return fallback if fallback.is_file() else None


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    store = build_store(settings.state_dsn)
    board = BoardService(build_board_store(settings.state_dsn))
    triage = build_triage(settings)
    publisher = build_publisher(settings)
    coder = None
    if not settings.dry_run and settings.coder_access_url and settings.coder_token:
        coder = CoderClient(settings)

    queue = JobsQueue(settings, store, publisher, coder, learner=None)
    learner = Learner(board, settings=settings, queue=queue)
    queue.learner = learner
    herald = Herald(settings, store, triage, publisher, queue, board=board)
    projector = build_projector(settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        log.info(
            "inferge up dry_run=%s pull_queue=1 board=1 llm_base=%s projection=%s",
            settings.dry_run,
            settings.openai_base_url,
            bool(projector),
        )
        yield
        if coder is not None:
            await coder.aclose()
        if projector is not None:
            await projector.aclose()

    app = FastAPI(
        title="Inferge",
        description=(
            "DataKnifeAI RSI plane: issue herald, work board, and warm-worker pull queue"
        ),
        version="0.2.0",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.store = store
    app.state.board = board
    app.state.herald = herald
    app.state.queue = queue
    app.include_router(build_scouts_router(board, settings))

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/board", response_class=HTMLResponse)
    async def board_page() -> FileResponse:
        path = _board_html_path()
        if path is None:
            raise HTTPException(status_code=404, detail="board UI missing")
        return FileResponse(path)

    @app.post("/webhooks/github")
    async def github_webhook(
        request: Request,
        x_hub_signature_256: str | None = Header(default=None),
        x_github_event: str | None = Header(default=None),
        x_github_delivery: str | None = Header(default=None),
    ) -> JSONResponse:
        body = await request.body()
        if not verify_github_signature(settings.github_webhook_secret, body, x_hub_signature_256):
            raise HTTPException(status_code=401, detail="invalid github signature")
        if x_github_event == "ping":
            return JSONResponse({"accepted": True, "reason": "ping"})
        payload = json.loads(body or b"{}")
        issue = parse_github_issue_event(payload)
        run = await herald.handle(issue, delivery_id=x_github_delivery or "")
        return _run_response(run, ignored_if_none=issue is None)

    @app.post("/webhooks/gitlab")
    async def gitlab_webhook(
        request: Request,
        x_gitlab_token: str | None = Header(default=None),
        x_gitlab_event: str | None = Header(default=None),
        x_gitlab_event_uuid: str | None = Header(default=None),
    ) -> JSONResponse:
        if not verify_gitlab_token(settings.gitlab_webhook_token, x_gitlab_token):
            raise HTTPException(status_code=401, detail="invalid gitlab token")
        payload = await request.json()
        if (x_gitlab_event or "").lower() == "push hook":
            return JSONResponse({"accepted": False, "reason": "ignored event"})
        issue = parse_gitlab_issue_event(payload)
        run = await herald.handle(issue, delivery_id=x_gitlab_event_uuid or "")
        return _run_response(run, ignored_if_none=issue is None)

    @app.get("/v1/jobs/claim")
    async def claim_job(
        worker: str = Query(default=""),
        workspace: str = Query(default=""),
        authorization: str | None = Header(default=None),
        x_inferge_worker: str | None = Header(default=None),
        x_inferge_workspace: str | None = Header(default=None),
    ) -> Response:
        verify_worker_bearer(authorization, settings.worker_token)
        name = (worker or workspace or x_inferge_worker or x_inferge_workspace or "").strip()
        if not name:
            raise HTTPException(status_code=400, detail="worker required")
        capped = act_hour_blocked(store, limit=settings.max_act_runs_per_hour)
        if capped:
            log.warning("job claim held: %s", capped)
            return Response(status_code=204)
        job = await queue.claim(name)
        if job is None:
            return Response(status_code=204)
        return JSONResponse(job.model_dump())

    @app.post("/v1/jobs/{job_id}/progress")
    async def job_progress(
        job_id: str,
        body: ProgressBody,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        verify_worker_bearer(authorization, settings.worker_token)
        run = await queue.progress(job_id, body)
        return {"id": run.id, "status": run.status.value}

    @app.post("/v1/jobs/{job_id}/complete")
    async def job_complete(
        job_id: str,
        body: CompleteBody,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        verify_worker_bearer(authorization, settings.worker_token)
        run = await queue.complete(job_id, body)
        return {"id": run.id, "status": run.status.value, "ok": body.ok}

    @app.get("/v1/board/cards")
    async def list_cards(
        column: str | None = Query(default=None),
        limit: int = Query(default=200, ge=1, le=500),
    ) -> dict[str, Any]:
        col = BoardColumn(column) if column else None
        cards = board.list(column=col, limit=limit)
        return {"cards": [c.model_dump(mode="json") for c in cards]}

    @app.get("/v1/board/repos")
    async def list_repos() -> dict[str, Any]:
        """Allowlisted GitHub repos for pickers (Freya-style catalog)."""
        repos = await list_allowlisted_repos(settings)
        return {"repos": repos}

    @app.post("/v1/board/assist/generate")
    async def assist_generate(body: GenerateBody) -> dict[str, Any]:
        """Prompt → task suggestions (operator accepts chips → Ideas)."""
        if not body.prompt.strip():
            raise HTTPException(status_code=400, detail="prompt required")
        tasks = await generate_tasks(settings, body)
        return {"tasks": [t.model_dump() for t in tasks]}

    @app.post("/v1/board/assist/chat")
    async def assist_chat(body: ChatBody) -> dict[str, Any]:
        """Mini intake chatbot — interview chips + optional task drafts."""
        if not body.message.strip():
            raise HTTPException(status_code=400, detail="message required")
        return await chat_assist(settings, body)

    @app.post("/v1/board/assist/summarize")
    async def assist_summarize(body: SummarizeBody | None = None) -> dict[str, Any]:
        """Board (or one card) briefing for the operator."""
        payload = body or SummarizeBody()
        if payload.card_id:
            card = board.get(payload.card_id)
            cards = [card]
        else:
            cards = board.list(limit=200)
        return await summarize_board(settings, cards)

    @app.post("/v1/board/assist/accept")
    async def assist_accept(body: dict[str, Any]) -> dict[str, Any]:
        """Accept selected generate chips as Ideas (batch create)."""
        raw_tasks = body.get("tasks")
        if not isinstance(raw_tasks, list) or not raw_tasks:
            raise HTTPException(status_code=400, detail="tasks required")
        created: list[dict[str, Any]] = []
        for item in raw_tasks[:12]:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            links: dict[str, str] = {}
            verify = str(item.get("verify_path") or "").strip()
            if verify:
                links["verify_path"] = verify
            card = board.create(
                CardCreate(
                    title=title,
                    outcome=str(item.get("outcome") or ""),
                    repo=str(item.get("repo") or ""),
                    acceptance=str(item.get("acceptance") or ""),
                    priority=max(1, min(5, int(item.get("priority") or 3))),
                    source="human",
                    links=links,
                )
            )
            card = await _maybe_project(card, "created")
            created.append(card.model_dump(mode="json"))
        return {"cards": created}

    async def _maybe_project(card: Any, event: str) -> Any:
        if projector is None:
            return card
        url = await projector.project_card(card, event=event)
        if url:
            card.links["projection_issue"] = url
            board.store.put(card)
        return card

    @app.post("/v1/board/cards")
    async def create_card(body: CardCreate) -> dict[str, Any]:
        card = board.create(body)
        card = await _maybe_project(card, "created")
        return card.model_dump(mode="json")

    @app.get("/v1/board/cards/{card_id}")
    async def get_card(card_id: str) -> dict[str, Any]:
        return board.get(card_id).model_dump(mode="json")

    @app.post("/v1/board/cards/{card_id}/promote")
    async def promote_card(card_id: str, body: CardPromote) -> dict[str, Any]:
        card = board.promote(card_id, body)
        card = await _maybe_project(card, "promoted")
        return card.model_dump(mode="json")

    @app.post("/v1/board/cards/{card_id}/hold")
    async def hold_card(card_id: str) -> dict[str, Any]:
        card = board.hold(card_id)
        card = await _maybe_project(card, "held")
        return card.model_dump(mode="json")

    @app.post("/v1/board/cards/{card_id}/cancel")
    async def cancel_card(card_id: str) -> dict[str, Any]:
        card = board.cancel(card_id)
        card = await _maybe_project(card, "cancelled")
        return card.model_dump(mode="json")

    @app.get("/v1/board/claim")
    async def claim_board_card(
        worker: str = Query(default=""),
        authorization: str | None = Header(default=None),
        x_inferge_worker: str | None = Header(default=None),
    ) -> Response:
        """Claim next Ready card and enqueue a warm-worker job (act → verify)."""
        verify_worker_bearer(authorization, settings.worker_token)
        name = (worker or x_inferge_worker or "").strip()
        if not name:
            raise HTTPException(status_code=400, detail="worker required")
        capped = act_hour_blocked(store, limit=settings.max_act_runs_per_hour)
        if capped:
            log.warning("board claim held: %s", capped)
            return Response(status_code=204)
        card = board.claim_ready(name)
        if card is None:
            return Response(status_code=204)
        job = enqueue_job_for_card(
            card=card, store=store, settings=settings, worker=name
        )
        board.store.put(card)
        if job is None:
            # Attempt-exhausted cards park in Learn; nothing for the worker.
            return Response(status_code=204)
        return JSONResponse(
            {
                "card": card.model_dump(mode="json"),
                "job": job.model_dump(),
            }
        )

    return app


def _run_response(run: Any, *, ignored_if_none: bool) -> JSONResponse:
    if run is None:
        return JSONResponse({"accepted": False, "reason": "ignored event"})
    accepted = run.status.value not in {"ignored"}
    return JSONResponse(
        {
            "accepted": accepted and not ignored_if_none,
            "run_id": run.id,
            "status": run.status.value,
            "reason": run.error or None,
        }
    )


def __getattr__(name: str) -> Any:
    """Lazy ASGI app so importing create_app does not open the state DB.

    Warm workers run `make verify` with API env (sqlite under /data). Tests
    import create_app and must not mkdir that path.
    """
    if name == "app":
        asgi = create_app()
        globals()["app"] = asgi
        return asgi
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
