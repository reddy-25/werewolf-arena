from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="WW_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://werewolf:werewolf@localhost:8232/werewolf"
    ollama_base_url: str | None = "http://localhost:11434"
    litellm_base_url: str | None = None
    litellm_api_key: str | None = None
    # The gateway's own config: its model names, prices (model_info) and per-model parallelism limits.
    litellm_config: str | None = "infra/litellm.yaml"
    gateway_max_retries: int = Field(default=3, ge=0)
    fake_provider: bool = False  # enable fake/<name> models (deterministic, priced; tests and dry runs)
    llm_timeout_s: float = 120.0
    llm_temperature: float = 0.7
    ollama_num_ctx: int = 8192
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
