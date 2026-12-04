import logging

from fastapi import HTTPException, status
from geoalchemy2 import WKTElement
from redis.exceptions import RedisError
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.driver import DriverProfile
from app.models.user import User, UserRole
from app.repositories.driver_repo import DriverRepository
from app.repositories.geo_repo import (
    GeoRepository,
)
from app.schemas.driver import DriverProfileCreate, DriverProfileUpdate
from app.schemas.ride import DriverAvailabilityRequest, DriverLocationUpdateRequest

logger = logging.getLogger(__name__)


class DriverService:
    def __init__(self, session: AsyncSession, geo: GeoRepository | None = None) -> None:
        self.session = session
        self.drivers = DriverRepository(session)
        self.geo = geo

    @staticmethod
    def _require_driver(user: User) -> None:
        if user.role != UserRole.DRIVER:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Driver role required")

    async def create_profile(self, user: User, request: DriverProfileCreate) -> DriverProfile:
        self._require_driver(user)
        if await self.drivers.get_by_user_id(user.id) is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Driver profile already exists")

        license_plate = request.license_plate.strip().upper()
        if await self.drivers.get_by_license_plate(license_plate) is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "License plate is already registered")

        profile = DriverProfile(
            user_id=user.id,
            vehicle_make=request.vehicle_make,
            vehicle_model=request.vehicle_model,
            vehicle_color=request.vehicle_color,
            license_plate=license_plate,
        )
        try:
            async with self.session.begin_nested():
                await self.drivers.add_profile(profile)
        except IntegrityError as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, "Driver profile or license plate already exists") from exc

        await self.session.commit()
        await self.session.refresh(profile)
        return profile

    async def get_my_profile(self, user: User) -> DriverProfile:
        self._require_driver(user)
        profile = await self.drivers.get_by_user_id(user.id)
        if profile is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Driver profile not found")
        return profile

    async def update_profile(self, user: User, request: DriverProfileUpdate) -> DriverProfile:
        profile = await self.get_my_profile(user)
        changes = request.model_dump(exclude_unset=True)
        if "license_plate" in changes:
            license_plate = changes["license_plate"].strip().upper()
            existing = await self.drivers.get_by_license_plate(license_plate)
            if existing is not None and existing.id != profile.id:
                raise HTTPException(status.HTTP_409_CONFLICT, "License plate is already registered")
            changes["license_plate"] = license_plate

        try:
            async with self.session.begin_nested():
                for field_name, value in changes.items():
                    setattr(profile, field_name, value)
                await self.session.flush()
        except IntegrityError as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, "License plate is already registered") from exc

        await self.session.commit()
        await self.session.refresh(profile)
        return profile

    def _geo(self) -> GeoRepository:
        if self.geo is None:
            raise RuntimeError("GeoRepository is required for driver location operations")
        return self.geo

    @staticmethod
    def _point(lat: float, lng: float) -> WKTElement:
        return WKTElement(f"POINT({lng} {lat})", srid=4326)

    async def set_availability(
        self,
        user: User,
        request: DriverAvailabilityRequest,
    ) -> DriverProfile:
        self._require_driver(user)
        profile = await self.drivers.get_by_user_id(user.id)
        if profile is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Create a driver profile before going online")
        if request.is_online and not profile.is_verified:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Verified driver profile required")

        old_online = profile.is_online
        previous_point = await self.session.execute(
            select(
                func.ST_Y(profile.last_known_location),
                func.ST_X(profile.last_known_location),
            )
        )
        previous_lat, previous_lng = previous_point.one()
        lat = request.lat if request.lat is not None else previous_lat
        lng = request.lng if request.lng is not None else previous_lng
        geo = self._geo()

        try:
            if request.is_online:
                await geo.set_driver_online(user.id, lat, lng)
            else:
                await geo.set_driver_offline(user.id)
        except RedisError as exc:
            await self.session.rollback()
            logger.exception("Could not update driver availability in Redis")
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Driver availability is unavailable") from exc

        profile.is_online = request.is_online
        if request.lat is not None and request.lng is not None:
            profile.last_known_location = self._point(request.lat, request.lng)
        try:
            await self.session.commit()
        except SQLAlchemyError:
            await self.session.rollback()
            try:
                if old_online:
                    await geo.set_driver_online(user.id, previous_lat, previous_lng)
                else:
                    await geo.set_driver_offline(user.id)
            except RedisError:
                logger.exception("Could not restore Redis availability after database failure")
            raise

        await self.session.refresh(profile)
        return profile

    async def update_location(
        self,
        user: User,
        request: DriverLocationUpdateRequest,
    ) -> bool:
        self._require_driver(user)
        profile = await self.drivers.get_by_user_id(user.id)
        if profile is None or not profile.is_online:
            raise HTTPException(status.HTTP_409_CONFLICT, "Driver must be online to update location")

        geo = self._geo()
        try:
            await geo.update_driver_location(user.id, request.lat, request.lng)
        except RedisError as exc:
            logger.exception("Could not update driver location in Redis")
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Driver location is unavailable") from exc
        except ValueError as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc

        try:
            should_sync = await geo.acquire_location_db_sync(user.id)
            if not should_sync:
                return False
            profile.last_known_location = self._point(request.lat, request.lng)
            await self.session.commit()
        except RedisError as exc:
            await self.session.rollback()
            logger.exception("Could not throttle driver location persistence")
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Driver location is unavailable") from exc
        except SQLAlchemyError:
            await self.session.rollback()
            try:
                await geo.release_location_db_sync(user.id)
            except RedisError:
                logger.exception("Could not release location persistence throttle after database failure")
            raise

        return True

    async def find_nearby(
        self,
        lat: float,
        lng: float,
        radius_km: float,
        limit: int,
    ) -> list[dict[str, object]]:
        try:
            candidates = await self._geo().find_nearby_available_drivers(lat, lng, radius_km, limit)
        except RedisError as exc:
            logger.exception("Could not search nearby available drivers")
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Nearby drivers are unavailable") from exc
        if not candidates:
            return []

        candidate_ids = [candidate.driver_id for candidate in candidates]
        rows = await self.session.execute(
            select(DriverProfile, User)
            .join(User, DriverProfile.user_id == User.id)
            .where(
                DriverProfile.user_id.in_(candidate_ids),
                DriverProfile.is_online.is_(True),
                DriverProfile.is_verified.is_(True),
                User.is_active.is_(True),
            )
        )
        profiles_by_id = {profile.user_id: (profile, user) for profile, user in rows.all()}
        results: list[dict[str, object]] = []
        for candidate in candidates:
            profile_and_user = profiles_by_id.get(candidate.driver_id)
            if profile_and_user is None:
                continue
            profile, user = profile_and_user
            results.append(
                {
                    "driver_id": str(user.id),
                    "distance_km": candidate.distance_km,
                    "lat": candidate.lat,
                    "lng": candidate.lng,
                    "vehicle_make": profile.vehicle_make,
                    "vehicle_model": profile.vehicle_model,
                    "vehicle_color": profile.vehicle_color,
                    "license_plate": profile.license_plate,
                    "rating_avg": user.rating_avg,
                }
            )
        return results
