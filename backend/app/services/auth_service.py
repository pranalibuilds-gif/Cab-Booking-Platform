import uuid
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import (
    TokenError,
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password_async,
    verify_password_async,
)
from app.models.auth_session import AuthSession
from app.models.user import User, UserRole
from app.repositories.user_repo import UserRepository
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse

INVALID_CREDENTIALS = "Invalid email or password"
INVALID_REFRESH_TOKEN = "Invalid or expired refresh token"


class AuthService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.users = UserRepository(session)

    async def register(self, request: RegisterRequest) -> User:
        email = str(request.email).strip().lower()
        phone = request.phone.strip()
        if await self.users.get_by_email(email) is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Email is already registered")
        if await self.users.get_by_phone(phone) is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Phone number is already registered")

        user = User(
            email=email,
            hashed_password=await hash_password_async(request.password),
            full_name=request.full_name.strip(),
            phone=phone,
            role=request.role,
        )
        try:
            async with self.session.begin_nested():
                await self.users.add(user)
        except IntegrityError as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, "Email or phone number is already registered") from exc

        await self.session.commit()
        await self.session.refresh(user)
        return user

    async def login(self, request: LoginRequest) -> TokenResponse:
        user = await self.users.get_by_email(str(request.email).strip().lower())
        valid_password = await verify_password_async(
            request.password,
            user.hashed_password if user is not None else _DUMMY_PASSWORD_HASH,
        )
        if user is None or not user.is_active or not valid_password:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, INVALID_CREDENTIALS)
        return await self._issue_tokens(user)

    async def refresh(self, token: str) -> TokenResponse:
        try:
            payload = decode_token(token, expected_type="refresh")
            user_id = uuid.UUID(payload["sub"])
            token_id = uuid.UUID(payload["jti"])
        except (TokenError, ValueError, KeyError) as exc:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, INVALID_REFRESH_TOKEN) from exc

        auth_session = await self.users.get_refresh_session(token_id, for_update=True)
        now = datetime.now(timezone.utc)
        if (
            auth_session is None
            or auth_session.user_id != user_id
            or auth_session.revoked_at is not None
            or auth_session.expires_at <= now
        ):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, INVALID_REFRESH_TOKEN)

        user = await self.users.get_by_id(user_id)
        if user is None or not user.is_active:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, INVALID_REFRESH_TOKEN)

        auth_session.revoked_at = now
        tokens = self._make_tokens(user)
        try:
            async with self.session.begin_nested():
                await self.users.add_refresh_session(
                    AuthSession(
                        user_id=user.id,
                        token_id=tokens[1],
                        expires_at=tokens[2],
                    )
                )
        except IntegrityError as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, "Could not rotate refresh token") from exc

        await self.session.commit()
        return tokens[0]

    async def _issue_tokens(self, user: User) -> TokenResponse:
        tokens = self._make_tokens(user)
        self.session.add(
            AuthSession(
                user_id=user.id,
                token_id=tokens[1],
                expires_at=tokens[2],
            )
        )
        await self.session.commit()
        return tokens[0]

    @staticmethod
    def _make_tokens(user: User) -> tuple[TokenResponse, uuid.UUID, datetime]:
        access_token = create_access_token(user.id, user.role)
        refresh_token, token_id, expires_at = create_refresh_token(user.id)
        return (
            TokenResponse(access_token=access_token, refresh_token=refresh_token),
            token_id,
            expires_at,
        )


_DUMMY_PASSWORD_HASH = "$argon2id$v=19$m=65536,t=3,p=4$U0xkRFdYa1F0bFVVbU1Zdw$3g0cR84dDwsx10T1vK2D7xBpdELN9L4E2PwVXVV/E+Y"
