from __future__ import annotations

import base64
import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.fernet import Fernet

from app.config import get_settings
from app.shared.errors import unauthorized

_ph = PasswordHasher()


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _ph.verify(password_hash, password)
    except VerifyMismatchError:
        return False


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def create_access_token(user_id: str, role: str) -> str:
    settings = get_settings()
    now = datetime.now(UTC)
    payload: dict[str, Any] = {
        "sub": user_id,
        "role": role,
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=settings.jwt_access_expire_minutes)).timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict[str, Any]:
    settings = get_settings()
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except jwt.ExpiredSignatureError as exc:
        raise unauthorized("访问令牌已过期，请刷新登录") from exc
    except jwt.InvalidTokenError as exc:
        raise unauthorized("无效的访问令牌") from exc
    if payload.get("type") != "access" or not payload.get("sub"):
        raise unauthorized("令牌类型无效")
    return payload


def _fernet() -> Fernet:
    raw = hashlib.sha256(get_settings().encryption_key.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(raw))


def encrypt_secret(plaintext: str) -> str:
    if not plaintext:
        return ""
    return _fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")


_PROVIDER_PREFIX = "llm:v1:"


def encrypt_provider_secret(plaintext: str) -> str:
    """Preserve existing deployments and keep the relay key separate from app secrets."""
    key = get_settings().llm_provider_encryption_key
    if not plaintext or not key:
        return encrypt_secret(plaintext)
    return _PROVIDER_PREFIX + Fernet(key.encode("ascii")).encrypt(plaintext.encode()).decode("ascii")


def decrypt_secret(ciphertext: str) -> str:
    if not ciphertext:
        return ""
    if ciphertext.startswith(_PROVIDER_PREFIX):
        key = get_settings().llm_provider_encryption_key
        if not key:
            raise RuntimeError("LLM_PROVIDER_ENCRYPTION_KEY is required for this provider")
        token = ciphertext.removeprefix(_PROVIDER_PREFIX).encode("ascii")
        return Fernet(key.encode("ascii")).decrypt(token).decode("utf-8")
    return _fernet().decrypt(ciphertext.encode("ascii")).decode("utf-8")
