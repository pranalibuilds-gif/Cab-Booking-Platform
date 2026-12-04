import math
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

from app.core.config import Settings, get_settings

EARTH_RADIUS_KM = 6371.0
CENT = Decimal("0.01")


@dataclass(frozen=True)
class TripEstimate:
    estimated_distance_km: float
    estimated_duration_mins: float
    estimated_fare: Decimal
    currency: str


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    latitude1, latitude2 = math.radians(lat1), math.radians(lat2)
    delta_latitude = math.radians(lat2 - lat1)
    delta_longitude = math.radians(lon2 - lon1)
    haversine = (
        math.sin(delta_latitude / 2) ** 2
        + math.cos(latitude1) * math.cos(latitude2) * math.sin(delta_longitude / 2) ** 2
    )
    haversine = min(1.0, max(0.0, haversine))
    central_angle = 2 * math.atan2(math.sqrt(haversine), math.sqrt(1 - haversine))
    return EARTH_RADIUS_KM * central_angle


def estimate_trip(
    pickup_lat: float,
    pickup_lon: float,
    dropoff_lat: float,
    dropoff_lon: float,
    settings: Settings | None = None,
) -> TripEstimate:
    configured = settings or get_settings()
    distance_km = haversine_km(pickup_lat, pickup_lon, dropoff_lat, dropoff_lon)
    road_distance_km = round(distance_km * configured.road_factor, 2)
    duration_mins = round(road_distance_km / configured.avg_speed_kmh * 60, 1)
    fare = (
        configured.base_fare
        + Decimal(str(road_distance_km)) * configured.per_km_rate
        + Decimal(str(duration_mins)) * configured.per_minute_rate
    ).quantize(CENT, rounding=ROUND_HALF_UP)
    return TripEstimate(
        estimated_distance_km=road_distance_km,
        estimated_duration_mins=duration_mins,
        estimated_fare=max(configured.minimum_fare, fare),
        currency=configured.fare_currency.lower(),
    )
