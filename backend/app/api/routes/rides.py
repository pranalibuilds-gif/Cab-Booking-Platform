import uuid

from fastapi import APIRouter, Depends, Query, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user, get_redis, require_role
from app.core.database import get_db
from app.models.ride import Ride
from app.models.user import User, UserRole
from app.repositories.geo_repo import GeoRepository
from app.schemas.ride import (
    RideCancelRequest,
    RideBookingResponse,
    RideCreateRequest,
    RideEstimateRequest,
    RideEstimateResponse,
    PaymentSummaryResponse,
    RideResponse,
)
from app.services.fare_service import create_estimate
from app.services.ride_service import RideService
from app.services.stripe_gateway import StripeGateway, get_stripe_gateway

router = APIRouter(prefix="/api/rides", tags=["rides"])
current_rider = require_role(UserRole.RIDER)
current_driver = require_role(UserRole.DRIVER)


def ride_service(
    session: AsyncSession,
    redis: Redis,
    gateway: StripeGateway | None = None,
) -> RideService:
    return RideService(session, GeoRepository(redis), gateway)


@router.post("/estimate", response_model=RideEstimateResponse)
async def estimate_ride(
    request: RideEstimateRequest,
    _user: User = Depends(get_current_active_user),
) -> RideEstimateResponse:
    return await create_estimate(request)


@router.post("", response_model=RideBookingResponse, status_code=status.HTTP_201_CREATED)
async def request_ride(
    request: RideCreateRequest,
    rider: User = Depends(current_rider),
    session: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
    gateway: StripeGateway = Depends(get_stripe_gateway),
) -> dict[str, object]:
    response, _candidate_ids = await ride_service(session, redis, gateway).request_ride(rider, request)
    return response


@router.get("/active", response_model=RideResponse)
async def get_active_ride(
    user: User = Depends(get_current_active_user),
    session: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> dict[str, object]:
    return await ride_service(session, redis).get_active(user)


@router.get("/history", response_model=list[RideResponse])
async def get_ride_history(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_active_user),
    session: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> list[dict[str, object]]:
    return await ride_service(session, redis).get_history(user, limit, offset)


@router.get("/{ride_id}", response_model=RideResponse)
async def get_ride(
    ride_id: uuid.UUID,
    user: User = Depends(get_current_active_user),
    session: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> dict[str, object]:
    return await ride_service(session, redis).get_ride(user, ride_id)


@router.post("/{ride_id}/accept", response_model=RideResponse)
async def accept_ride(
    ride_id: uuid.UUID,
    driver: User = Depends(current_driver),
    session: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> dict[str, object]:
    return await ride_service(session, redis).accept_ride(driver, ride_id)


@router.post("/{ride_id}/arrive", response_model=RideResponse)
async def mark_arrived(
    ride_id: uuid.UUID,
    driver: User = Depends(current_driver),
    session: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> dict[str, object]:
    return await ride_service(session, redis).mark_arrived(driver, ride_id)


@router.post("/{ride_id}/start", response_model=RideResponse)
async def start_ride(
    ride_id: uuid.UUID,
    driver: User = Depends(current_driver),
    session: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> dict[str, object]:
    return await ride_service(session, redis).start_ride(driver, ride_id)


@router.post("/{ride_id}/complete", response_model=RideResponse)
async def complete_ride(
    ride_id: uuid.UUID,
    driver: User = Depends(current_driver),
    session: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
    gateway: StripeGateway = Depends(get_stripe_gateway),
) -> dict[str, object]:
    return await ride_service(session, redis, gateway).complete_ride(driver, ride_id)


@router.post("/{ride_id}/cancel", response_model=RideResponse)
async def cancel_ride(
    ride_id: uuid.UUID,
    request: RideCancelRequest,
    user: User = Depends(get_current_active_user),
    session: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
    gateway: StripeGateway = Depends(get_stripe_gateway),
) -> dict[str, object]:
    return await ride_service(session, redis, gateway).cancel_ride(user, ride_id, request)


@router.get("/{ride_id}/payment", response_model=PaymentSummaryResponse)
async def get_ride_payment(
    ride_id: uuid.UUID,
    user: User = Depends(get_current_active_user),
    session: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
    gateway: StripeGateway = Depends(get_stripe_gateway),
) -> dict[str, object]:
    return await ride_service(session, redis, gateway).get_payment_summary(user, ride_id)
