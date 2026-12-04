from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "布谷织译"
    app_env: str = "development"
    app_version: str = "0.1.0"

    database_url: str = "postgresql+psycopg://bugu:bugu_dev@127.0.0.1:5432/bugu"
    redis_url: str = "redis://127.0.0.1:6379/0"
    storage_dir: str = "./data/uploads"

    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    dashscope_api_key: str = ""
    deepseek_api_key: str = ""

    model_config = SettingsConfigDict(
        env_file=("../../.env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
