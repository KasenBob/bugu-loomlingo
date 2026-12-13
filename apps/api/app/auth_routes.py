from __future__ import annotations

from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.auth import (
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

auth_router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
users_router = APIRouter(prefix="/api/v1/users", tags=["users"])

DbSession = Annotated[Session, Depends(get_db)]


def _set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=settings.auth_cookie_name,
        value=token,
        httponly=True,
        samesite="lax",
        secure=settings.app_env == "production",
        max_age=settings.auth_token_expire_minutes * 60,
        path="/",
    )


@auth_router.post("/register", response_model=LoginResponse, status_code=201)
def register(payload: RegisterRequest, response: Response, db: DbSession) -> LoginResponse:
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
    response.delete_cookie(settings.auth_cookie_name, path="/")
    return {"ok": True}


@auth_router.get("/me", response_model=UserOut)
def me(user: Annotated[User, Depends(get_current_user)]) -> User:
    return user


@users_router.get("", response_model=list[UserOut])
def list_users(
    _: Annotated[User, Depends(require_roles("admin"))],
    db: DbSession,
) -> list[User]:
    return db.query(User).order_by(User.created_at.asc()).all()


@users_router.post("", response_model=UserOut, status_code=201)
def create_user(
    payload: UserCreate,
    _: Annotated[User, Depends(require_roles("admin"))],
    db: DbSession,
) -> User:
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
