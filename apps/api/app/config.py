"""配置中心：所有可调参数集中在这里，由 pydantic-settings 从环境变量/.env 读取。

【职责】定义默认值、类型和 .env 搜索顺序；给业务模块提供只读的 Settings 单例。
【被谁调用】app.db、app.auth、app.main、app.routes 以及 services/* 都会调用
    `get_settings()`；测试在导入 app 之前用环境变量覆盖（见 tests/conftest.py）。
【关键数据流】进程环境变量 > `.env` 文件 > 字段默认值 → Settings → 模块级 settings。
【失败回退】字段都有默认值，缺 .env 也能以 mock/template 模式离线启动；
    真正调用外部 API 前才检查 Key 是否为空。
【六步位置】不承载业务；`vision_mode` 影响第 1 步识别，`content_mode` 影响第 3 步文案，
    `image_*` 影响第 6 步套图。"""
from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_AUTH_SECRET_KEY = "dev-only-change-this-secret-please-32bytes"
DEFAULT_ADMIN_PASSWORD = "admin12345"


class Settings(BaseSettings):
    """应用配置模型；字段名会被 pydantic-settings 自动映射为大写环境变量。

    例如 `database_url` 读取 `DATABASE_URL`，`auth_secret_key` 读取
    `AUTH_SECRET_KEY`。新增配置时只改这里，不要在业务代码里散落 os.getenv。
    """
    # ---- 应用元信息：出现在 /health、日志和导出文件名里 ----
    app_name: str = "布谷织译"
    app_env: str = "development"
    app_version: str = "0.1.0"

    # ---- 基础设施：PostgreSQL / Redis / 本地上传目录 ----
    # 默认值是本地开发库；生产必须用 DATABASE_URL 覆盖。
    database_url: str = "postgresql+psycopg://bugu:bugu_dev@127.0.0.1:5432/bugu"
    redis_url: str = "redis://127.0.0.1:6379/0"
    storage_dir: str = "./data/uploads"
    # 远程图片 URL 白名单（逗号分隔 host）；为空 = 禁用远程 URL，只允许上传到本站的 /media 图。
    allowed_image_hosts: str = ""

    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    # ---- AI 服务：通义千问（识别/图像）与 DeepSeek（文案/合规/翻译）----
    # content_mode=auto 时优先 DeepSeek，失败回退模板；template 完全离线。
    dashscope_api_key: str = ""
    deepseek_api_key: str = ""
    deepseek_model: str = "deepseek-chat"
    deepseek_base_url: str = "https://api.deepseek.com"
    content_mode: str = "auto"  # auto | deepseek | template
    content_timeout_seconds: int = 60
    deepseek_input_price_cny_per_million: float = 2.0
    deepseek_output_price_cny_per_million: float = 8.0

    # ---- 认证：JWT 密钥、有效期、Cookie 名、首个管理员 ----
    # 默认密码只用于演示，部署前必须在 .env 覆盖（README 有说明）。
    auth_secret_key: str = DEFAULT_AUTH_SECRET_KEY
    auth_token_expire_minutes: int = 480
    auth_cookie_name: str = "bugu_session"
    # 是否给会话 Cookie 加 Secure。生产默认走 HTTP 时必须为 false，
    # 否则浏览器不会保存 Cookie；切到 HTTPS 后再设为 true。
    auth_cookie_secure: bool = False
    admin_username: str = "admin"
    admin_password: str = DEFAULT_ADMIN_PASSWORD
    admin_display_name: str = "指导教师"

    # ---- 视觉识别：mock 不联网，qwen 走 DashScope 兼容接口 ----
    # mock 让课堂/离线演示也能跑通六步流程。
    vision_mode: str = "mock"
    qwen_vl_model: str = "qwen3-vl-plus"
    qwen_vl_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    vision_timeout_seconds: int = 60
    # 显式演示开关：只有为 true 时才允许确认 attributes.mock=true 的识别结果。
    # 生产默认 false；离线演示如需走完整六步，在 .env 写 ALLOW_MOCK_CONFIRM=true。
    allow_mock_confirm: bool = False

    # ---- 图像编辑：AI 模特图/保真合成，保留商品主体；超时给到 120s ----
    # image_api_base 为空时由 services/image_edit.py 决定回退行为。
    image_model: str = "wan2.7-image"
    image_model_pro: str = "wan2.7-image-pro"
    image_api_base: str = ""
    image_timeout_seconds: int = 120

    model_config = SettingsConfigDict(
        env_file=("../../.env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @model_validator(mode="after")
    def _production_secrets_must_be_overridden(self) -> "Settings":
        """生产环境禁止使用默认/空 JWT 密钥与管理员密码（fail-closed）。

        开发/测试保留默认值，方便课堂离线启动；APP_ENV=production 时在
        Settings 构造阶段直接抛错，让导入 app / uvicorn 启动失败，而不是
        带着默认密钥对外提供服务。
        """
        if self.app_env.strip().lower() != "production":
            return self
        if (
            not self.auth_secret_key.strip()
            or self.auth_secret_key == DEFAULT_AUTH_SECRET_KEY
        ):
            raise ValueError(
                "APP_ENV=production 时必须设置非默认的 AUTH_SECRET_KEY（不能使用开发占位值）"
            )
        if (
            not self.admin_password.strip()
            or self.admin_password == DEFAULT_ADMIN_PASSWORD
        ):
            raise ValueError(
                "APP_ENV=production 时必须设置非默认的 ADMIN_PASSWORD（不能使用 admin12345）"
            )
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        """把逗号分隔的 CORS 配置拆成列表，并丢掉空项。

        返回:
            list[str]：可直接传给 CORSMiddleware 的 origin 列表。
        """
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]


@lru_cache
def get_settings() -> Settings:
    """返回进程内共享的 Settings 单例（@lru_cache 缓存）。

    为什么要缓存：JWT 校验、每次请求的依赖注入都会读配置，
    反复解析 .env 既慢又可能读到半写入的文件；测试若要换配置，
    应在导入 app 之前设置环境变量，或显式 `get_settings.cache_clear()`。
    """
    return Settings()
