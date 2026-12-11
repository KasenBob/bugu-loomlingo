import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import inspect, text

from app.auth import ensure_admin
from app.auth_routes import auth_router, users_router
from app.config import get_settings
from app.db import Base, SessionLocal, check_db, engine, init_db
from app.routes import router
from app.schemas import HealthResponse

settings = get_settings()


@asynccontextmanager
async def lifespan(_: FastAPI):
    Path(settings.storage_dir).mkdir(parents=True, exist_ok=True)
    if settings.app_env == "production":
        # Bootstrap the schema and first admin before serving traffic. An empty
        # database must fail the unit instead of answering /health with 200.
        # init_db is idempotent; column changes still need a real migration.
        init_db()
        with SessionLocal() as db:
            ensure_admin(db)
    elif settings.app_env == "development":
        try:
            init_db()
            with SessionLocal() as db:
                ensure_admin(db)
        except Exception as exc:  # DB may not be up yet; /health will report it.
            print(f"[startup] init_db skipped: {exc}")
    yield


app = FastAPI(title=settings.app_name, version=settings.app_version, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

Path(settings.storage_dir).mkdir(parents=True, exist_ok=True)
app.mount("/media", StaticFiles(directory=settings.storage_dir), name="media")
app.include_router(router)
app.include_router(auth_router)
app.include_router(users_router)


def _health() -> HealthResponse:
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
    """Check the things the demo needs before it can serve a real request.

    Database ping alone is not enough: a production database can be reachable
    while empty (no tables, no admin), which makes login fail with a 500. The
    deploy pipeline also probes login and a real static asset.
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
    payload = _health()
    if settings.app_env == "production":
        checks, ready = _readiness()
        if not ready:
            # 503 so docker/systemd/monitoring and deploy gates cannot treat an
            # empty or half-initialised database as healthy.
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
