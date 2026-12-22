import logging
import math
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Protocol

import httpx

from app.core.config import Settings, get_settings
from app.utils.geo import TripEstimate, estimate_trip

CENT = Decimal("0.01")
logger = logging.getLogger(__name__)


def straight_line_route_geometry(
    pickup_lat: float,
    pickup_lng: float,
    dropoff_lat: float,
    dropoff_lng: float,
) -> dict[str, object]:
    return {
        "type": "LineString",
        "coordinates": [[pickup_lng, pickup_lat], [dropoff_lng, dropoff_lat]],
    }


@dataclass(frozen=True)
class RoutedTrip:
    estimate: TripEstimate
    route_geometry: dict[str, object]


class RoutingService(Protocol):
    async def estimate_route(
        self,
        pickup_lat: float,
        pickup_lng: float,
        dropoff_lat: float,
        dropoff_lng: float,
    ) -> RoutedTrip: ...


class OSRMRoutingService:
    def __init__(
        self,
        settings: Settings | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.client = client

    async def estimate_route(
        self,
        pickup_lat: float,
        pickup_lng: float,
        dropoff_lat: float,
        dropoff_lng: float,
    ) -> RoutedTrip:
        if self.settings.osrm_url:
            try:
                return await self._estimate_osrm(
                    pickup_lat,
                    pickup_lng,
                    dropoff_lat,
                    dropoff_lng,
                )
            except (httpx.HTTPError, httpx.InvalidURL, IndexError, KeyError, TypeError, ValueError):
                logger.warning("OSRM route lookup failed; using Haversine estimate", exc_info=True)
        estimate = estimate_trip(
            pickup_lat,
            pickup_lng,
            dropoff_lat,
            dropoff_lng,
            self.settings,
        )
        return RoutedTrip(
            estimate=estimate,
            route_geometry=straight_line_route_geometry(
                pickup_lat,
                pickup_lng,
                dropoff_lat,
                dropoff_lng,
            ),
        )

    async def _estimate_osrm(
        self,
        pickup_lat: float,
        pickup_lng: float,
        dropoff_lat: float,
        dropoff_lng: float,
    ) -> RoutedTrip:
        url = (
            f"{self.settings.osrm_url.rstrip('/')}/route/v1/driving/"
            f"{pickup_lng},{pickup_lat};{dropoff_lng},{dropoff_lat}"
        )
        params = {"overview": "full", "geometries": "geojson", "steps": "false"}
        if self.client is None:
            async with httpx.AsyncClient(timeout=3.0) as client:
                response = await client.get(url, params=params)
        else:
            response = await self.client.get(url, params=params)
        response.raise_for_status()
        route = response.json()["routes"][0]
        distance_km = round(float(route["distance"]) / 1000, 2)
        duration_mins = round(float(route["duration"]) / 60, 1)
        if (
            not math.isfinite(distance_km)
            or not math.isfinite(duration_mins)
            or distance_km <= 0
            or duration_mins < 0
        ):
            raise ValueError("OSRM returned an invalid route measurement")
        fare = (
            self.settings.base_fare
            + Decimal(str(distance_km)) * self.settings.per_km_rate
            + Decimal(str(duration_mins)) * self.settings.per_minute_rate
        ).quantize(CENT, rounding=ROUND_HALF_UP)
        estimate = TripEstimate(
            estimated_distance_km=distance_km,
            estimated_duration_mins=duration_mins,
            estimated_fare=max(self.settings.minimum_fare, fare),
            currency=self.settings.fare_currency.lower(),
        )
        geometry = route["geometry"]
        coordinates = geometry["coordinates"]
        if geometry["type"] != "LineString" or not isinstance(coordinates, list) or not coordinates:
            raise ValueError("OSRM returned invalid route geometry")
        for coordinate in coordinates:
            if (
                not isinstance(coordinate, (list, tuple))
                or len(coordinate) != 2
                or not math.isfinite(float(coordinate[0]))
                or not math.isfinite(float(coordinate[1]))
            ):
                raise ValueError("OSRM returned invalid route coordinates")
        return RoutedTrip(estimate=estimate, route_geometry=geometry)
