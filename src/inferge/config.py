from __future__ import annotations

import os
from functools import lru_cache
from typing import Literal

from pydantic import Field, computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict

# OpenRouter OpenAI-compatible endpoint. Swap to Billet/vLLM later via OPENAI_BASE_URL.
DEFAULT_LLM_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_TRIAGE_MODEL = "openrouter/auto"
DEFAULT_TRIAGE_ESCALATE_MODEL = "anthropic/claude-sonnet-4"

# Bridge legacy Slashbay env names into Inferge names before settings load.
# Process env wins over .env because we only fill when the Inferge key is unset.
_LEGACY_ENV = {
    "INFERGE_HOST": "SLASHBAY_HOST",
    "INFERGE_PORT": "SLASHBAY_PORT",
    "INFERGE_DRY_RUN": "SLASHBAY_DRY_RUN",
    "INFERGE_STATE_DSN": "SLASHBAY_STATE_DSN",
    "INFERGE_URL": "SLASHBAY_URL",
    "INFERGE_WORKER_TOKEN": "SLASHBAY_WORKER_TOKEN",
    "INFERGE_JOB_LEASE_SECONDS": "SLASHBAY_JOB_LEASE_SECONDS",
    "INFERGE_REPO_ALLOWLIST": "SLASHBAY_REPO_ALLOWLIST",
    "INFERGE_TRIGGER_EVENTS": "SLASHBAY_TRIGGER_EVENTS",
    "INFERGE_TRIGGER_LABEL": "SLASHBAY_TRIGGER_LABEL",
    "INFERGE_MAX_CONCURRENT": "SLASHBAY_MAX_CONCURRENT",
    "INFERGE_TRIAGE_MODEL": "SLASHBAY_TRIAGE_MODEL",
    "INFERGE_TRIAGE_ESCALATE_MODEL": "SLASHBAY_TRIAGE_ESCALATE_MODEL",
    "INFERGE_TRIAGE_ESCALATE_BELOW": "SLASHBAY_TRIAGE_ESCALATE_BELOW",
    "INFERGE_REQUIRE_VERIFY_ON_COMPLETE": "SLASHBAY_REQUIRE_VERIFY_ON_COMPLETE",
    "INFERGE_VERIFY_COMMAND": "SLASHBAY_VERIFY_COMMAND",
    "INFERGE_LEARNER_DAILY_BUDGET": "SLASHBAY_LEARNER_DAILY_BUDGET",
    "INFERGE_CARD_MAX_ATTEMPTS": "SLASHBAY_CARD_MAX_ATTEMPTS",
    "INFERGE_MAX_ACT_RUNS_PER_HOUR": "SLASHBAY_MAX_ACT_RUNS_PER_HOUR",
    "INFERGE_SKIP_ACT_WHEN_DRY_RUN": "SLASHBAY_SKIP_ACT_WHEN_DRY_RUN",
    "INFERGE_LEARN_QUIET_SECS": "SLASHBAY_LEARN_QUIET_SECS",
    "INFERGE_BOARD_GITHUB_PROJECTION": "SLASHBAY_BOARD_GITHUB_PROJECTION",
    "INFERGE_BOARD_PROJECTION_REPO": "SLASHBAY_BOARD_PROJECTION_REPO",
    "INFERGE_WORKSPACE_GIT_URL": "SLASHBAY_WORKSPACE_GIT_URL",
    "INFERGE_ACT_MODEL": "SLASHBAY_ACT_MODEL",
    "INFERGE_ACT_MAX_TURNS": "SLASHBAY_ACT_MAX_TURNS",
    "INFERGE_WORKER_SKIP_ACT": "SLASHBAY_WORKER_SKIP_ACT",
    "INFERGE_WORKER_NAME": "SLASHBAY_WORKER_NAME",
}


