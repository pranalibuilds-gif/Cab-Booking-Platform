import logging
import uuid
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from fastapi import HTTPException, status
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession
import stripe

from app.core.config import get_settings
from app.models.payment import Payment, PaymentStatus
from app.models.ride import Ride, RideStatus
from app.repositories.payment_repo import PaymentRepository
from app.repositories.ride_repo import RideRepository
from app.repositories.geo_repo import GeoRepository
from app.services.realtime_service import RealtimePublisher
from app.services.stripe_gateway import StripeGateway, StripeGatewayError

logger = logging.getLogger(__name__)

_RELEASEABLE_STATUSES = (PaymentStatus.REQUIRES_CONFIRMATION, PaymentStatus.AUTHORIZED)
_FINAL_STATUSES = (PaymentStatus.CAPTURED, PaymentStatus.CANCELLED, PaymentStatus.FAILED)


def amount_to_cents(amount: Decimal | str) -> int:
    decimal_amount = amount if isinstance(amount, Decimal) else Decimal(str(amount))
    return int((decimal_amount * 100).to_integral_value(rounding=ROUND_HALF_UP))


def _value(obj: Any, key: str) -> Any:
    if isinstance(obj, dict):
        return obj.get(key)
    if hasattr(obj, "get"):
        return obj.get(key)
    return getattr(obj, key, None)


