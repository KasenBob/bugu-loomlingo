"""轻量 Redis 限流：保护付费 AI 接口，Redis 异常时 fail-open。"""
from __future__ import annotations

import logging

from fastapi import HTTPException
from redis import Redis

from app.config import get_settings
from app.models import User

logger = logging.getLogger(__name__)
_client: Redis | None = None


def _redis() -> Redis:
    global _client
    if _client is None:
        settings = get_settings()
        _client = Redis.from_url(
            settings.redis_url,
            socket_timeout=1.0,
            socket_connect_timeout=1.0,
            decode_responses=True,
        )
    return _client


def check_ai_rate_limit(user: User, bucket: str, limit: int = 20, window: int = 60) -> None:
    """生产环境按用户限制 AI 调用频率；开发/测试不限制，Redis 异常不影响业务。"""
    settings = get_settings()
    if settings.app_env.strip().lower() != "production":
        return
    key = f"bugu:rate:{bucket}:{user.id}"
    try:
        client = _redis()
        count = client.incr(key)
        if count == 1:
            client.expire(key, window)
        if count > limit:
            raise HTTPException(
                status_code=429,
                detail=f"AI 请求过于频繁，请 {window} 秒后再试",
            )
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - 限流不能因为 Redis 故障阻断主业务
        logger.warning("Redis 限流不可用，按放行处理：%s", exc)
