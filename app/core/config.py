from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="WW_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://werewolf:werewolf@localhost:8232/werewolf"
    # Every model call goes to one OpenAI-compatible endpoint: by default the shared LiteLLM gateway on the host.
    llm_base_url: str | None = "http://localhost:8090/v1"
    llm_api_key: str | None = None
    # Accepted model names with optional prices, parallelism limits and extra request fields. Empty: accept any name.
    llm_models_file: str | None = "infra/models.yaml"
    llm_max_retries: int = Field(default=3, ge=0)
    fake_provider: bool = False  # enable fake/<name> models (deterministic, priced; tests and dry runs)
    llm_timeout_s: float = 120.0
    llm_temperature: float = 0.7
    max_concurrent_games: int = Field(default=2, ge=1)
    max_action_retries: int = Field(default=1, ge=0)
    # inline: the API process runs games itself. queue: the API only enqueues; `werewolf worker` processes play.
    run_mode: Literal["inline", "queue"] = "inline"
    lease_seconds: float = Field(default=120.0, gt=0)
    worker_poll_seconds: float = Field(default=2.0, gt=0)
    # Owner tag of games this process runs in-process; an API restart resumes only its own games. The CLI uses cli-<pid>.
    instance_id: str = "api"
    human_turn_timeout_s: float = Field(default=180.0, gt=0)  # then the usual retry, then the safe default
    log_level: str = "INFO"
    log_json: bool = True
    otel_endpoint: str | None = None
    service_name: str = "werewolf-arena"
