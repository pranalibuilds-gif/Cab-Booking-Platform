import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import get_settings
from app.models.user import UserRole

password_hasher = PasswordHasher()
TokenType = Literal["access", "refresh"]


class TokenError(ValueError):
    pass


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def verify_password(password: str, hashed_password: str) -> bool:
    try:
        return password_hasher.verify(hashed_password, password)
    except (InvalidHashError, VerificationError, VerifyMismatchError):
        return False


async def hash_password_async(password: str) -> str:
    return await asyncio.to_thread(hash_password, password)


async def verify_password_async(password: str, hashed_password: str) -> bool:
    return await asyncio.to_thread(verify_password, password, hashed_password)


def _encode_token(payload: dict[str, Any]) -> str:
    settings = get_settings()
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def create_access_token(user_id: uuid.UUID, role: UserRole) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    return _encode_token(
        {
            "sub": str(user_id),
            "role": role.value,
            "type": "access",
            "iat": now,
            "exp": now + timedelta(minutes=settings.access_token_expire_minutes),
        }
    )


def create_refresh_token(user_id: uuid.UUID) -> tuple[str, uuid.UUID, datetime]:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    token_id = uuid.uuid4()
    expires_at = now + timedelta(days=settings.refresh_token_expire_days)
    token = _encode_token(
        {
            "sub": str(user_id),
            "jti": str(token_id),
            "type": "refresh",
            "iat": now,
            "exp": expires_at,
        }
    )
    return token, token_id, expires_at


def decode_token(token: str, expected_type: TokenType) -> dict[str, Any]:
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["exp", "iat", "sub", "type"]},
        )
    except jwt.InvalidTokenError as exc:
        raise TokenError("Invalid or expired token") from exc

    if not isinstance(payload, dict) or payload.get("type") != expected_type:
        raise TokenError("Invalid token type")
    if not isinstance(payload.get("sub"), str):
        raise TokenError("Invalid token subject")
    if expected_type == "access" and not isinstance(payload.get("role"), str):
        raise TokenError("Invalid access token claims")
    if expected_type == "refresh" and not isinstance(payload.get("jti"), str):
        raise TokenError("Invalid refresh token claims")
    return payload