def _bridge_legacy_env() -> None:
    for new, old in _LEGACY_ENV.items():
        if os.environ.get(new):
            continue
        legacy = os.environ.get(old)
        if legacy is not None and legacy != "":
            os.environ[new] = legacy


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    host: str = Field(default="0.0.0.0", alias="INFERGE_HOST")
    port: int = Field(default=8080, alias="INFERGE_PORT")
    dry_run: bool = Field(default=True, alias="INFERGE_DRY_RUN")
    state_dsn: str = Field(default="memory://", alias="INFERGE_STATE_DSN")
    public_url: str = Field(default="", alias="INFERGE_URL")
    worker_token: str = Field(default="", alias="INFERGE_WORKER_TOKEN")
    job_lease_seconds: int = Field(default=900, alias="INFERGE_JOB_LEASE_SECONDS")

    repo_allowlist: str = Field(default="DataKnifeAI/*", alias="INFERGE_REPO_ALLOWLIST")
    trigger_events: str = Field(
        default="opened,reopened", alias="INFERGE_TRIGGER_EVENTS"
    )
    trigger_label: str = Field(default="", alias="INFERGE_TRIGGER_LABEL")
    max_concurrent: int = Field(default=3, alias="INFERGE_MAX_CONCURRENT")

    # OpenAI-compatible LLM (OpenRouter now → local vLLM later). Prefer OPENROUTER_API_KEY.
    openai_api_key: str = Field(default="", alias="OPENAI_API_KEY")
    openrouter_api_key: str = Field(default="", alias="OPENROUTER_API_KEY")
    openai_base_url: str = Field(default=DEFAULT_LLM_BASE_URL, alias="OPENAI_BASE_URL")
    triage_model: str = Field(default=DEFAULT_TRIAGE_MODEL, alias="INFERGE_TRIAGE_MODEL")
    triage_escalate_model: str = Field(
        default=DEFAULT_TRIAGE_ESCALATE_MODEL,
        alias="INFERGE_TRIAGE_ESCALATE_MODEL",
    )
    triage_escalate_below: float = Field(
        default=0.7, alias="INFERGE_TRIAGE_ESCALATE_BELOW"
    )

    # Require workers to report verify_ok=true before complete ok=true.
    require_verify_on_complete: bool = Field(
        default=True, alias="INFERGE_REQUIRE_VERIFY_ON_COMPLETE"
    )
    verify_command: str = Field(default="make verify", alias="INFERGE_VERIFY_COMMAND")
    # Pulseblade-style spend / loop guards (see pulseblade [pilot.budget]).
    learner_daily_budget: int = Field(default=3, alias="INFERGE_LEARNER_DAILY_BUDGET")
    card_max_attempts: int = Field(default=2, alias="INFERGE_CARD_MAX_ATTEMPTS")
    max_act_runs_per_hour: int = Field(default=6, alias="INFERGE_MAX_ACT_RUNS_PER_HOUR")
    skip_act_when_dry_run: bool = Field(
        default=True, alias="INFERGE_SKIP_ACT_WHEN_DRY_RUN"
    )
    learn_quiet_secs: int = Field(default=3600, alias="INFERGE_LEARN_QUIET_SECS")
    act_model: str = Field(default="openrouter/auto", alias="INFERGE_ACT_MODEL")
    act_max_turns: int = Field(default=6, alias="INFERGE_ACT_MAX_TURNS")

    # Optional GitHub projection of board cards (visibility only; board is SoT).
    board_github_projection: bool = Field(
        default=False, alias="INFERGE_BOARD_GITHUB_PROJECTION"
    )
    board_projection_repo: str = Field(
        default="DataKnifeAI/inferge", alias="INFERGE_BOARD_PROJECTION_REPO"
    )

    # Optional legacy Cursor key (not used by the RSI warm-worker path).
    cursor_api_key: str = Field(default="", alias="CURSOR_API_KEY")
    workspace_git_url: str = Field(default="", alias="INFERGE_WORKSPACE_GIT_URL")

    # Optional Coder list/health only — not on the RSI critical path.
    coder_access_url: str = Field(default="", alias="CODER_ACCESS_URL")
    coder_token: str = Field(default="", alias="CODER_TOKEN")
    coder_template: str = Field(default="inferge-worker", alias="CODER_TEMPLATE")
    coder_organization: str = Field(default="", alias="CODER_ORGANIZATION")
    coder_workspace_owner: str = Field(default="me", alias="CODER_WORKSPACE_OWNER")

    github_webhook_secret: str = Field(default="", alias="GITHUB_WEBHOOK_SECRET")
    github_token: str = Field(default="", alias="GITHUB_TOKEN")
    github_api_url: str = Field(default="https://api.github.com", alias="GITHUB_API_URL")

    gitlab_webhook_token: str = Field(default="", alias="GITLAB_WEBHOOK_TOKEN")
    gitlab_token: str = Field(default="", alias="GITLAB_TOKEN")
    gitlab_api_url: str = Field(default="https://gitlab.com/api/v4", alias="GITLAB_API_URL")

    @computed_field  # type: ignore[prop-decorator]
    @property
    def llm_api_key(self) -> str:
        return (self.openrouter_api_key or self.openai_api_key).strip()

    def allowlist_patterns(self) -> list[str]:
        return [p.strip() for p in self.repo_allowlist.split(",") if p.strip()]

    def trigger_event_set(self) -> set[str]:
        return {e.strip().lower() for e in self.trigger_events.split(",") if e.strip()}


@lru_cache
def get_settings() -> Settings:
    _bridge_legacy_env()
    return Settings()


def reset_settings() -> None:
    get_settings.cache_clear()


Platform = Literal["github", "gitlab"]
