"""Optional Postgres run store for multi-replica Inferge.

Install with: pip install 'inferge[postgres]'
DSN example: postgresql://inferge:pass@postgres:5432/inferge
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from inferge.state.models import QUEUED_OR_IN_FLIGHT, Run, RunStatus
from inferge.state.store import _ACTIVE, _expire_runs


class PostgresStore:
    def __init__(self, dsn: str) -> None:
        try:
            import psycopg
        except ImportError as exc:  # pragma: no cover
            raise ImportError(
                "Postgres state requires psycopg. Install inferge[postgres]."
            ) from exc
        self._psycopg = psycopg
        self._dsn = dsn
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY,
                    payload JSONB NOT NULL,
                    status TEXT NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL,
                    delivery_id TEXT,
                    issue_key TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_runs_delivery_id
                ON runs(delivery_id)
                WHERE delivery_id IS NOT NULL AND delivery_id != ''
                """
            )
            conn.commit()

    def _connect(self) -> Any:
        return self._psycopg.connect(self._dsn)

    def put(self, run: Run) -> Run:
        run.touch()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO runs (id, payload, status, created_at, delivery_id, issue_key)
                VALUES (%s, %s::jsonb, %s, %s, %s, %s)
                ON CONFLICT (id) DO UPDATE SET
                    payload = EXCLUDED.payload,
                    status = EXCLUDED.status,
                    delivery_id = EXCLUDED.delivery_id,
                    issue_key = EXCLUDED.issue_key
                """,
                (
                    run.id,
                    run.model_dump_json(),
                    run.status.value,
                    run.created_at,
                    run.delivery_id or None,
                    run.issue.key,
                ),
            )
            conn.commit()
        return run

    def get(self, run_id: str) -> Run | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload FROM runs WHERE id = %s", (run_id,)
            ).fetchone()
        if row is None:
            return None
        payload = row[0]
        if isinstance(payload, str):
            payload = json.loads(payload)
        return Run.model_validate(payload)

    def list_active(self) -> list[Run]:
        statuses = [s.value for s in _ACTIVE]
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT payload FROM runs WHERE status = ANY(%s)",
                (statuses,),
            ).fetchall()
        out: list[Run] = []
        for row in rows:
            payload = row[0]
            if isinstance(payload, str):
                payload = json.loads(payload)
            out.append(Run.model_validate(payload))
        return out

    def list_recent(self, *, limit: int = 500) -> list[Run]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT payload FROM runs
                ORDER BY created_at DESC
                LIMIT %s
                """,
                (max(0, limit),),
            ).fetchall()
        out: list[Run] = []
        for row in rows:
            payload = row[0]
            if isinstance(payload, str):
                payload = json.loads(payload)
            out.append(Run.model_validate(payload))
        return out

    def count_active(self) -> int:
        return len(self.list_active())

    def get_by_delivery_id(self, delivery_id: str) -> Run | None:
        if not delivery_id:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload FROM runs WHERE delivery_id = %s",
                (delivery_id,),
            ).fetchone()
        if row is None:
            return None
        payload = row[0]
        if isinstance(payload, str):
            payload = json.loads(payload)
        return Run.model_validate(payload)

    def get_active_by_issue_key(self, issue_key: str) -> Run | None:
        statuses = [s.value for s in QUEUED_OR_IN_FLIGHT]
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload FROM runs WHERE issue_key = %s AND status = ANY(%s)",
                (issue_key, statuses),
            ).fetchone()
        if row is None:
            return None
        payload = row[0]
        if isinstance(payload, str):
            payload = json.loads(payload)
        return Run.model_validate(payload)

    def expire_leases(self, lease_seconds: int) -> int:
        with self._connect() as conn:
            rows = conn.execute("SELECT payload FROM runs").fetchall()
            runs = []
            for row in rows:
                payload = row[0]
                if isinstance(payload, str):
                    payload = json.loads(payload)
                runs.append(Run.model_validate(payload))
            expired = _expire_runs(runs, lease_seconds)
            for run in runs:
                if run.status is RunStatus.queued and not run.claimed_by:
                    self.put(run)
            conn.commit()
        return expired

    def claim_next(self, workspace: str, lease_seconds: int) -> Run | None:
        self.expire_leases(lease_seconds)
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT payload FROM runs
                WHERE status = %s
                ORDER BY created_at ASC
                LIMIT 1
                FOR UPDATE SKIP LOCKED
                """,
                (RunStatus.queued.value,),
            ).fetchone()
            if row is None:
                conn.commit()
                return None
            payload = row[0]
            if isinstance(payload, str):
                payload = json.loads(payload)
            run = Run.model_validate(payload)
            run.status = RunStatus.claimed
            run.claimed_by = workspace
            run.last_progress_at = datetime.now(UTC)
            conn.execute(
                """
                UPDATE runs SET payload = %s::jsonb, status = %s,
                    delivery_id = %s, issue_key = %s
                WHERE id = %s
                """,
                (
                    run.model_dump_json(),
                    run.status.value,
                    run.delivery_id or None,
                    run.issue.key,
                    run.id,
                ),
            )
            conn.commit()
            return run
