import uuid

from app.models.ride import Ride
from app.repositories.geo_repo import GeoRepository
from app.services.realtime_service import RealtimePublisher


class RideOfferDispatcher:
    def __init__(
        self,
        geo: GeoRepository,
        realtime: RealtimePublisher | None,
    ) -> None:
        self.geo = geo
        self.realtime = realtime

    async def dispatch(
        self,
        ride: Ride,
        pickup: tuple[float, float],
        dropoff: tuple[float, float],
        *,
        excluded_driver_ids: set[uuid.UUID] | None = None,
    ) -> None:
        if self.realtime is None:
            return
        pickup_lat, pickup_lng = pickup
        dropoff_lat, dropoff_lng = dropoff
        already_offered = await self.realtime.get_ride_offered_driver_ids(ride.id)
        excluded = (excluded_driver_ids or set()) | already_offered
        candidates = await self.geo.find_nearby_available_drivers(
            pickup_lat,
            pickup_lng,
            excluded_driver_ids=excluded,
        )
        driver_ids = [
            candidate.driver_id
            for candidate in candidates
        ]
        await self.realtime.dispatch_ride_offers(
            ride_id=ride.id,
            candidate_driver_ids=driver_ids,
            payload={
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
            },
        )
