from functools import lru_cache
from typing import Literal

from pydantic import Field, computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict

# OpenRouter OpenAI-compatible endpoint. Swap to Coldberth/vLLM later via OPENAI_BASE_URL.
DEFAULT_LLM_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_TRIAGE_MODEL = "openrouter/auto"
DEFAULT_TRIAGE_ESCALATE_MODEL = "anthropic/claude-sonnet-4"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    host: str = Field(default="0.0.0.0", alias="SLASHBAY_HOST")
    port: int = Field(default=8080, alias="SLASHBAY_PORT")
    dry_run: bool = Field(default=True, alias="SLASHBAY_DRY_RUN")
    state_dsn: str = Field(default="memory://", alias="SLASHBAY_STATE_DSN")
    public_url: str = Field(default="", alias="SLASHBAY_URL")
    worker_token: str = Field(default="", alias="SLASHBAY_WORKER_TOKEN")
    job_lease_seconds: int = Field(default=900, alias="SLASHBAY_JOB_LEASE_SECONDS")

    repo_allowlist: str = Field(default="DataKnifeAI/*", alias="SLASHBAY_REPO_ALLOWLIST")
    trigger_events: str = Field(default="opened,reopened", alias="SLASHBAY_TRIGGER_EVENTS")
    trigger_label: str = Field(default="", alias="SLASHBAY_TRIGGER_LABEL")
    max_concurrent: int = Field(default=3, alias="SLASHBAY_MAX_CONCURRENT")

    # OpenAI-compatible LLM (OpenRouter now → local vLLM later). Prefer OPENROUTER_API_KEY.
    openai_api_key: str = Field(default="", alias="OPENAI_API_KEY")
    openrouter_api_key: str = Field(default="", alias="OPENROUTER_API_KEY")
    openai_base_url: str = Field(default=DEFAULT_LLM_BASE_URL, alias="OPENAI_BASE_URL")
    triage_model: str = Field(default=DEFAULT_TRIAGE_MODEL, alias="SLASHBAY_TRIAGE_MODEL")
    triage_escalate_model: str = Field(
        default=DEFAULT_TRIAGE_ESCALATE_MODEL, alias="SLASHBAY_TRIAGE_ESCALATE_MODEL"
    )
    triage_escalate_below: float = Field(default=0.7, alias="SLASHBAY_TRIAGE_ESCALATE_BELOW")

    # Require workers to report verify_ok=true before complete ok=true.
    require_verify_on_complete: bool = Field(
        default=True, alias="SLASHBAY_REQUIRE_VERIFY_ON_COMPLETE"
    )
    verify_command: str = Field(default="make verify", alias="SLASHBAY_VERIFY_COMMAND")
    learner_daily_budget: int = Field(default=5, alias="SLASHBAY_LEARNER_DAILY_BUDGET")

    # Optional GitHub projection of board cards (visibility only; board is SoT).
    board_github_projection: bool = Field(
        default=False, alias="SLASHBAY_BOARD_GITHUB_PROJECTION"
    )
    board_projection_repo: str = Field(
        default="DataKnifeAI/slashbay", alias="SLASHBAY_BOARD_PROJECTION_REPO"
    )

    # Optional legacy Cursor key (not used by the RSI warm-worker path).
    cursor_api_key: str = Field(default="", alias="CURSOR_API_KEY")
    workspace_git_url: str = Field(default="", alias="SLASHBAY_WORKSPACE_GIT_URL")

    # Optional Coder list/health only — not on the RSI critical path.
    coder_access_url: str = Field(default="", alias="CODER_ACCESS_URL")
    coder_token: str = Field(default="", alias="CODER_TOKEN")
    coder_template: str = Field(default="slashbay-worker", alias="CODER_TEMPLATE")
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
    return Settings()


def reset_settings() -> None:
    get_settings.cache_clear()


Platform = Literal["github", "gitlab"]
