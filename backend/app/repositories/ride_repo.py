import uuid
from datetime import datetime

from geoalchemy2 import WKTElement
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ride import Ride, RideStatus
from app.models.ride_location_snapshot import RideLocationSnapshot


ACTIVE_STATUSES = (
    RideStatus.PENDING_PAYMENT,
    RideStatus.REQUESTED,
    RideStatus.ACCEPTED,
    RideStatus.DRIVER_ARRIVED,
    RideStatus.IN_PROGRESS,
)


class RideRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def point(lat: float, lng: float) -> WKTElement:
        return WKTElement(f"POINT({lng} {lat})", srid=4326)

    async def create_ride(
        self,
        *,
        rider_id: uuid.UUID,
        payload,
        estimated_distance_km: float,
        estimated_duration_mins: float,
        estimated_fare,
        route_geometry: dict | None = None,
        status: RideStatus = RideStatus.REQUESTED,
    ) -> Ride:
        ride = Ride(
            rider_id=rider_id,
            pickup_location=self.point(payload.pickup.lat, payload.pickup.lng),
            pickup_address=payload.pickup_address,
            dropoff_location=self.point(payload.dropoff.lat, payload.dropoff.lng),
            dropoff_address=payload.dropoff_address,
            status=status,
            estimated_distance_km=estimated_distance_km,
            estimated_duration_mins=estimated_duration_mins,
            estimated_fare=estimated_fare,
            route_geometry=route_geometry,
        )
        self.session.add(ride)
        await self.session.flush()
        return ride

    async def get_by_id(self, ride_id: uuid.UUID, *, for_update: bool = False) -> Ride | None:
        if not for_update:
            return await self.session.get(Ride, ride_id)
        statement = (
            select(Ride)
            .where(Ride.id == ride_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return await self.session.scalar(statement)

    async def get_active_ride_for_user(
        self,
        user_id: uuid.UUID,
        role,
    ) -> Ride | None:
        if getattr(role, "value", role) == "DRIVER":
            statement = select(Ride).where(
                Ride.driver_id == user_id,
                Ride.status.in_(ACTIVE_STATUSES),
            )
        else:
            statement = select(Ride).where(
                Ride.rider_id == user_id,
                Ride.status.in_(ACTIVE_STATUSES),
            )
        statement = statement.order_by(Ride.requested_at.desc()).limit(1)
        return await self.session.scalar(statement)

    async def _driver_has_active_ride(self, driver_id: uuid.UUID) -> bool:
        statement = select(Ride.id).where(
            Ride.driver_id == driver_id,
            Ride.status.in_(
                (RideStatus.ACCEPTED, RideStatus.DRIVER_ARRIVED, RideStatus.IN_PROGRESS)
            ),
        ).limit(1)
        return await self.session.scalar(statement) is not None

    async def atomic_accept_ride(
        self,
        ride_id: uuid.UUID,
        driver_id: uuid.UUID,
    ) -> Ride | None:
        if await self._driver_has_active_ride(driver_id):
            return None
        statement = (
            update(Ride)
            .where(Ride.id == ride_id, Ride.status == RideStatus.REQUESTED)
            .values(
                driver_id=driver_id,
                status=RideStatus.ACCEPTED,
                accepted_at=func.now(),
            )
            .returning(Ride)
            .execution_options(synchronize_session=False)
        )
        result = await self.session.execute(statement)
        ride = result.scalar_one_or_none()
        if ride is not None:
            await self.session.refresh(ride)
        return ride

    async def transition_status(
        self,
        ride_id: uuid.UUID,
        expected_status: RideStatus,
        new_status: RideStatus,
        **timestamp_fields,
    ) -> Ride | None:
        values = dict(timestamp_fields)
        values["status"] = new_status
        statement = (
            update(Ride)
            .where(Ride.id == ride_id, Ride.status == expected_status)
            .values(**values)
            .returning(Ride)
            .execution_options(synchronize_session=False)
        )
        result = await self.session.execute(statement)
        ride = result.scalar_one_or_none()
        if ride is not None:
            await self.session.refresh(ride)
        return ride

    async def add_location_snapshot(
        self,
        ride_id: uuid.UUID,
        lat: float,
        lng: float,
        event_type: str,
    ) -> RideLocationSnapshot:
        snapshot = RideLocationSnapshot(
            ride_id=ride_id,
            location=self.point(lat, lng),
            event_type=event_type,
        )
        self.session.add(snapshot)
        await self.session.flush()
        return snapshot

    async def list_user_rides(
        self,
        user_id: uuid.UUID,
        role,
        limit: int = 20,
        offset: int = 0,
    ) -> list[Ride]:
        if getattr(role, "value", role) == "DRIVER":
            statement = select(Ride).where(Ride.driver_id == user_id)
        else:
            statement = select(Ride).where(Ride.rider_id == user_id)
        statement = (
            statement.where(Ride.status.in_((RideStatus.COMPLETED, RideStatus.CANCELLED)))
            .order_by(Ride.requested_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list((await self.session.execute(statement)).scalars().all())

    async def get_point_coordinates(self, ride: Ride, pickup: bool = True) -> tuple[float, float]:
        column = Ride.pickup_location if pickup else Ride.dropoff_location
        row = await self.session.execute(
            select(
                func.ST_Y(column),
                func.ST_X(column),
            ).where(Ride.id == ride.id)
        )
        lat, lng = row.one()
        return float(lat), float(lng)
