from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "local"
    org_name: str = "YourOrgName"
    contact_email: str = "you@example.com"
    database_url: str = "sqlite:///./data/sec_pipeline.db"
    redis_url: str = "redis://localhost:6379/0"
    api_base_url: str = "http://127.0.0.1:8000"
    ui_host: str = "127.0.0.1"
    ui_port: int = 7862
    data_dir: Path = Path("./data")
    log_dir: Path = Path("./logs")
    sec_rate_limit: str = "10/s"
    daily_sync_hour_utc: int = 2
    daily_sync_minute_utc: int = 0

    @field_validator("org_name", "contact_email", "app_env", mode="before")
    @classmethod
    def strip_string_values(cls, value: str) -> str:
        if isinstance(value, str):
            return value.strip()
        return value

    @property
    def sec_user_agent(self) -> str:
        return f"{self.org_name} {self.contact_email}"

    @property
    def sec_headers(self) -> dict[str, str]:
        return {
            "User-Agent": self.sec_user_agent,
            "Accept-Encoding": "gzip, deflate",
        }


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
