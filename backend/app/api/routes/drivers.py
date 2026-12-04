from fastapi import APIRouter, Depends, Query, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user, get_redis, require_role
from app.core.database import get_db
from app.models.driver import DriverProfile
from app.models.user import User, UserRole
from app.schemas.driver import DriverProfileCreate, DriverProfileResponse, DriverProfileUpdate
from app.schemas.ride import (
    DriverAvailabilityRequest,
    DriverLocationUpdateRequest,
    DriverLocationUpdateResponse,
    NearbyDriverResponse,
)
from app.repositories.geo_repo import GeoRepository
from app.services.driver_service import DriverService

router = APIRouter(prefix="/api/drivers", tags=["drivers"])
current_driver = require_role(UserRole.DRIVER)


def driver_service(session: AsyncSession, redis: Redis) -> DriverService:
    return DriverService(session, GeoRepository(redis))


@router.post(
    "/profile",
    response_model=DriverProfileResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_profile(
    request: DriverProfileCreate,
    driver: User = Depends(current_driver),
    session: AsyncSession = Depends(get_db),
) -> DriverProfile:
    return await DriverService(session).create_profile(driver, request)


@router.get("/profile/me", response_model=DriverProfileResponse)
async def get_my_profile(
    driver: User = Depends(current_driver),
    session: AsyncSession = Depends(get_db),
) -> DriverProfile:
    return await DriverService(session).get_my_profile(driver)


@router.patch("/profile/me", response_model=DriverProfileResponse)
async def update_my_profile(
    request: DriverProfileUpdate,
    driver: User = Depends(current_driver),
    session: AsyncSession = Depends(get_db),
) -> DriverProfile:
    return await DriverService(session).update_profile(driver, request)


@router.post("/availability", response_model=DriverProfileResponse)
async def set_availability(
    request: DriverAvailabilityRequest,
    driver: User = Depends(current_driver),
    session: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> DriverProfile:
    return await driver_service(session, redis).set_availability(driver, request)


@router.post("/location", response_model=DriverLocationUpdateResponse)
async def update_location(
    request: DriverLocationUpdateRequest,
    driver: User = Depends(current_driver),
    session: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> DriverLocationUpdateResponse:
    persisted = await driver_service(session, redis).update_location(driver, request)
    return DriverLocationUpdateResponse(status="updated", persisted_to_database=persisted)


@router.get("/nearby", response_model=list[NearbyDriverResponse])
async def find_nearby_drivers(
    lat: float = Query(ge=-90, le=90),
    lng: float = Query(ge=-180, le=180),
    radius_km: float = Query(default=5.0, gt=0, le=100),
    limit: int = Query(default=10, ge=1, le=100),
    _user: User = Depends(get_current_active_user),
    session: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
) -> list[dict[str, object]]:
    return await driver_service(session, redis).find_nearby(lat, lng, radius_km, limit)
