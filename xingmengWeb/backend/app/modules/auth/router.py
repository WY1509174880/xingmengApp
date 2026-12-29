from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.base import get_db
from app.db.models import Notification, User, UserByokConfig, UserSession
from app.modules.auth.deps import get_current_user
from app.modules.billing.service import ensure_wallet
from app.shared.errors import AppError, not_found, unauthorized
from app.shared.moderation import check_rate_limit, check_text_safety, validate_public_http_url
from app.shared.security import (
    create_access_token,
    encrypt_secret,
    generate_refresh_token,
    hash_password,
    hash_token,
    verify_password,
)

router = APIRouter(prefix="/api/v1", tags=["auth"])


class RegisterReq(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=6, max_length=128)
    nickname: str | None = Field(default=None, max_length=64)
    email: str | None = Field(default=None, max_length=255)


class LoginReq(BaseModel):
    username: str
    password: str
    device_type: str = "web_desktop"


class RefreshReq(BaseModel):
    refresh_token: str


class PreferencesReq(BaseModel):
    theme_pref: str | None = Field(default=None, pattern="^(dark|light|sakura)$")
    nickname: str | None = Field(default=None, min_length=1, max_length=64)
    avatar_url: str | None = None
    bio: str | None = Field(default=None, max_length=300)
    reading_prefs_json: dict[str, Any] | None = None


class ChangePasswordReq(BaseModel):
    old_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=6, max_length=128)


class ByokConfigReq(BaseModel):
    provider_type: str = Field(default="openai_compat", pattern="^(openai_compat|anthropic_native|gemini_native)$")
    base_url: str = Field(min_length=8, max_length=500)
    api_key: str = Field(default="", max_length=500)
    model_name: str = Field(min_length=1, max_length=120)
    is_enabled: bool = True


class TokenResp(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user_id: str
    username: str
    nickname: str
    role: str


async def _issue_tokens(
    db: AsyncSession, user: User, device_type: str, ip_address: str | None
) -> TokenResp:
    settings = get_settings()
    refresh_raw = generate_refresh_token()
    session_row = UserSession(
        user_id=user.id,
        refresh_token_hash=hash_token(refresh_raw),
        device_type=device_type,
        ip_address=ip_address,
        expires_at=datetime.now(UTC) + timedelta(days=settings.jwt_refresh_expire_days),
    )
    db.add(session_row)
    await db.flush()
    access = create_access_token(str(user.id), user.role)
    return TokenResp(
        access_token=access,
        refresh_token=refresh_raw,
        user_id=str(user.id),
        username=user.username,
        nickname=user.nickname,
        role=user.role,
    )


@router.post("/auth/register", response_model=TokenResp, status_code=201)
async def register(body: RegisterReq, request: Request, db: AsyncSession = Depends(get_db)) -> TokenResp:
    ip = request.client.host if request.client else "local"
    await check_rate_limit(f"reg:{ip}:{body.username}", max_hits=30, window_sec=60)
    exists = await db.scalar(select(User).where(User.username == body.username))
    if exists is not None:
        raise AppError("USERNAME_EXISTS", "用户名已存在", 409)
    if body.email:
        email_exists = await db.scalar(select(User).where(User.email == body.email))
        if email_exists is not None:
            raise AppError("EMAIL_EXISTS", "邮箱已被注册", 409)

    safe_nick = await check_text_safety(db, body.nickname or body.username, field_name="昵称")
    user = User(
        username=body.username,
        email=body.email,
        password_hash=hash_password(body.password),
        nickname=safe_nick,
        role="user",
    )
    db.add(user)
    await db.flush()
    await ensure_wallet(db, user.id)
    tokens = await _issue_tokens(
        db, user, "web_desktop", request.client.host if request.client else None
    )
    await db.commit()
    return tokens


@router.post("/auth/login", response_model=TokenResp)
async def login(body: LoginReq, request: Request, db: AsyncSession = Depends(get_db)) -> TokenResp:
    ip = request.client.host if request.client else "local"
    await check_rate_limit(f"login:{ip}:{body.username}", max_hits=40, window_sec=60)
    user = await db.scalar(select(User).where(User.username == body.username))
    if user is None or not verify_password(user.password_hash, body.password):
        raise unauthorized("用户名或密码错误")
    if user.status != "active":
        raise unauthorized("账号已被禁用")
    tokens = await _issue_tokens(
        db, user, body.device_type, request.client.host if request.client else None
    )
    await db.commit()
    return tokens


@router.post("/auth/refresh", response_model=TokenResp)
async def refresh(body: RefreshReq, request: Request, db: AsyncSession = Depends(get_db)) -> TokenResp:
    token_hash = hash_token(body.refresh_token)
    sess = await db.scalar(select(UserSession).where(UserSession.refresh_token_hash == token_hash))
    now = datetime.now(UTC)
    if sess is None or sess.revoked_at is not None:
        raise unauthorized("刷新令牌无效或已吊销")
    exp = sess.expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=UTC)
    if exp <= now:
        raise unauthorized("刷新令牌已过期")

    user = await db.get(User, sess.user_id)
    if user is None or user.status != "active":
        raise unauthorized("账号不可用")

    # Rotate refresh token
    sess.revoked_at = now
    tokens = await _issue_tokens(
        db, user, sess.device_type, request.client.host if request.client else None
    )
    await db.commit()
    return tokens


