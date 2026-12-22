from decimal import Decimal
import uuid

import pytest
import httpx
from httpx import AsyncClient
from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models.driver import DriverProfile
from app.repositories.geo_repo import (
    DRIVER_LOCATIONS_KEY,
    DRIVERS_AVAILABLE_KEY,
    GeoRepository,
)
from app.utils.geo import estimate_trip, haversine_km
from app.services.routing_service import OSRMRoutingService


async def register_and_login(
    client: AsyncClient,
    *,
    email: str,
    phone: str,
    role: str = "DRIVER",
) -> tuple[dict, dict]:
    registered = await client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": "Secure-pass-123",
            "full_name": "Geo Test Driver",
            "phone": phone,
            "role": role,
        },
    )
    assert registered.status_code == 201, registered.text
    login = await client.post(
        "/api/auth/login",
        json={"email": email, "password": "Secure-pass-123"},
    )
    assert login.status_code == 200, login.text
    return registered.json(), login.json()


async def create_profile(client: AsyncClient, token: str, plate: str) -> None:
    response = await client.post(
        "/api/drivers/profile",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "vehicle_make": "Toyota",
            "vehicle_model": "Corolla",
            "vehicle_color": "Blue",
            "license_plate": plate,
        },
    )
    assert response.status_code == 201, response.text


def auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_haversine_and_estimate_use_configured_road_factor_and_minimum_fare():
    distance = haversine_km(40.7128, -74.0060, 40.7580, -73.9855)
    assert 5.0 < distance < 5.5

    short_trip = estimate_trip(40.7128, -74.0060, 40.7129, -74.0060)
    assert short_trip.estimated_distance_km > 0
    assert short_trip.estimated_fare == 5.0
    assert short_trip.currency == "usd"

    configured = Settings(
        road_factor=1.5,
        avg_speed_kmh=30,
        base_fare=Decimal("1.00"),
        per_km_rate=Decimal("2.00"),
        per_minute_rate=Decimal("0.10"),
        minimum_fare=Decimal("10.00"),
    )
    long_trip = estimate_trip(0, 0, 0, 1, settings=configured)
    assert long_trip.estimated_distance_km == 166.79
    assert long_trip.estimated_duration_mins == 333.6
    assert long_trip.estimated_fare == Decimal("367.94")


