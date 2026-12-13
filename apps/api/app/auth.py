"""认证与授权：密码哈希、JWT 签发/解析、FastAPI 依赖形式的“当前用户”和角色校验。

【职责】
1. `hash_password` / `verify_password`：argon2 单向哈希，数据库不存明文；
2. `create_access_token` / `_token_from_request`：签发和提取 JWT；
3. `get_current_user` / `get_optional_user` / `require_roles`：依赖注入式鉴权；
4. `ensure_admin`：首次启动时创建管理员，保证系统有一个可登录账号。

【被谁调用】
auth_routes.py（登录、注册、用户管理）、routes.py（写接口的角色依赖）、
main.py（启动时 ensure_admin）、tests/（直接构造 token 或覆盖依赖）。

【关键数据流】
登录：明文密码 → verify_password → 签发 JWT → Set-Cookie（HttpOnly）
请求：Cookie 或 Authorization: Bearer → jwt.decode → 查 User → 注入路由参数
失败：AuthError(401) 由 FastAPI 转成 JSON；角色不足抛 403。

【失败回退】token 缺失/过期/签名错/用户停用一律 401，不区分细节给前端
（避免枚举账号）；密码哈希损坏时 verify_password 返回 False 而不是 500。

【六步位置】不承载六步业务；它决定“谁能触发哪一步”，角色矩阵见 routes.py。
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Request, status
from pwdlib import PasswordHash
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import User

password_hash = PasswordHash.recommended()
settings = get_settings()

# JWT 签名算法；密钥来自 settings.auth_secret_key，生产必须覆盖默认值。
ALGORITHM = "HS256"


class AuthError(HTTPException):
    """认证失败的统一异常：默认 401 + “请先登录”。

    继承 HTTPException 是为了让 FastAPI 直接序列化成 {"detail": ...}；
    路由里不需要 try/except，抛出即可。
    """
    def __init__(self, detail: str = "请先登录") -> None:
        """初始化认证异常；默认 401 + “请先登录”，可由调用方覆盖 detail。"""
        super().__init__(status_code=status.HTTP_401_UNAUTHORIZED, detail=detail)


def hash_password(password: str) -> str:
    """把明文密码哈希成 argon2 字符串（含盐，每次结果不同）。

    参数:
        password: 明文密码。

    返回:
        str：可直接存入 users.password_hash 的哈希串。
    """
    return password_hash.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    """校验明文密码与数据库哈希是否匹配。

    参数:
        password: 用户本次输入的明文；
        password_hash: users.password_hash 字段。

    返回:
        bool：匹配为 True。哈希格式损坏/为空时捕获异常返回 False，
        避免脏数据把登录接口打成 500。
    """
    try:
        return password_hash.verify(password, hashed)
    except Exception:
        return False


def create_access_token(user: User) -> str:
    """为用户签发 HS256 JWT。

    参数:
        user: 已通过密码校验的 ORM 用户。

    返回:
        str：载荷含 sub（用户 id）、username、role、iat、exp。
        过期时间由 settings.auth_token_expire_minutes 决定（默认 8 小时）。
    """
    now = datetime.now(UTC)
    payload = {
        "sub": user.id,
        "username": user.username,
        "role": user.role,
        "iat": now,
        "exp": now + timedelta(minutes=settings.auth_token_expire_minutes),
    }
    return jwt.encode(payload, settings.auth_secret_key, algorithm=ALGORITHM)


def _token_from_request(request: Request) -> str | None:
    """从请求里提取 token：优先 Authorization: Bearer，其次会话 Cookie。

    为什么先看 Header：脚本/测试用 Bearer 更自然；浏览器登录后只有 Cookie。
    Header 解析大小写不敏感（HTTP 规范），所以统一 lower() 判断前缀。

    返回:
        str | None：没有可用凭证时返回 None，由调用方决定 401 还是匿名。
    """
    authorization = request.headers.get("Authorization", "")
    if authorization.lower().startswith("bearer "):
        return authorization[7:].strip() or None
    return request.cookies.get(settings.auth_cookie_name)


def get_current_user(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
) -> User:
    """FastAPI 依赖：解析凭证并返回启用中的用户，失败抛 401。

    参数:
        request: 用于读 Cookie；
        credentials: FastAPI 解析出的 Authorization 头（可为空）；
        db: 数据库会话。

    返回:
        User：必定存在且 is_active=True。

    异常:
        AuthError(401)：无 token、过期、签名无效、sub 非法、用户不存在或已停用。
        过期与无效分开提示，是为了让前端知道该刷新还是重新登录。
    """
    token = _token_from_request(request)
    if not token:
        raise AuthError()
    try:
        payload = jwt.decode(token, settings.auth_secret_key, algorithms=[ALGORITHM])
    except jwt.ExpiredSignatureError as exc:
        raise AuthError("登录已过期，请重新登录") from exc
    except jwt.PyJWTError as exc:
        raise AuthError("登录凭证无效") from exc

    user_id = payload.get("sub")
    if not isinstance(user_id, str):
        raise AuthError("登录凭证无效")
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise AuthError("账号不存在或已停用")
    return user


def get_optional_user(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
) -> User | None:
    """FastAPI 依赖：与 get_current_user 相同的解析逻辑，但失败返回 None。

    用途：商品列表、图片、长图、详情页等“登录能看、匿名也能看”的接口，
    匿名用户只看到公开数据；写接口仍使用 get_current_user / require_roles。
    """
    token = _token_from_request(request)
    if not token:
        return None
    try:
        payload = jwt.decode(token, settings.auth_secret_key, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        return None
    user_id = payload.get("sub")
    if not isinstance(user_id, str):
        return None
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        return None
    return user


def require_roles(*roles: str):
    """生成一个角色校验依赖，供路由用 `Depends(require_roles(...))` 挂载。

    参数:
        *roles: 允许的角色名（admin/labeler/reviewer/user）。

    返回:
        Callable：依赖函数，先解析当前用户，角色不在白名单时抛 403。
        403 而不是 401：身份已确认，只是没有权限。
    """
    def dependency(user: Annotated[User, Depends(get_current_user)]) -> User:
        """角色校验依赖：解析当前用户并检查 role 是否在白名单内。

        参数:
            user: FastAPI 注入的当前用户（get_current_user 已保证非空）。

        异常:
            HTTPException(403)：身份有效但角色不在允许列表。"""
        if user.role not in roles:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="没有权限执行此操作")
        return user

    return dependency


def ensure_admin(db: Session) -> None:
    """幂等地保证系统至少有一个管理员。

    逻辑：只要 users 表里存在任意 admin 就返回；否则用
    settings.admin_username / admin_password 创建首个管理员并 commit。
    这是部署引导，不是注册接口——公开注册永远只能创建普通 user。

    参数:
        db: 启动阶段创建的会话。

    异常:
        数据库不可达或用户名冲突时向上抛，由 main.py 决定是否让启动失败。
    """
    from uuid import uuid4

    if db.query(User).filter(User.role == "admin").first() is not None:
        return
    admin = User(
        id=str(uuid4()),
        username=settings.admin_username,
        display_name=settings.admin_display_name,
        password_hash=hash_password(settings.admin_password),
        role="admin",
        is_active=True,
    )
    db.add(admin)
    db.commit()