class PaymentService:
    def __init__(
        self,
        session: AsyncSession,
        gateway: StripeGateway,
        geo: GeoRepository | None = None,
    ) -> None:
        self.session = session
        self.gateway = gateway
        self.geo = geo
        self.payments = PaymentRepository(session)
        self.rides = RideRepository(session)
        self.settings = get_settings()
        self.realtime = RealtimePublisher(geo.redis) if geo is not None else None

    async def initialize_ride_payment(self, ride: Ride) -> tuple[Payment, str]:
        cents = amount_to_cents(ride.estimated_fare)
        currency = self.settings.stripe_currency.lower()
        try:
            intent_id, client_secret, _stripe_status = await self.gateway.create_manual_payment_intent(
                amount_cents=cents,
                currency=currency,
                metadata={"ride_id": str(ride.id), "rider_id": str(ride.rider_id)},
                idempotency_key=f"ride-create-{ride.id}",
            )
        except StripeGatewayError as exc:
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY,
                "Could not initialize payment authorization",
            ) from exc
        payment = await self.payments.create(
            ride_id=ride.id,
            stripe_payment_intent_id=intent_id,
            amount=ride.estimated_fare,
            currency=currency,
            status=PaymentStatus.REQUIRES_CONFIRMATION,
        )
        return payment, client_secret

    async def capture_for_completed_ride(self, ride: Ride) -> Payment:
        payment = await self.payments.get_by_ride_id(ride.id, for_update=True)
        if payment is None or payment.status != PaymentStatus.AUTHORIZED:
            raise HTTPException(status.HTTP_409_CONFLICT, "Ride payment is not authorized")
        try:
            await self.gateway.capture_payment_intent(
                payment.stripe_payment_intent_id,
                amount_to_cents(ride.estimated_fare),
                f"ride-capture-{ride.id}",
            )
        except StripeGatewayError as exc:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Could not capture ride payment") from exc
        payment.status = PaymentStatus.CAPTURED
        await self.session.flush()
        return payment

    async def release_for_cancelled_ride(self, ride: Ride) -> Payment | None:
        payment = await self.payments.get_by_ride_id(ride.id, for_update=True)
        if payment is None or payment.status not in _RELEASEABLE_STATUSES:
            return payment
        try:
            await self.gateway.cancel_payment_intent(
                payment.stripe_payment_intent_id,
                f"ride-cancel-{ride.id}",
            )
        except StripeGatewayError as exc:
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY,
                "Could not release ride payment authorization",
            ) from exc
        payment.status = PaymentStatus.CANCELLED
        await self.session.flush()
        return payment

    async def get_payment_summary(self, ride_id: uuid.UUID) -> Payment | None:
        return await self.payments.get_by_ride_id(ride_id)

    async def handle_webhook(self, raw_body: bytes, sig_header: str) -> dict[str, object]:
        try:
            event = await self.gateway.construct_webhook_event(raw_body, sig_header)
        except StripeGatewayError as exc:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "Stripe webhook verification is not configured",
            ) from exc
        except (stripe.SignatureVerificationError, ValueError) as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid Stripe webhook signature or payload") from exc

        event_type = _value(event, "type")
        data = _value(event, "data")
        payment_intent = _value(data, "object")
        payment_intent_id = _value(payment_intent, "id")
        if not event_type or not payment_intent_id:
            return {"received": True}

        if event_type == "payment_intent.amount_capturable_updated":
            payment = await self.payments.get_by_payment_intent_id(payment_intent_id)
            if payment is None:
                return {"received": True}
            ride = await self.rides.get_by_id(payment.ride_id, for_update=True)
            payment = await self.payments.get_by_ride_id(payment.ride_id, for_update=True)
            if payment is None or payment.status in _FINAL_STATUSES:
                return {"received": True}
            if ride is None or ride.status == RideStatus.CANCELLED:
                payment.status = PaymentStatus.CANCELLED
                await self.session.flush()
                try:
                    await self.gateway.cancel_payment_intent(
                        payment.stripe_payment_intent_id,
                        f"ride-cancel-{payment.ride_id}",
                    )
                except StripeGatewayError:
                    logger.exception("Could not release authorization for cancelled ride")
                    raise HTTPException(
                        status.HTTP_502_BAD_GATEWAY,
                        "Could not release late ride authorization",
                    )
                await self.session.commit()
                return {"received": True}

            payment.status = PaymentStatus.AUTHORIZED
            ride_requested = False
            if ride.status == RideStatus.PENDING_PAYMENT:
                updated = await self.rides.transition_status(
                    ride.id,
                    RideStatus.PENDING_PAYMENT,
                    RideStatus.REQUESTED,
                )
                if updated is not None:
                    lat, lng = await self.rides.get_point_coordinates(updated, pickup=True)
                    await self.rides.add_location_snapshot(updated.id, lat, lng, "REQUESTED")
                    ride = updated
                    ride_requested = True

            candidate_driver_ids: list[uuid.UUID] = []
            if ride.status == RideStatus.REQUESTED and self.geo is not None:
                pickup_lat, pickup_lng = await self.rides.get_point_coordinates(ride, pickup=True)
                try:
                    candidates = await self.geo.find_nearby_available_drivers(pickup_lat, pickup_lng)
                except RedisError as exc:
                    await self.session.rollback()
                    raise HTTPException(
                        status.HTTP_503_SERVICE_UNAVAILABLE,
                        "Nearby drivers are unavailable",
                    ) from exc
                candidate_driver_ids = [candidate.driver_id for candidate in candidates]
                if candidate_driver_ids and self.realtime is not None:
                    dropoff_lat, dropoff_lng = await self.rides.get_point_coordinates(ride, pickup=False)
                    offer_payload = {
                        "ride_id": str(ride.id),
                        "pickup_lat": pickup_lat,
                        "pickup_lng": pickup_lng,
                        "pickup_address": ride.pickup_address,
                        "dropoff_lat": dropoff_lat,
                        "dropoff_lng": dropoff_lng,
                        "dropoff_address": ride.dropoff_address,
                        "estimated_fare": str(ride.estimated_fare),
                        "estimated_distance_km": ride.estimated_distance_km,
                        "estimated_duration_mins": ride.estimated_duration_mins,
                    }
                else:
                    offer_payload = None
            else:
                offer_payload = None
            await self.session.commit()
            if ride_requested and self.realtime is not None:
                try:
                    await self.realtime.publish_ride_event(
                        ride_id=ride.id,
                        rider_id=ride.rider_id,
                        driver_id=None,
                        event_type="ride.status_updated",
                        payload={
                            "ride_id": str(ride.id),
                            "status": RideStatus.REQUESTED.value,
                            "payment_status": PaymentStatus.AUTHORIZED.value,
                        },
                    )
                except RedisError as exc:
                    logger.exception("Could not publish ride authorization state")
                    raise HTTPException(
                        status.HTTP_503_SERVICE_UNAVAILABLE,
                        "Ride status updates are unavailable",
                    ) from exc
            if candidate_driver_ids and self.realtime is not None and offer_payload is not None:
                try:
                    await self.realtime.dispatch_ride_offers(
                        ride_id=ride.id,
                        candidate_driver_ids=candidate_driver_ids,
                        payload=offer_payload,
                    )
                except RedisError as exc:
                    logger.exception("Could not publish authorized ride offers")
                    raise HTTPException(
                        status.HTTP_503_SERVICE_UNAVAILABLE,
                        "Ride offer dispatch is unavailable",
                    ) from exc
        elif event_type == "payment_intent.payment_failed":
            payment = await self.payments.get_by_payment_intent_id(payment_intent_id, for_update=True)
            if payment is None or payment.status in _FINAL_STATUSES:
                return {"received": True}
            if payment.status in _RELEASEABLE_STATUSES:
                payment.status = PaymentStatus.FAILED
                await self.session.commit()
        elif event_type == "payment_intent.canceled":
            payment = await self.payments.get_by_payment_intent_id(payment_intent_id, for_update=True)
            if payment is None or payment.status in _FINAL_STATUSES:
                return {"received": True}
            if payment.status in _RELEASEABLE_STATUSES:
                payment.status = PaymentStatus.CANCELLED
                await self.session.commit()
        return {"received": True}
