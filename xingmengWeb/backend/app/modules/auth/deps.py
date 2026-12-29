from __future__ import annotations

import uuid

from fastapi import Depends, Header
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import get_db
from app.db.models import User
from app.shared.errors import forbidden, unauthorized
from app.shared.security import decode_access_token


async def get_current_user(
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> User:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise unauthorized("缺少 Bearer 访问令牌")
    token = authorization.split(" ", 1)[1].strip()
    payload = decode_access_token(token)
    try:
        uid = uuid.UUID(str(payload["sub"]))
    except ValueError as exc:
        raise unauthorized("令牌用户标识无效") from exc
    user = await db.get(User, uid)
    if user is None or user.status != "active":
        raise unauthorized("账号不存在或已被禁用")
    return user


async def get_optional_user(
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> User | None:
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    try:
        return await get_current_user(authorization=authorization, db=db)
    except Exception:
        return None


async def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role not in {"operator", "super_admin", "moderator"}:
        raise forbidden("需要后台管理员权限")
    return user
