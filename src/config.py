from functools import lru_cache
from urllib.parse import quote_plus

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
        case_sensitive=False,
    )

    bot_token: SecretStr | None = None
    tg_api_id: int | None = Field(
        default=None,
        gt=0,
        validation_alias=AliasChoices("TELETHON_API_ID", "TG_API_ID"),
    )
    tg_api_hash: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("TELETHON_API_HASH", "TG_API_HASH"),
    )
    tg_string_session: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("TELETHON_STRING_SESSION", "TG_STRING_SESSION"),
    )

    postgres_host: str = "localhost"
    postgres_port: int = Field(default=5432, gt=0, le=65535)
    postgres_db: str = "news_digest"
    postgres_user: str = "news_digest"
    postgres_password: SecretStr | None = None
    database_url: str | None = None

    llm_api_key: SecretStr | None = None
    llm_base_url: str | None = None
    llm_model: str | None = None

    digest_window_hours: int = Field(default=24, gt=0)
    max_posts_per_digest: int = Field(default=40, gt=0)
    fetch_interval_seconds: int = Field(default=300, gt=0)
    log_level: str = "INFO"

    @property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url

        password = (
            quote_plus(self.postgres_password.get_secret_value())
            if self.postgres_password is not None
            else ""
        )
        username = quote_plus(self.postgres_user)
        database = quote_plus(self.postgres_db)
        return (
            f"postgresql+asyncpg://{username}:{password}"
            f"@{self.postgres_host}:{self.postgres_port}/{database}"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
