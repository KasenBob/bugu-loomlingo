"""认证与用户管理路由：登录/注册/登出/当前用户 + 管理员的用户 CRUD。

【职责】
- `auth_router`（/api/v1/auth）：register、login、logout、me；
- `users_router`（/api/v1/users）：list/create/update/delete，全部仅 admin。

【被谁调用】main.py 通过 `app.include_router` 挂载；前端登录页、用户管理页调用。

【关键数据流】
登录成功 → 签发 JWT → 写 HttpOnly Cookie + 返回 token；
后续请求 → Cookie/Bearer → auth.get_current_user → 路由参数 user。
用户管理直接读写 users 表；删除前检查是否有关联样衣/标注。

【权限矩阵】
register/login/logout：匿名可访问；me：需要有效登录；
users/*：仅 admin。管理员不能停用自己、不能取消自己的 admin、不能删除自己。

【失败语义】
401：未登录/凭证失效/密码错；403：账号停用或权限不足；
409：用户名重复、用户仍有关联数据不能删；400：自我操作保护。

【事务边界】每个写接口自己 commit；注册/建用户冲突时 rollback 后转 409，
避免会话停在失败事务里影响后续查询。
"""
from __future__ import annotations

from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.auth import (
    _token_from_request,
    create_access_token,
    get_current_user,
    hash_password,
    require_roles,
    settings,
    verify_password,
)
from app.db import get_db
from app.models import Annotation, Product, User
from app.schemas import (
    LoginRequest,
    LoginResponse,
    RegisterRequest,
    UserCreate,
    UserOut,
    UserUpdate,
)

# ==================== 认证：注册 / 登录 / 登出 / 当前用户 ====================
auth_router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

# ==================== 用户管理：仅 admin ====================
# 与认证路由分开 prefix，前端可以按前缀整体做权限拦截。
users_router = APIRouter(prefix="/api/v1/users", tags=["users"])

DbSession = Annotated[Session, Depends(get_db)]


def _set_session_cookie(response: Response, token: str) -> None:
    """把 JWT 写进 HttpOnly Cookie。

    为什么用 Cookie：浏览器自动携带，前端 JS 读不到 token，降低 XSS 盗取风险；
    samesite=lax 允许顶层导航带 Cookie，同时挡住大部分跨站 POST；
    secure 只在 production 打开，否则本地 http 调试无法写入。

    参数:
        response: 当前响应对象；
        token: create_access_token 的结果。
    """
    response.set_cookie(
        key=settings.auth_cookie_name,
        value=token,
        httponly=True,
        samesite="lax",
        secure=settings.auth_cookie_secure,
        max_age=settings.auth_token_expire_minutes * 60,
        path="/",
    )


@auth_router.post("/register", response_model=LoginResponse, status_code=201)
def register(payload: RegisterRequest, response: Response, db: DbSession) -> LoginResponse:
    """自助注册普通卖家账号，成功后直接登录。

    参数:
        payload: 用户名/显示名/密码；
        response: 用于写会话 Cookie；
        db: 数据库会话。

    返回:
        LoginResponse：token + 用户信息（201）。

    异常:
        409：用户名已存在（先查再插，唯一约束兜底并发）。
        注册角色固定为 user，不接受前端指定 role。
    """
    exists = db.query(User).filter(User.username == payload.username).one_or_none()
    if exists is not None:
        raise HTTPException(status_code=409, detail="用户名已存在")
    user = User(
        id=str(uuid4()),
        username=payload.username,
        display_name=payload.display_name,
        password_hash=hash_password(payload.password),
        role="user",
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    token = create_access_token(user)
    _set_session_cookie(response, token)
    return LoginResponse(access_token=token, user=UserOut.model_validate(user))


@auth_router.post("/login", response_model=LoginResponse)
def login(payload: LoginRequest, response: Response, db: DbSession) -> LoginResponse:
    """用户名密码登录。

    异常:
        401：用户不存在或密码错误——两种情况合并提示，避免枚举账号；
        403：账号已停用，提示联系管理员。
        成功时同时写 Cookie 并在 body 返回 token（给非浏览器客户端）。
    """
    user = db.query(User).filter(User.username == payload.username).one_or_none()
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码不正确",
        )
    if not user.is_active:
        raise HTTPException(status_code=403, detail="账号已停用，请联系管理员")

    token = create_access_token(user)
    _set_session_cookie(response, token)
    return LoginResponse(access_token=token, user=UserOut.model_validate(user))


