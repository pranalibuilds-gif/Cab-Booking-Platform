import json
import uuid

from fastapi import APIRouter, Depends, Query, WebSocket, WebSocketDisconnect
from fastapi.exceptions import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_redis
from app.api.ws.manager import websocket_manager
from app.core.database import get_db
from app.core.security import TokenError, decode_token
from app.models.driver import DriverProfile
from app.models.user import User, UserRole
from app.repositories.driver_repo import DriverRepository
from app.repositories.geo_repo import GeoRepository
from app.repositories.ride_repo import RideRepository
from app.repositories.user_repo import UserRepository
from app.schemas.ride import DriverLocationUpdateRequest
from app.services.driver_service import DriverService
from app.services.realtime_service import RealtimePublisher
from app.services.ride_service import RideService

router = APIRouter()


class ClientEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str
    payload: dict[str, object] = Field(default_factory=dict)


async def _authenticate_socket(
    websocket: WebSocket,
    token: str | None,
    required_role: UserRole,
    session: AsyncSession,
) -> User | None:
    if not token:
        await websocket.accept()
        await websocket.close(code=4401, reason="Access token required")
        return None
    try:
        claims = decode_token(token, expected_type="access")
        user_id = uuid.UUID(claims["sub"])
        role = UserRole(claims["role"])
    except (TokenError, ValueError, KeyError):
        await websocket.accept()
        await websocket.close(code=4401, reason="Invalid or expired access token")
        return None

    user = await UserRepository(session).get_by_id(user_id)
    if user is None or not user.is_active or user.role != role:
        await websocket.accept()
        await websocket.close(code=4401, reason="Invalid or inactive user")
        return None
    if role != required_role:
        await websocket.accept()
        await websocket.close(code=4403, reason=f"{required_role.value} role required")
        return None
    return user


async def _ready_payload(
    user: User,
    session: AsyncSession,
    geo: GeoRepository,
) -> tuple[dict[str, object], uuid.UUID | None]:
    ride = await RideRepository(session).get_active_ride_for_user(user.id, user.role)
    ride_payload = None
    ride_id = None
    driver_location = None
    if ride is not None:
        ride_id = ride.id
        ride_payload = await RideService(session, geo).hydrate_response(ride)
        if ride.driver_id is not None:
            location = await geo.get_driver_location(ride.driver_id)
            if location is not None:
                driver_location = {"lat": location[0], "lng": location[1]}
    return (
        {
            "user_id": str(user.id),
            "role": user.role.value,
            "active_ride": ride_payload,
            "driver_location": driver_location,
        },
        ride_id,
    )


async def _send_error(websocket: WebSocket, detail: str) -> None:
    await websocket.send_json(RealtimePublisher.make_event("error", {"detail": detail}))


async def _serve_socket(
    websocket: WebSocket,
    user: User,
    session: AsyncSession,
    redis: Redis,
) -> None:
    geo = GeoRepository(redis)
    ready, active_ride_id = await _ready_payload(user, session, geo)
    await websocket_manager.connect(
        websocket,
        redis,
        user.id,
        active_ride_id=active_ride_id,
        ready_event=RealtimePublisher.make_event("connection.ready", ready),
    )

    try:
        while True:
            raw_message = await websocket.receive_text()
            try:
                body = json.loads(raw_message)
            except json.JSONDecodeError:
                await _send_error(websocket, "Message must be valid JSON")
                continue
            try:
                event = ClientEvent.model_validate(body)
            except ValidationError as exc:
                await _send_error(websocket, exc.errors()[0]["msg"])
                continue

            if event.type == "ping":
                await websocket.send_json(RealtimePublisher.make_event("pong", {}))
                continue
            if event.type != "driver.location_update" or user.role != UserRole.DRIVER:
                await _send_error(websocket, "Unsupported message type")
                continue

            try:
                location = DriverLocationUpdateRequest.model_validate(event.payload)
            except ValidationError as exc:
                await _send_error(websocket, exc.errors()[0]["msg"])
                continue
            try:
                await DriverService(session, geo).update_location(user, location)
                active_ride = await RideRepository(session).get_active_ride_for_user(
                    user.id,
                    UserRole.DRIVER,
                )
                if active_ride is not None:
                    await RealtimePublisher(redis).publish_to_ride(
                        active_ride.id,
                        "driver.location_updated",
                        {
                            "ride_id": str(active_ride.id),
                            "driver_id": str(user.id),
                            "lat": location.lat,
                            "lng": location.lng,
                        },
                    )
            except HTTPException as exc:
                await _send_error(websocket, str(exc.detail))
            except RedisError:
                await _send_error(websocket, "Real-time location service is unavailable")
    except WebSocketDisconnect:
        pass
    finally:
        await websocket_manager.disconnect(websocket)


@router.websocket("/ws/driver")
async def driver_websocket(
    websocket: WebSocket,
    token: str | None = Query(default=None),
    session: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> None:
    user = await _authenticate_socket(websocket, token, UserRole.DRIVER, session)
    if user is None:
        return
    profile = await DriverRepository(session).get_by_user_id(user.id)
    if profile is None or not profile.is_verified:
        await websocket.accept()
        await websocket.close(code=4403, reason="Verified driver profile required")
        return
    await _serve_socket(websocket, user, session, redis)


@router.websocket("/ws/rider")
async def rider_websocket(
    websocket: WebSocket,
    token: str | None = Query(default=None),
    session: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> None:
    user = await _authenticate_socket(websocket, token, UserRole.RIDER, session)
    if user is None:
        return
    await _serve_socket(websocket, user, session, redis)