@router.post("/auth/logout")
async def logout(body: RefreshReq, db: AsyncSession = Depends(get_db)) -> dict[str, bool]:
    token_hash = hash_token(body.refresh_token)
    sess = await db.scalar(select(UserSession).where(UserSession.refresh_token_hash == token_hash))
    if sess is not None and sess.revoked_at is None:
        sess.revoked_at = datetime.now(UTC)
        await db.commit()
    return {"ok": True}


@router.get("/me")
async def get_me(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict[str, object]:
    wallet = await ensure_wallet(db, user.id)
    unread = await db.scalar(
        select(func.count())
        .select_from(Notification)
        .where(Notification.recipient_id == user.id, Notification.is_read.is_(False))
    )
    await db.commit()
    return {
        "id": str(user.id),
        "username": user.username,
        "nickname": user.nickname,
        "avatar_url": user.avatar_url,
        "bio": user.bio,
        "reading_prefs_json": user.reading_prefs_json,
        "role": user.role,
        "pro_tier": user.pro_tier,
        "pro_expires_at": user.pro_expires_at.isoformat() if user.pro_expires_at else None,
        "theme_pref": user.theme_pref,
        "wallet": {
            "available_stardust": float(wallet.available_stardust),
            "frozen_stardust": float(wallet.frozen_stardust),
        },
        "unread_notifications": int(unread or 0),
    }


@router.patch("/me/preferences")
async def update_preferences(
    body: PreferencesReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    if body.theme_pref is not None:
        user.theme_pref = body.theme_pref
    if body.nickname is not None:
        user.nickname = await check_text_safety(db, body.nickname, field_name="昵称")
    if body.avatar_url is not None:
        user.avatar_url = body.avatar_url
    if body.bio is not None:
        user.bio = await check_text_safety(db, body.bio, field_name="个人简介")
    if body.reading_prefs_json is not None:
        user.reading_prefs_json = body.reading_prefs_json
    await db.commit()
    return {
        "theme_pref": user.theme_pref,
        "nickname": user.nickname,
        "avatar_url": user.avatar_url,
        "bio": user.bio,
        "reading_prefs_json": user.reading_prefs_json,
    }


@router.post("/auth/change-password")
async def change_password(
    body: ChangePasswordReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, bool]:
    if not verify_password(user.password_hash, body.old_password):
        raise unauthorized("当前密码不正确")
    user.password_hash = hash_password(body.new_password)
    now = datetime.now(UTC)
    sessions = (
        await db.scalars(
            select(UserSession).where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
        )
    ).all()
    for s in sessions:
        s.revoked_at = now
    await db.commit()
    return {"ok": True}


@router.get("/auth/sessions")
async def list_my_sessions(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    rows = (
        await db.scalars(
            select(UserSession)
            .where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
            .order_by(desc(UserSession.created_at))
            .limit(20)
        )
    ).all()
    return {
        "items": [
            {
                "id": str(s.id),
                "device_type": s.device_type,
                "ip_address": s.ip_address,
                "created_at": s.created_at.isoformat(),
                "expires_at": s.expires_at.isoformat(),
            }
            for s in rows
        ]
    }


@router.delete("/auth/sessions/{session_id}")
async def revoke_my_session(
    session_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, bool]:
    sess = await db.get(UserSession, session_id)
    if sess is None or sess.user_id != user.id:
        raise not_found("登录设备会话不存在")
    sess.revoked_at = datetime.now(UTC)
    await db.commit()
    return {"revoked": True}


@router.delete("/me")
async def delete_account(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, bool]:
    """App Store / compliance account deletion (anonymizes PII and revokes all sessions)."""
    user.status = "deleted"
    user.email = None
    user.phone = None
    user.nickname = "已注销用户"
    user.bio = ""
    now = datetime.now(UTC)
    sessions = (
        await db.scalars(
            select(UserSession).where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
        )
    ).all()
    for s in sessions:
        s.revoked_at = now
    await db.commit()
    return {"deleted": True}


@router.get("/me/byok")
async def get_my_byok(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    cfg = await db.scalar(select(UserByokConfig).where(UserByokConfig.user_id == user.id))
    if cfg is None:
        return {"is_enabled": False, "provider_type": "openai_compat", "base_url": "", "model_name": "", "has_api_key": False}
    return {
        "is_enabled": cfg.is_enabled,
        "provider_type": cfg.provider_type,
        "base_url": cfg.base_url,
        "model_name": cfg.model_name,
        "has_api_key": bool(cfg.api_key_encrypted),
    }


@router.put("/me/byok")
async def save_my_byok(
    body: ByokConfigReq,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    safe_url = validate_public_http_url(body.base_url, allow_localhost=False)
    cfg = await db.scalar(select(UserByokConfig).where(UserByokConfig.user_id == user.id))
    if cfg is None:
        cfg = UserByokConfig(
            user_id=user.id,
            provider_type=body.provider_type,
            base_url=safe_url,
            api_key_encrypted=encrypt_secret(body.api_key),
            model_name=body.model_name,
            is_enabled=body.is_enabled,
        )
        db.add(cfg)
    else:
        cfg.provider_type = body.provider_type
        cfg.base_url = safe_url
        if body.api_key:
            cfg.api_key_encrypted = encrypt_secret(body.api_key)
        cfg.model_name = body.model_name
        cfg.is_enabled = body.is_enabled
    await db.commit()
    return {
        "is_enabled": cfg.is_enabled,
        "provider_type": cfg.provider_type,
        "base_url": cfg.base_url,
        "model_name": cfg.model_name,
        "has_api_key": bool(cfg.api_key_encrypted),
    }