async def test_osrm_routing_and_haversine_fallback():
    settings = Settings(osrm_url="https://routing.test")

    async def route_response(request: httpx.Request) -> httpx.Response:
        assert "/route/v1/driving/-74.006,40.7128;-73.9855,40.758" in str(request.url)
        return httpx.Response(
            200,
            json={
                "routes": [{
                    "distance": 10000,
                    "duration": 600,
                    "geometry": {
                        "type": "LineString",
                        "coordinates": [[-74.006, 40.7128], [-73.9855, 40.758]],
                    },
                }],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(route_response)) as client:
        routed = await OSRMRoutingService(settings, client).estimate_route(
            40.7128, -74.006, 40.758, -73.9855
        )
    assert routed.estimate.estimated_distance_km == 10
    assert routed.estimate.estimated_duration_mins == 10
    assert routed.route_geometry["type"] == "LineString"

    async def unavailable(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    async with httpx.AsyncClient(transport=httpx.MockTransport(unavailable)) as client:
        fallback = await OSRMRoutingService(settings, client).estimate_route(
            40.7128, -74.006, 40.758, -73.9855
        )
    assert fallback.estimate.estimated_distance_km == estimate_trip(
        40.7128, -74.006, 40.758, -73.9855, settings
    ).estimated_distance_km
    assert fallback.route_geometry["coordinates"] == [
        [-74.006, 40.7128],
        [-73.9855, 40.758],
    ]


async def test_estimate_endpoint_requires_auth_and_rejects_zero_distance(client: AsyncClient):
    estimate_request = {
        "pickup": {"lat": 40.7128, "lng": -74.0060},
        "dropoff": {"lat": 40.7580, "lng": -73.9855},
    }
    unauthorized = await client.post("/api/rides/estimate", json=estimate_request)
    _user, tokens = await register_and_login(
        client,
        email="rider-geo@example.com",
        phone="+15552000001",
        role="RIDER",
    )
    headers = auth_header(tokens["access_token"])
    estimate = await client.post("/api/rides/estimate", json=estimate_request, headers=headers)
    same_point = await client.post(
        "/api/rides/estimate",
        headers=headers,
        json={
            "pickup": {"lat": 40.7128, "lng": -74.0060},
            "dropoff": {"lat": 40.7128, "lng": -74.0060},
        },
    )

    assert unauthorized.status_code == 401
    assert estimate.status_code == 200
    assert 5.0 < estimate.json()["estimated_distance_km"] < 7.2
    assert Decimal(estimate.json()["estimated_fare"]) >= Decimal("5.00")
    assert estimate.json()["currency"] == "usd"
    assert estimate.json()["route_geometry"]["type"] == "LineString"
    assert same_point.status_code == 422


async def test_online_drivers_appear_in_proximity_order_and_offline_removal_is_immediate(
    client: AsyncClient,
    redis_client: Redis,
):
    first_user, first_tokens = await register_and_login(
        client, email="near-one@example.com", phone="+15552000002"
    )
    second_user, second_tokens = await register_and_login(
        client, email="near-two@example.com", phone="+15552000003"
    )
    await create_profile(client, first_tokens["access_token"], "GEO-100")
    await create_profile(client, second_tokens["access_token"], "GEO-101")
    first_headers = auth_header(first_tokens["access_token"])
    second_headers = auth_header(second_tokens["access_token"])

    farther = await client.post(
        "/api/drivers/availability",
        headers=first_headers,
        json={"is_online": True, "lat": 19.99, "lng": 73.78},
    )
    closer = await client.post(
        "/api/drivers/availability",
        headers=second_headers,
        json={"is_online": True, "lat": 19.991, "lng": 73.78},
    )
    nearby = await client.get(
        "/api/drivers/nearby",
        headers=first_headers,
        params={"lat": 19.99, "lng": 73.78},
    )

    assert farther.status_code == closer.status_code == 200
    assert [item["driver_id"] for item in nearby.json()] == [
        first_user["id"],
        second_user["id"],
    ]
    assert nearby.json()[0]["lat"] == pytest.approx(19.99)
    assert nearby.json()[0]["lng"] == pytest.approx(73.78)
    assert nearby.json()[1]["lat"] == pytest.approx(19.991)
    assert nearby.json()[0]["distance_km"] < nearby.json()[1]["distance_km"]

    offline = await client.post(
        "/api/drivers/availability",
        headers=second_headers,
        json={"is_online": False},
    )
    nearby_after_offline = await client.get(
        "/api/drivers/nearby",
        headers=first_headers,
        params={"lat": 19.99, "lng": 73.78},
    )
    assert offline.status_code == 200
    assert [item["driver_id"] for item in nearby_after_offline.json()] == [first_user["id"]]
    assert not await redis_client.sismember(DRIVERS_AVAILABLE_KEY, second_user["id"])
    assert second_user["id"] not in await redis_client.zrange(DRIVER_LOCATIONS_KEY, 0, -1)

    back_online = await client.post(
        "/api/drivers/availability",
        headers=second_headers,
        json={"is_online": True},
    )
    nearby_after_reconnect = await client.get(
        "/api/drivers/nearby",
        headers=first_headers,
        params={"lat": 19.99, "lng": 73.78},
    )
    assert back_online.status_code == 200
    assert [item["driver_id"] for item in nearby_after_reconnect.json()] == [
        first_user["id"],
        second_user["id"],
    ]

async def test_expired_heartbeat_prunes_stale_geo_and_availability_members(
    client: AsyncClient,
    redis_client: Redis,
):
    user, tokens = await register_and_login(
        client, email="stale-driver@example.com", phone="+15552000004"
    )
    await create_profile(client, tokens["access_token"], "GEO-102")
    response = await client.post(
        "/api/drivers/availability",
        headers=auth_header(tokens["access_token"]),
        json={"is_online": True, "lat": 19.99, "lng": 73.78},
    )
    assert response.status_code == 200

    geo = GeoRepository(redis_client)
    await redis_client.delete(geo.heartbeat_key(uuid.UUID(user["id"])))
    nearby = await client.get(
        "/api/drivers/nearby",
        headers=auth_header(tokens["access_token"]),
        params={"lat": 19.99, "lng": 73.78},
    )

    assert nearby.status_code == 200
    assert nearby.json() == []
    assert not await redis_client.sismember(DRIVERS_AVAILABLE_KEY, user["id"])
    assert user["id"] not in await redis_client.zrange(DRIVER_LOCATIONS_KEY, 0, -1)


async def test_unverified_driver_cannot_go_online(
    client: AsyncClient,
    redis_client: Redis,
    db_session: AsyncSession,
):
    user, tokens = await register_and_login(
        client, email="unverified-driver@example.com", phone="+15552000006"
    )
    await create_profile(client, tokens["access_token"], "GEO-104")
    profile = await db_session.scalar(
        select(DriverProfile).where(DriverProfile.user_id == uuid.UUID(user["id"]))
    )
    assert profile is not None
    profile.is_verified = False
    await db_session.commit()

    response = await client.post(
        "/api/drivers/availability",
        headers=auth_header(tokens["access_token"]),
        json={"is_online": True, "lat": 19.99, "lng": 73.78},
    )

    assert response.status_code == 403
    assert not await redis_client.sismember(DRIVERS_AVAILABLE_KEY, user["id"])


async def test_location_ping_updates_redis_each_time_and_throttles_postgis_sync(
    client: AsyncClient,
    redis_client: Redis,
    db_session: AsyncSession,
):
    user, tokens = await register_and_login(
        client, email="moving-driver@example.com", phone="+15552000005"
    )
    headers = auth_header(tokens["access_token"])
    await create_profile(client, tokens["access_token"], "GEO-103")
    online = await client.post(
        "/api/drivers/availability",
        headers=headers,
        json={"is_online": True, "lat": 19.99, "lng": 73.78},
    )
    first = await client.post(
        "/api/drivers/location",
        headers=headers,
        json={"lat": 19.991, "lng": 73.781},
    )
    second = await client.post(
        "/api/drivers/location",
        headers=headers,
        json={"lat": 19.992, "lng": 73.782},
    )
    nearby = await client.get(
        "/api/drivers/nearby",
        headers=headers,
        params={"lat": 19.992, "lng": 73.782},
    )

    assert online.status_code == 200
    assert first.status_code == second.status_code == 200
    assert first.json()["persisted_to_database"] is True
    assert second.json()["persisted_to_database"] is False
    assert nearby.json()[0]["driver_id"] == user["id"]
    assert nearby.json()[0]["lat"] == pytest.approx(19.992)
    assert nearby.json()[0]["lng"] == pytest.approx(73.782)

    database_location = await db_session.execute(
        select(
            func.ST_X(DriverProfile.last_known_location),
            func.ST_Y(DriverProfile.last_known_location),
        ).where(DriverProfile.user_id == uuid.UUID(user["id"]))
    )
    db_lng, db_lat = database_location.one()
    assert db_lng == pytest.approx(73.781)
    assert db_lat == pytest.approx(19.991)
