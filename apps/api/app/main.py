from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.auth import ensure_admin
from app.auth_routes import auth_router, users_router
from app.config import get_settings
from app.db import SessionLocal, check_db, init_db
from app.routes import router
from app.schemas import HealthResponse

settings = get_settings()


@asynccontextmanager
async def lifespan(_: FastAPI):
    Path(settings.storage_dir).mkdir(parents=True, exist_ok=True)
    if settings.app_env == "development":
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


@app.get("/health", response_model=HealthResponse)
@app.get("/api/v1/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return _health()
