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
    deepseek_model: str = "deepseek-chat"
    deepseek_base_url: str = "https://api.deepseek.com"
    content_mode: str = "auto"  # auto | deepseek | template
    content_timeout_seconds: int = 60
    deepseek_input_price_cny_per_million: float = 2.0
    deepseek_output_price_cny_per_million: float = 8.0

    # auth: demo defaults; override in .env before any real deployment.
    auth_secret_key: str = "dev-only-change-this-secret-please-32bytes"
    auth_token_expire_minutes: int = 480
    auth_cookie_name: str = "bugu_session"
    admin_username: str = "admin"
    admin_password: str = "admin12345"
    admin_display_name: str = "指导教师"

    # vision: "mock" keeps the demo offline; "qwen" calls DashScope Qwen-VL.
    vision_mode: str = "mock"
    qwen_vl_model: str = "qwen3-vl-plus"
    qwen_vl_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    vision_timeout_seconds: int = 60

    # image editing: wan2.7-image replaces only the background, keeping the product.
    image_model: str = "wan2.7-image"
    image_api_base: str = ""
    image_timeout_seconds: int = 120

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
