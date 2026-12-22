from fastapi import HTTPException, status

from app.schemas.ride import RideEstimateRequest, RideEstimateResponse
from app.utils.geo import haversine_km
from app.services.routing_service import OSRMRoutingService, RoutingService


async def create_estimate(
    request: RideEstimateRequest,
    routing: RoutingService | None = None,
) -> RideEstimateResponse:
    raw_distance = haversine_km(
        request.pickup.lat,
        request.pickup.lng,
        request.dropoff.lat,
        request.dropoff.lng,
    )
    if raw_distance <= 1e-9:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Pickup and dropoff must be different locations",
        )

    route = await (routing or OSRMRoutingService()).estimate_route(
        request.pickup.lat,
        request.pickup.lng,
        request.dropoff.lat,
        request.dropoff.lng,
    )
    estimate = route.estimate
    return RideEstimateResponse(
        estimated_distance_km=estimate.estimated_distance_km,
        estimated_duration_mins=estimate.estimated_duration_mins,
        estimated_fare=estimate.estimated_fare,
        currency=estimate.currency,
        route_geometry=route.route_geometry,
    )
