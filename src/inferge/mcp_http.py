"""Streamable HTTP MCP server for Kubernetes (Freya-style).

Runs beside Inferge and steers the board via the Inferge REST API so the
RWO SQLite volume stays single-writer on the API pod.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx
import uvicorn
from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.types import ASGIApp

log = logging.getLogger(__name__)


def _api_base() -> str:
    return (
        os.environ.get("INFERGE_API_URL")
        or os.environ.get("INFERGE_URL")
        or "http://127.0.0.1:8080"
    ).rstrip("/")


def _mcp_token() -> str:
    return (
        os.environ.get("INFERGE_MCP_TOKEN")
        or os.environ.get("INFERGE_WORKER_TOKEN")
        or ""
    ).strip()


def _allowed_hosts() -> list[str]:
    raw = os.environ.get("INFERGE_MCP_ALLOWED_HOSTS", "").strip()
    if raw:
        return [h.strip() for h in raw.split(",") if h.strip()]
    hosts = ["localhost", "127.0.0.1", "localhost:*", "127.0.0.1:*"]
    public = (os.environ.get("INFERGE_URL") or "").strip()
    if public.startswith("https://") or public.startswith("http://"):
        host = public.split("://", 1)[1].split("/", 1)[0]
        if host:
            hosts.extend([host, f"{host}:*"])
    # In-cluster service DNS
    hosts.extend(
        [
            "inferge-mcp",
            "inferge-mcp.inferge",
            "inferge-mcp.inferge.svc",
            "inferge-mcp.inferge.svc.cluster.local",
            "inferge-mcp:*",
            "inferge-mcp.inferge:*",
        ]
    )
    return hosts


class _BearerGate(BaseHTTPMiddleware):
    """Require Bearer token on /mcp when INFERGE_MCP_TOKEN/WORKER_TOKEN is set."""

    def __init__(self, app: ASGIApp, token: str, allow_unauth: bool) -> None:
        super().__init__(app)
        self._token = token
        self._allow_unauth = allow_unauth

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Any]
    ) -> Response:
        path = request.url.path
        if path in {"/healthz", "/health"} or path.startswith("/health"):
            return await call_next(request)
        if self._allow_unauth or not self._token:
            return await call_next(request)
        auth = request.headers.get("authorization") or ""
        scheme, _, provided = auth.partition(" ")
        if scheme.lower() != "bearer" or provided.strip() != self._token:
            return JSONResponse({"detail": "unauthorized"}, status_code=401)
        return await call_next(request)


class InfergeApi:
    def __init__(self, base_url: str) -> None:
        self._base = base_url.rstrip("/")
        self._client = httpx.AsyncClient(base_url=self._base, timeout=60.0)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
    ) -> Any:
        response = await self._client.request(method, path, params=params, json=body)
        if response.status_code >= 400:
            raise RuntimeError(f"{method} {path} → {response.status_code}: {response.text}")
        if response.status_code == 204 or not response.content:
            return None
        return response.json()


def _dump(result: Any) -> str:
    return json.dumps(result, indent=2, default=str)


def build_mcp(api: InfergeApi) -> MCPServer[Any]:
    mcp = MCPServer(
        name="inferge-board",
        version="0.3.0",
        instructions=(
            "Inferge work board for DataKnifeAI. List/create/promote Ideas, "
            "draft tasks via board_chat when detail is thin, accept with "
            "board_accept_tasks. Prefer make verify."
        ),
    )

    @mcp.tool(description="List Inferge board cards, optionally filtered by column.")
    async def board_list(column: str = "", limit: int = 50) -> str:
        params: dict[str, Any] = {"limit": limit}
        if column:
            params["column"] = column
        data = await api._json("GET", "/v1/board/cards", params=params)
        return _dump((data or {}).get("cards", data))

    @mcp.tool(description="List allowlisted GitHub repos for task/repo pickers.")
    async def board_list_repos() -> str:
        data = await api._json("GET", "/v1/board/repos")
        return _dump((data or {}).get("repos", data))

    @mcp.tool(description="Create an Ideas card on the Inferge board.")
    async def board_create_idea(
        title: str,
        outcome: str = "",
        repo: str = "",
        acceptance: str = "",
        priority: int = 3,
        verify_path: str = "",
    ) -> str:
        links: dict[str, str] = {}
        if verify_path.strip():
            links["verify_path"] = verify_path.strip()
        data = await api._json(
            "POST",
            "/v1/board/cards",
            body={
                "title": title,
                "outcome": outcome,
                "repo": repo,
                "acceptance": acceptance,
                "priority": priority,
                "source": "mcp",
                "links": links,
            },
        )
        return _dump(data)

    @mcp.tool(
        description="Promote an Ideas card to Ready (acceptance, repo, verify_path)."
    )
    async def board_promote(
        card_id: str, acceptance: str, repo: str, verify_path: str
    ) -> str:
        data = await api._json(
            "POST",
            f"/v1/board/cards/{card_id}/promote",
            body={
                "acceptance": acceptance,
                "repo": repo,
                "verify_path": verify_path,
            },
        )
        return _dump(data)

    @mcp.tool(description="Send a card back to Ideas.")
    async def board_hold(card_id: str) -> str:
        return _dump(await api._json("POST", f"/v1/board/cards/{card_id}/hold"))

    @mcp.tool(description="Cancel a board card (Done/cancelled).")
    async def board_cancel(card_id: str) -> str:
        return _dump(await api._json("POST", f"/v1/board/cards/{card_id}/cancel"))

    @mcp.tool(
        description=(
            "Draft task suggestions from a freeform directive (does not create cards). "
            "Call board_accept_tasks to drop selected Ideas."
        )
    )
    async def board_generate_tasks(
        prompt: str, repo: str = "", count: int = 4
    ) -> str:
        data = await api._json(
            "POST",
            "/v1/board/assist/generate",
            body={"prompt": prompt, "repo": repo, "count": count},
        )
        return _dump(data)

    @mcp.tool(
        description=(
            "Freya-style intake chat when detail is thin. Returns reply, interview "
            "chips, and optional task drafts."
        )
    )
    async def board_chat(
        message: str, repo: str = "", history: list[dict[str, str]] | None = None
    ) -> str:
        data = await api._json(
            "POST",
            "/v1/board/assist/chat",
            body={"message": message, "repo": repo, "history": history or []},
        )
        return _dump(data)

    @mcp.tool(description="Accept task drafts as Ideas cards (batch create).")
    async def board_accept_tasks(tasks: list[dict[str, Any]]) -> str:
        data = await api._json(
            "POST",
            "/v1/board/assist/accept",
            body={"tasks": tasks},
        )
        return _dump(data)

    return mcp


def create_http_app() -> Starlette:
    api = InfergeApi(_api_base())
    mcp = build_mcp(api)
    allow_unauth = os.environ.get("INFERGE_MCP_ALLOW_UNAUTHENTICATED", "").lower() in {
        "1",
        "true",
        "yes",
    }
    token = _mcp_token()
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=_allowed_hosts(),
        allowed_origins=["*"],
    )
    # Build streamable app first so session_manager exists for host lifespan.
    # Path /mcp on the root app (not Mount("/mcp")) avoids Starlette's 307 to /mcp/.
    mcp_asgi = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=True,
        transport_security=security,
    )

    @asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncIterator[None]:
        async with mcp.session_manager.run():
            try:
                yield
            finally:
                await api.aclose()

    async def healthz(_request: Request) -> Response:
        return JSONResponse({"status": "ok", "service": "inferge-mcp"})

    return Starlette(
        routes=[
            Route("/healthz", healthz, methods=["GET"]),
            Route("/health", healthz, methods=["GET"]),
            Mount("/", app=mcp_asgi),
        ],
        middleware=[
            Middleware(_BearerGate, token=token, allow_unauth=allow_unauth),
        ],
        lifespan=lifespan,
    )


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    host = os.environ.get("MCP_HOST", "0.0.0.0")
    port = int(os.environ.get("MCP_PORT", "8090"))
    log.info(
        "inferge-mcp streamable-http host=%s port=%s api=%s",
        host,
        port,
        _api_base(),
    )
    uvicorn.run(create_http_app(), host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