@auth_router.post("/logout")
def logout(response: Response) -> dict[str, bool]:
    """登出：删除会话 Cookie。

    JWT 本身无状态，服务端不维护黑名单；删除 Cookie 后浏览器不再携带，
    已签发的 token 在过期前仍可被脚本使用，这是演示系统的取舍。
    """
    response.delete_cookie(settings.auth_cookie_name, path="/")
    return {"ok": True}


@auth_router.get("/me", response_model=UserOut)
def me(
    request: Request,
    response: Response,
    user: Annotated[User, Depends(get_current_user)],
) -> User:
    """返回当前登录用户；同时把 Bearer 会话补写成 HttpOnly Cookie。

    兼容旧客户端：localStorage 里还留着 token 但浏览器没有 Cookie 时，
    列表接口能靠 Bearer 工作，图片却会因 /media 要求 Cookie 而 403/401。
    前端每次加载都会调 /me，因此这里补一次 Set-Cookie 即可自动恢复图片。
    """
    token = _token_from_request(request)
    if token:
        _set_session_cookie(response, token)
    return user


@users_router.get("", response_model=list[UserOut])
def list_users(
    _: Annotated[User, Depends(require_roles("admin"))],
    db: DbSession,
) -> list[User]:
    """管理员查看全部用户，按创建时间升序（最早的管理员在前）。"""
    return db.query(User).order_by(User.created_at.asc()).all()


@users_router.post("", response_model=UserOut, status_code=201)
def create_user(
    payload: UserCreate,
    _: Annotated[User, Depends(require_roles("admin"))],
    db: DbSession,
) -> User:
    """管理员创建账号，可指定角色。

    异常:
        409：用户名重复；422：字段不符合 UserCreate 约束。
        与 register 的区别：这里可以创建 admin/labeler/reviewer。
    """
    exists = db.query(User).filter(User.username == payload.username).one_or_none()
    if exists is not None:
        raise HTTPException(status_code=409, detail="用户名已存在")
    user = User(
        id=str(uuid4()),
        username=payload.username,
        display_name=payload.display_name,
        password_hash=hash_password(payload.password),
        role=payload.role,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@users_router.patch("/{user_id}", response_model=UserOut)
def update_user(
    user_id: str,
    payload: UserUpdate,
    current: Annotated[User, Depends(require_roles("admin"))],
    db: DbSession,
) -> User:
    """管理员修改用户资料/角色/启用状态/密码。

    保护规则（400）:
    - 不能把自己的 is_active 改为 False；
    - 不能把自己的 role 改成非 admin。
    这两条防止管理员误操作把自己锁在系统外。
    """
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")

    if user.id == current.id:
        if payload.is_active is False:
            raise HTTPException(status_code=400, detail="不能停用自己的账号")
        if payload.role is not None and payload.role != "admin":
            raise HTTPException(status_code=400, detail="不能取消自己的管理员角色")

    if payload.display_name is not None:
        user.display_name = payload.display_name
    if payload.password is not None:
        user.password_hash = hash_password(payload.password)
    if payload.role is not None:
        user.role = payload.role
    if payload.is_active is not None:
        user.is_active = payload.is_active

    db.commit()
    db.refresh(user)
    return user


@users_router.delete("/{user_id}", status_code=204)
def delete_user(
    user_id: str,
    current: Annotated[User, Depends(require_roles("admin"))],
    db: DbSession,
) -> Response:
    """管理员删除用户；有历史数据时拒绝，改用停用。

    为什么先统计再删：products.owner_id 和 annotations.labeler_id 都是
    ON DELETE SET NULL，直接删会让历史样衣/标注失去归属；409 提示保留数据。
    删除自己返回 400，避免把最后一个管理员删掉。
    """
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    if user.id == current.id:
        raise HTTPException(status_code=400, detail="不能删除自己的账号")

    products = db.query(Product).filter(Product.owner_id == user_id).count()
    annotations = (
        db.query(Annotation)
        .filter(or_(Annotation.labeler_id == user_id, Annotation.reviewer_id == user_id))
        .count()
    )
    if products or annotations:
        raise HTTPException(
            status_code=409,
            detail="该用户已有样衣或标注记录，请改用停用，保留历史数据",
        )
    db.delete(user)
    db.commit()
    return Response(status_code=204)
