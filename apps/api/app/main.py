"""FastAPI 应用入口：装配路由、中间件、静态文件与健康检查。

【职责】
1. 创建 `app` 对象，挂 CORS、`/media` 静态目录和三个业务 Router；
2. lifespan 启动钩子准备上传目录，并在生产/开发环境幂等地建表、创建首个管理员；
3. 提供 `/health`、`/readyz`，让部署流水线和监控区分“进程活着”和“真的能服务”。

【被谁调用】
- `uvicorn app.main:app`（部署入口见 deploy/ 与 apps/api/README.md）；
- 测试通过 `TestClient(app)` 在 tests/conftest.py 里启动完整应用；
- 部署脚本、docker healthcheck、负载均衡探针访问 `/health` 与 `/readyz`。

【关键数据流】
HTTP 请求 → CORSMiddleware → Router（routes.py / auth_routes.py）
→ `Depends(get_db)` 拿到 Session → PostgreSQL；
`/media/*` 由鉴权后的 `serve_media` 读 `STORAGE_DIR`，匿名返回 401。
健康检查只做 `select 1`、表/管理员探测和存储目录可写探测，不查业务表。

【失败回退】
- production：建表或创建管理员失败直接让启动失败（容器会反复重启），
避免“进程返回 200、登录却必然 500”的假健康；
- development：数据库没起来只打印 `[startup] init_db skipped`，`/health`
返回 degraded，方便先起后端再起数据库；
- `/readyz` 任一检查失败返回 503，全部通过才返回 200。

【六步位置】不承载六步业务，只决定“服务是否可用”；步骤状态见 services/workflow.py。
"""
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import inspect, text

from app.auth import ensure_admin, get_current_user
from app.models import User
from app.auth_routes import auth_router, users_router
from app.config import get_settings
from app.db import Base, SessionLocal, check_db, engine, ensure_schema, init_db
from app.kg_text_routes import router as kg_text_router
from app.routes import router
from app.schemas import HealthResponse

settings = get_settings()


@asynccontextmanager
async def lifespan(_: FastAPI):
    """应用启动/关闭钩子：准备目录，必要时建表并补首个管理员。

    参数:
        _: FastAPI 实例；这里不使用，保留签名以符合 lifespan 协议。

    返回:
        async generator：`yield` 之前是启动逻辑，之后是关闭逻辑（当前无清理）。

    异常:
        production 下 `init_db()` / `ensure_admin()` 抛出的异常不捕获，
        让进程启动失败；development 下捕获后只打印警告。
    """
    Path(settings.storage_dir).mkdir(parents=True, exist_ok=True)
    if settings.app_env == "production":
        # 对外服务前先建表并补首个管理员：空库必须让启动失败，
        # 而不是让 /health 返回 200 却一登录就 500。
        # 生产启动只跑 Alembic；已有库首次会 stamp head，空库会执行 initial migration。
        ensure_schema()
        with SessionLocal() as db:
            ensure_admin(db)
    elif settings.app_env == "development":
        try:
            init_db()
            with SessionLocal() as db:
                ensure_admin(db)
        except Exception as exc:  # 数据库可能还没起来；/health 会报 degraded。
            print(f"[startup] init_db skipped: {exc}")
    yield


# 全局唯一的 FastAPI 实例；uvicorn 通过 `app.main:app` 找到它。
# lifespan 负责启动期建表/补管理员，版本号同时写进 /health 便于确认发布版本。
app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    lifespan=lifespan,
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
    redoc_url=None,
)

# CORS：前端开发服务器（localhost:3000）与后端不同源，必须显式放行；
# allow_credentials 让浏览器带上 HttpOnly 会话 Cookie，所以 origin 不能用 *。
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

Path(settings.storage_dir).mkdir(parents=True, exist_ok=True)


@app.get("/media/{path:path}", include_in_schema=False)
def serve_media(path: str, _: Annotated[User, Depends(get_current_user)]) -> FileResponse:
    """登录后读取上传文件；防止匿名通过猜 URL 下载样衣图片与模型产物。"""
    root = Path(settings.storage_dir).resolve()
    target = (root / path).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(target)
