import os
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Support custom env file via ENV_FILE env var (e.g. ENV_FILE=.env.development)
_env_file = os.environ.get("ENV_FILE", ".env")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_env_file,
        env_file_encoding="utf-8",
        extra="ignore",  # silently ignore unknown env vars
    )

    database_url: str = "postgresql://deccan:deccan@localhost:5432/deccan_ai"
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    log_level: str = "INFO"

    agents_config_path: Path = Path("config/agents.yaml")
    tools_config_path: Path = Path("config/tools.yaml")


settings = Settings()
