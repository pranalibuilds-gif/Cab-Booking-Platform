import logging
import uuid

from fastapi import HTTPException, status
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func

from app.models.driver import DriverProfile
from app.models.ride import CancellationActor, Ride, RideStatus
from app.models.user import User, UserRole
from app.repositories.driver_repo import DriverRepository
from app.repositories.geo_repo import GeoRepository
from app.repositories.ride_repo import RideRepository
from app.schemas.ride import RideCreateRequest, RideCancelRequest
from app.services.payment_service import PaymentService
from app.services.realtime_service import RealtimePublisher
from app.services.routing_service import (
    OSRMRoutingService,
    RoutingService,
    straight_line_route_geometry,
)
from app.services.ride_dispatch_service import RideOfferDispatcher
from app.services.stripe_gateway import StripeGateway

logger = logging.getLogger(__name__)


class RideService:
    ALLOWED_TRANSITIONS = {
        RideStatus.REQUESTED: {RideStatus.ACCEPTED, RideStatus.CANCELLED},
        RideStatus.ACCEPTED: {RideStatus.DRIVER_ARRIVED, RideStatus.CANCELLED},
        RideStatus.DRIVER_ARRIVED: {RideStatus.IN_PROGRESS, RideStatus.CANCELLED},
        RideStatus.IN_PROGRESS: {RideStatus.COMPLETED},
        RideStatus.COMPLETED: set(),
        RideStatus.CANCELLED: set(),
        RideStatus.PENDING_PAYMENT: {RideStatus.REQUESTED, RideStatus.CANCELLED},
    }

    def __init__(
        self,
        session: AsyncSession,
        geo: GeoRepository | None = None,
        gateway: StripeGateway | None = None,
        routing: RoutingService | None = None,
    ) -> None:
        self.session = session
        self.rides = RideRepository(session)
        self.drivers = DriverRepository(session)
        self.geo = geo
        self.payments = PaymentService(session, gateway or StripeGateway(), geo)
        self.realtime = RealtimePublisher(geo.redis) if geo is not None else None
        self.routing = routing or OSRMRoutingService()
        self.dispatcher = RideOfferDispatcher(geo, self.realtime) if geo is not None else None

    @staticmethod
    def _require_role(user: User, role: UserRole) -> None:
        if user.role != role:
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"{role.value} role required")

    def _geo(self) -> GeoRepository:
        if self.geo is None:
            raise RuntimeError("GeoRepository is required for ride matching")
        return self.geo

    @staticmethod
    def ride_response(ride: Ride) -> dict[str, object]:
        return {
            "id": ride.id,
            "rider_id": ride.rider_id,
            "driver_id": ride.driver_id,
            "pickup_lat": getattr(ride, "_response_pickup_lat", 0.0),
            "pickup_lng": getattr(ride, "_response_pickup_lng", 0.0),
            "pickup_address": ride.pickup_address,
            "dropoff_lat": getattr(ride, "_response_dropoff_lat", 0.0),
            "dropoff_lng": getattr(ride, "_response_dropoff_lng", 0.0),
            "dropoff_address": ride.dropoff_address,
            "status": ride.status.value,
            "estimated_distance_km": ride.estimated_distance_km,
            "estimated_duration_mins": ride.estimated_duration_mins,
            "estimated_fare": ride.estimated_fare,
            "final_fare": ride.final_fare,
            "route_geometry": ride.route_geometry,
            "cancelled_by": ride.cancelled_by.value if ride.cancelled_by else None,
            "cancellation_reason": ride.cancellation_reason,
            "requested_at": ride.requested_at,
            "accepted_at": ride.accepted_at,
            "arrived_at": ride.arrived_at,
            "started_at": ride.started_at,
            "completed_at": ride.completed_at,
            "cancelled_at": ride.cancelled_at,
        }

    async def hydrate_response(self, ride: Ride) -> dict[str, object]:
        pickup_lat, pickup_lng = await self.rides.get_point_coordinates(ride, pickup=True)
        dropoff_lat, dropoff_lng = await self.rides.get_point_coordinates(ride, pickup=False)
        route_geometry = ride.route_geometry
        if route_geometry is None:
            route_geometry = straight_line_route_geometry(
                pickup_lat,
                pickup_lng,
                dropoff_lat,
                dropoff_lng,
            )
        ride._response_pickup_lat = pickup_lat
        ride._response_pickup_lng = pickup_lng
        ride._response_dropoff_lat = dropoff_lat
        ride._response_dropoff_lng = dropoff_lng
        response = self.ride_response(ride)
        response["route_geometry"] = route_geometry
        return response

    async def request_ride(
        self,
        rider: User,
        payload: RideCreateRequest,
    ) -> tuple[dict[str, object], list[uuid.UUID]]:
        self._require_role(rider, UserRole.RIDER)
        active = await self.rides.get_active_ride_for_user(rider.id, UserRole.RIDER)
        if active is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Rider already has an active ride")

        route = await self.routing.estimate_route(
            payload.pickup.lat,
            payload.pickup.lng,
            payload.dropoff.lat,
            payload.dropoff.lng,
        )
        estimate = route.estimate
        ride = await self.rides.create_ride(
            rider_id=rider.id,
            payload=payload,
            estimated_distance_km=estimate.estimated_distance_km,
            estimated_duration_mins=estimate.estimated_duration_mins,
            estimated_fare=estimate.estimated_fare,
            route_geometry=route.route_geometry,
            status=RideStatus.PENDING_PAYMENT,
        )
        await self.rides.add_location_snapshot(
            ride.id,
            payload.pickup.lat,
            payload.pickup.lng,
            "PENDING_PAYMENT",
        )
        payment, client_secret = await self.payments.initialize_ride_payment(ride)
        await self.session.commit()
        await self.session.refresh(ride)
        response = await self.hydrate_response(ride)
        response.update(
            {
                "payment_intent_id": payment.stripe_payment_intent_id,
                "client_secret": client_secret,
                "payment_status": payment.status.value,
            }
        )
        return response, []

    async def get_active(self, user: User) -> dict[str, object]:
        ride = await self.rides.get_active_ride_for_user(user.id, user.role)
        if ride is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No active ride")
        if ride.status == RideStatus.REQUESTED:
            await self._redispatch_if_offer_timed_out(ride)
        return await self.hydrate_response(ride)

    async def _redispatch_if_offer_timed_out(self, ride: Ride) -> None:
        if self.geo is None or self.realtime is None or self.dispatcher is None:
            return
        try:
            if not await self.realtime.claim_ride_redispatch(ride.id):
                return
            await self.realtime.close_ride_offers(ride.id, None)
            pickup = await self.rides.get_point_coordinates(ride, pickup=True)
            dropoff = await self.rides.get_point_coordinates(ride, pickup=False)
            await self.dispatcher.dispatch(ride, pickup, dropoff)
        except RedisError as exc:
            logger.exception("Could not redispatch timed-out ride offers")
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "Ride offer dispatch is unavailable",
            ) from exc

    async def get_history(
        self,
        user: User,
        limit: int,
        offset: int,
    ) -> list[dict[str, object]]:
        rides = await self.rides.list_user_rides(user.id, user.role, limit, offset)
        return [await self.hydrate_response(ride) for ride in rides]

    async def get_ride(self, user: User, ride_id: uuid.UUID) -> dict[str, object]:
        ride = await self.rides.get_by_id(ride_id)
        if ride is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Ride not found")
        if user.id not in (ride.rider_id, ride.driver_id):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Ride participant access required")
        return await self.hydrate_response(ride)

    async def _get_driver_profile(self, driver: User) -> DriverProfile:
        self._require_role(driver, UserRole.DRIVER)
        profile = await self.drivers.get_by_user_id(driver.id)
        if profile is None or not profile.is_verified:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Verified driver profile required")
        if not profile.is_online:
            raise HTTPException(status.HTTP_409_CONFLICT, "Driver must be online")
        return profile

    async def accept_ride(self, driver: User, ride_id: uuid.UUID) -> dict[str, object]:
        await self._get_driver_profile(driver)
        geo = self._geo()
        try:
            if not await geo.is_driver_available(driver.id):
                raise HTTPException(status.HTTP_409_CONFLICT, "Driver is not available")
            ride = await self.rides.atomic_accept_ride(ride_id, driver.id)
        except RedisError as exc:
            logger.exception("Redis failed while accepting ride")
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Ride availability is unavailable") from exc
        if ride is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Ride is no longer available")
        try:
            await geo.set_driver_busy(driver.id)
        except RedisError as exc:
            await self.session.rollback()
            logger.exception("Redis failed after ride acceptance")
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Ride availability is unavailable") from exc

        profile = await self.drivers.get_by_user_id(driver.id)
        redis_location = await geo.get_driver_location(driver.id)
        lat, lng = redis_location or await self._profile_coordinates(profile)
        await self.rides.add_location_snapshot(ride.id, lat, lng, "ACCEPTED")
        await self.session.commit()
        await self.session.refresh(ride)
        response = await self.hydrate_response(ride)
        profile = await self.drivers.get_by_user_id(driver.id)
        driver_location = await geo.get_driver_location(driver.id)
        if driver_location is None:
            driver_location = (lat, lng)
        accepted_payload = {
            **response,
            "ride_id": str(ride.id),
            "driver": {
                "id": str(driver.id),
                "full_name": driver.full_name,
                "rating_avg": driver.rating_avg,
                "vehicle_make": profile.vehicle_make if profile else None,
                "vehicle_model": profile.vehicle_model if profile else None,
                "vehicle_color": profile.vehicle_color if profile else None,
                "license_plate": profile.license_plate if profile else None,
            },
            "driver_location": {"lat": driver_location[0], "lng": driver_location[1]},
        }
        await self._publish_ride_event(
            ride_id=ride.id,
            rider_id=ride.rider_id,
            driver_id=driver.id,
            event_type="ride.accepted",
            payload=accepted_payload,
        )
        if self.realtime is not None:
            try:
                await self.realtime.close_ride_offers(ride.id, driver.id)
            except RedisError as exc:
                logger.exception("Could not close outstanding ride offers")
                raise HTTPException(
                    status.HTTP_503_SERVICE_UNAVAILABLE,
                    "Ride offer dispatch is unavailable",
                ) from exc
        return response

    async def _profile_coordinates(self, profile: DriverProfile | None) -> tuple[float, float]:
        if profile is not None and profile.last_known_location is not None:
            row = await self.session.execute(
                select(
                    func.ST_Y(DriverProfile.last_known_location),
                    func.ST_X(DriverProfile.last_known_location),
                ).where(DriverProfile.id == profile.id)
            )
            lat, lng = row.one()
            return float(lat), float(lng)
        return 0.0, 0.0

    def _check_transition(
        self,
        ride: Ride,
        driver: User,
        new_status: RideStatus,
    ) -> None:
        self._require_role(driver, UserRole.DRIVER)
        if ride.driver_id != driver.id:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Assigned driver required")
        if new_status not in self.ALLOWED_TRANSITIONS.get(ride.status, set()):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"Invalid ride transition: {ride.status.value} -> {new_status.value}",
            )

    async def mark_arrived(self, driver: User, ride_id: uuid.UUID) -> dict[str, object]:
        ride = await self.rides.get_by_id(ride_id)
        if ride is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Ride not found")
        self._check_transition(ride, driver, RideStatus.DRIVER_ARRIVED)
        updated = await self.rides.transition_status(
            ride_id,
            RideStatus.ACCEPTED,
            RideStatus.DRIVER_ARRIVED,
            arrived_at=func_now(),
        )
        if updated is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Ride transition conflict")
        await self._add_driver_snapshot(updated, driver, "DRIVER_ARRIVED")
        await self.session.commit()
        await self.session.refresh(updated)
        response = await self.hydrate_response(updated)
        await self._publish_status(updated, response)
        return response

    async def start_ride(self, driver: User, ride_id: uuid.UUID) -> dict[str, object]:
        ride = await self.rides.get_by_id(ride_id)
        if ride is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Ride not found")
        self._check_transition(ride, driver, RideStatus.IN_PROGRESS)
        updated = await self.rides.transition_status(
            ride_id,
            RideStatus.DRIVER_ARRIVED,
            RideStatus.IN_PROGRESS,
            started_at=func_now(),
        )
        if updated is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Ride transition conflict")
        await self._add_driver_snapshot(updated, driver, "IN_PROGRESS")
        await self.session.commit()
        await self.session.refresh(updated)
        response = await self.hydrate_response(updated)
        await self._publish_status(updated, response)
        return response

    async def complete_ride(self, driver: User, ride_id: uuid.UUID) -> dict[str, object]:
        ride = await self.rides.get_by_id(ride_id, for_update=True)
        if ride is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Ride not found")
        self._check_transition(ride, driver, RideStatus.COMPLETED)
        payment = await self.payments.capture_for_completed_ride(ride)
        updated = await self.rides.transition_status(
            ride_id,
            RideStatus.IN_PROGRESS,
            RideStatus.COMPLETED,
            completed_at=func_now(),
            final_fare=ride.estimated_fare,
        )
        if updated is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Ride transition conflict")
        await self._add_driver_snapshot(updated, driver, "COMPLETED")
        await self._restore_driver(driver)
        await self.session.commit()
        await self.session.refresh(updated)
        response = await self.hydrate_response(updated)
        response["payment_status"] = payment.status.value
        await self._publish_status(updated, response)
        return response

    async def cancel_ride(
        self,
        user: User,
        ride_id: uuid.UUID,
        payload: RideCancelRequest,
    ) -> dict[str, object]:
        ride = await self.rides.get_by_id(ride_id, for_update=True)
        if ride is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Ride not found")
        if user.id not in (ride.rider_id, ride.driver_id):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Ride participant required")
        if ride.status in (RideStatus.IN_PROGRESS, RideStatus.COMPLETED, RideStatus.CANCELLED):
            raise HTTPException(status.HTTP_409_CONFLICT, "Ride cannot be cancelled in its current state")
        actor = CancellationActor.RIDER if user.id == ride.rider_id else CancellationActor.DRIVER
        if ride.status not in (
            RideStatus.PENDING_PAYMENT,
            RideStatus.REQUESTED,
            RideStatus.ACCEPTED,
            RideStatus.DRIVER_ARRIVED,
        ):
            raise HTTPException(status.HTTP_409_CONFLICT, "Ride cannot be cancelled in its current state")

        requeue = actor == CancellationActor.DRIVER and ride.status in (
            RideStatus.ACCEPTED,
            RideStatus.DRIVER_ARRIVED,
        )
        if not requeue:
            await self.payments.release_for_cancelled_ride(ride)
        if requeue:
            previous_driver_id = ride.driver_id
            updated = await self.rides.transition_status(
                ride_id,
                ride.status,
                RideStatus.REQUESTED,
                driver_id=None,
                accepted_at=None,
                arrived_at=None,
            )
            if updated is None:
                raise HTTPException(status.HTTP_409_CONFLICT, "Ride transition conflict")
            lat, lng = await self._ride_pickup_coordinates(updated)
            await self.rides.add_location_snapshot(updated.id, lat, lng, "REQUESTED")
            driver = await self.session.get(User, previous_driver_id) if previous_driver_id else None
            if driver is not None:
                await self._restore_driver(driver)
            await self.session.commit()
            await self.session.refresh(updated)
            response = await self.hydrate_response(updated)
            await self._publish_status(updated, response)
            if self.realtime is not None:
                try:
                    await self.realtime.close_ride_offers(updated.id, None)
                    if self.dispatcher is not None:
                        dropoff = await self.rides.get_point_coordinates(updated, pickup=False)
                        await self.dispatcher.dispatch(updated, (lat, lng), dropoff)
                except RedisError as exc:
                    logger.exception("Could not dispatch requeued ride offers")
                    raise HTTPException(
                        status.HTTP_503_SERVICE_UNAVAILABLE,
                        "Ride offer dispatch is unavailable",
                    ) from exc
            return response

        updated = await self.rides.transition_status(
            ride_id,
            ride.status,
            RideStatus.CANCELLED,
            cancelled_by=actor,
            cancellation_reason=payload.reason,
            cancelled_at=func_now(),
        )
        if updated is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Ride transition conflict")

        lat, lng = await self._ride_pickup_coordinates(updated)
        await self.rides.add_location_snapshot(updated.id, lat, lng, "CANCELLED")
        if updated.driver_id is not None:
            driver = await self.session.get(User, updated.driver_id)
            if driver is not None:
                await self._restore_driver(driver)
        await self.session.commit()
        await self.session.refresh(updated)
        response = await self.hydrate_response(updated)
        await self._publish_status(updated, response)
        if self.realtime is not None:
            try:
                await self.realtime.close_ride_offers(updated.id, updated.driver_id)
            except RedisError as exc:
                logger.exception("Could not close outstanding ride offers after cancellation")
                raise HTTPException(
                    status.HTTP_503_SERVICE_UNAVAILABLE,
                    "Ride offer dispatch is unavailable",
                ) from exc
        return response

    async def _ride_pickup_coordinates(self, ride: Ride) -> tuple[float, float]:
        return await self.rides.get_point_coordinates(ride, pickup=True)

    async def _add_driver_snapshot(
        self,
        ride: Ride,
        driver: User,
        event_type: str,
    ) -> None:
        profile = await self.drivers.get_by_user_id(driver.id)
        lat, lng = await self._profile_coordinates(profile)
        if lat == 0.0 and lng == 0.0:
            lat, lng = await self._ride_pickup_coordinates(ride)
        await self.rides.add_location_snapshot(ride.id, lat, lng, event_type)

    async def _restore_driver(self, driver: User) -> None:
        if self.geo is None:
            return
        try:
            await self._geo().restore_driver_available_if_online(driver.id)
        except RedisError as exc:
            logger.exception("Redis failed while restoring driver availability")
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Ride availability is unavailable") from exc

    async def _publish_ride_event(
        self,
        *,
        ride_id: uuid.UUID,
        rider_id: uuid.UUID,
        driver_id: uuid.UUID | None,
        event_type: str,
        payload: dict[str, object],
    ) -> None:
        if self.realtime is None:
            return
        try:
            await self.realtime.publish_ride_event(
                ride_id=ride_id,
                rider_id=rider_id,
                driver_id=driver_id,
                event_type=event_type,
                payload=payload,
            )
        except RedisError as exc:
            logger.exception("Could not publish ride event %s", event_type)
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "Real-time ride updates are unavailable",
            ) from exc

    async def _publish_status(
        self,
        ride: Ride,
        ride_payload: dict[str, object],
    ) -> None:
        await self._publish_ride_event(
            ride_id=ride.id,
            rider_id=ride.rider_id,
            driver_id=ride.driver_id,
            event_type="ride.status_updated",
            payload={
                "ride_id": str(ride.id),
                "status": ride.status.value,
                "ride": ride_payload,
            },
        )

    async def get_payment_summary(self, user: User, ride_id: uuid.UUID) -> dict[str, object]:
        ride = await self.rides.get_by_id(ride_id)
        if ride is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Ride not found")
        if user.id not in (ride.rider_id, ride.driver_id):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Ride participant access required")
        payment = await self.payments.get_payment_summary(ride_id)
        if payment is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Payment not found")
        return {
            "ride_id": payment.ride_id,
            "amount": payment.amount,
            "currency": payment.currency,
            "status": payment.status.value,
            "created_at": payment.created_at,
            "updated_at": payment.updated_at,
        }


def func_now():
    return func.now()