# 三个 Router 的 prefix 各自独立：业务 /api/v1、认证 /api/v1/auth、
# 用户管理 /api/v1/users；拆开是为了让权限依赖一眼可见。
app.include_router(router)
app.include_router(auth_router)
app.include_router(users_router)
app.include_router(kg_text_router)


def _health() -> HealthResponse:
    """轻量健康检查：只确认数据库连接可用，不保证表和管理员已就绪。

    返回:
        HealthResponse：database=ok 时 status=ok，否则 status=degraded。
    """
    try:
        check_db()
        database = "ok"
    except Exception:
        database = "unavailable"
    return HealthResponse(
        status="ok" if database == "ok" else "degraded",
        app=settings.app_name,
        env=settings.app_env,
        version=settings.app_version,
        database=database,
    )


def _readiness() -> tuple[dict[str, str], bool]:
    """检查演示/生产真正可用所需的前置条件。

    数据库 ping 成功不代表能服务：空库没有表、没有管理员时登录会 500，
    所以这里额外检查表是否齐全、是否存在启用中的管理员、存储目录是否可写。
    部署流水线还会再探一次登录和真实静态资源。

    返回:
        (checks, ready)：checks 是“子系统名 → ok/错误摘要”；
        ready 为 True 仅当所有检查都是 ok。
    """
    checks: dict[str, str] = {}
    try:
        check_db()
        checks["database"] = "ok"
    except Exception as exc:  # noqa: BLE001 - report which subsystem is down
        checks["database"] = f"error: {type(exc).__name__}"
        return checks, False

    try:
        from app import models  # noqa: F401  (register tables on Base.metadata)

        with engine.connect() as conn:
            existing = set(inspect(conn).get_table_names())
            missing = sorted(set(Base.metadata.tables) - existing)
            checks["tables"] = "ok" if not missing else f"missing: {','.join(missing)}"
            if missing:
                return checks, False
            admins = conn.execute(
                text("select count(*) from users where role = 'admin' and is_active")
            ).scalar_one()
            checks["admin"] = "ok" if admins else "missing (run python -m scripts.init_db)"
    except Exception as exc:  # noqa: BLE001 - schema probe failed
        checks["tables"] = f"error: {type(exc).__name__}"
        return checks, False

    storage = Path(settings.storage_dir)
    try:
        storage.mkdir(parents=True, exist_ok=True)
        checks["storage"] = "ok" if os.access(storage, os.W_OK) else "not writable"
    except Exception as exc:  # noqa: BLE001 - storage mount missing/read-only
        checks["storage"] = f"error: {type(exc).__name__}"

    ready = all(value == "ok" for value in checks.values())
    return checks, ready


@app.get("/health", response_model=HealthResponse)
@app.get("/api/v1/health", response_model=HealthResponse)
def health() -> HealthResponse | JSONResponse:
    """健康检查端点（同时兼容带不带 /api/v1 前缀）。

    production 下会顺带跑 `_readiness()`：不 ready 时返回 503，
    让 docker/systemd/监控无法把空库或半初始化实例当成健康。
    development/test 只报数据库 ping，避免本地没库时探针反复失败。
    """
    payload = _health()
    if settings.app_env == "production":
        checks, ready = _readiness()
        if not ready:
            # 用 503 而不是 200：docker/systemd/监控/发布门禁都不能把
            # “空库或半初始化”当成健康，否则会把流量导进坏实例。
            return JSONResponse(
                status_code=503,
                content={
                    **payload.model_dump(),
                    "status": "not_ready",
                    "checks": checks,
                },
            )
    return payload


@app.get("/readyz", include_in_schema=False)
@app.get("/api/v1/readyz", include_in_schema=False)
def readyz() -> JSONResponse:
    """部署就绪探针：始终返回 JSON，用状态码表达 ready/not_ready。

    与 /health 的区别：/health 在非生产环境只 ping 数据库，
    /readyz 无论什么环境都检查表、管理员和存储目录，适合发布门禁。
    """
    checks, ready = _readiness()
    return JSONResponse(
        status_code=200 if ready else 503,
        content={
            "status": "ready" if ready else "not_ready",
            "app": settings.app_name,
            "env": settings.app_env,
            "version": settings.app_version,
            "checks": checks,
        },
    )
