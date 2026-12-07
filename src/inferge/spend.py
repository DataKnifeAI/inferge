"""Cross-run act spend caps (Pulseblade pilot.budget / spend ledger subset).

Counted from persisted runs so a restart does not reset the hourly fuse.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from inferge.state.models import RunStatus
from inferge.state.store import Store

# Runs that already burned (or started to burn) an LLM act path.
_ACT_STATUSES = {
    RunStatus.claimed,
    RunStatus.cloning,
    RunStatus.agent_running,
    RunStatus.running,
    RunStatus.done,
    RunStatus.failed,
}


def count_act_runs_last_hour(store: Store, *, now: datetime | None = None) -> int:
    stamp = now or datetime.now(UTC)
    cutoff = stamp - timedelta(hours=1)
    n = 0
    for run in store.list_recent(limit=500):
        if run.status not in _ACT_STATUSES:
            continue
        created = run.created_at
        if created.tzinfo is None:
            created = created.replace(tzinfo=UTC)
        if created >= cutoff:
            n += 1
    return n


def act_hour_blocked(store: Store, *, limit: int, now: datetime | None = None) -> str | None:
    if limit <= 0:
        return "max_act_runs_per_hour=0 (act disabled)"
    used = count_act_runs_last_hour(store, now=now)
    if used >= limit:
        return f"{used} act runs in the last hour, cap {limit}"
    return None
