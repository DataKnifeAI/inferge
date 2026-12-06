from __future__ import annotations

from typing import Any

import httpx


class SlashbayClient:
    def __init__(self, base_url: str, token: str, *, worker: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.worker = worker
        self._headers = {"Authorization": f"Bearer {token}"}

    def claim_job(self) -> dict[str, Any] | None:
        with httpx.Client(timeout=60.0) as client:
            response = client.get(
                f"{self.base_url}/v1/jobs/claim",
                params={"worker": self.worker},
                headers=self._headers,
            )
            if response.status_code == 204:
                return None
            response.raise_for_status()
            return response.json()

    def progress(self, job_id: str, status: str, *, detail: str | None = None) -> None:
        body: dict[str, Any] = {"status": status, "worker": self.worker}
        if detail:
            body["detail"] = detail
        with httpx.Client(timeout=60.0) as client:
            response = client.post(
                f"{self.base_url}/v1/jobs/{job_id}/progress",
                headers=self._headers,
                json=body,
            )
            response.raise_for_status()

    def complete(
        self,
        job_id: str,
        *,
        ok: bool,
        summary: str | None = None,
        error: str | None = None,
        mr_url: str | None = None,
        verify_ok: bool | None = None,
        verify_output: str | None = None,
        verify_command: str | None = None,
    ) -> None:
        body: dict[str, Any] = {
            "ok": ok,
            "summary": summary,
            "error": error,
            "mr_url": mr_url,
            "worker": self.worker,
        }
        if verify_ok is not None:
            body["verify_ok"] = verify_ok
        if verify_output is not None:
            body["verify_output"] = verify_output
        if verify_command is not None:
            body["verify_command"] = verify_command
        with httpx.Client(timeout=60.0) as client:
            response = client.post(
                f"{self.base_url}/v1/jobs/{job_id}/complete",
                headers=self._headers,
                json=body,
            )
            response.raise_for_status()

    def claim_board_job(self) -> dict[str, Any] | None:
        """Claim a Ready board card; returns the nested job payload (JobView)."""
        with httpx.Client(timeout=60.0) as client:
            response = client.get(
                f"{self.base_url}/v1/board/claim",
                params={"worker": self.worker},
                headers=self._headers,
            )
            if response.status_code == 204:
                return None
            response.raise_for_status()
            data = response.json()
            job = data.get("job") if isinstance(data, dict) else None
            return job if isinstance(job, dict) else None

    def claim_any(self) -> dict[str, Any] | None:
        """Prefer forge/queue jobs, then Ready board cards."""
        return self.claim_job() or self.claim_board_job()
