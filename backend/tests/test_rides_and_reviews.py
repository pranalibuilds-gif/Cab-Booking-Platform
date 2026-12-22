import asyncio
import uuid

import pytest
from httpx import AsyncClient
from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.geo_repo import DRIVERS_AVAILABLE_KEY
from app.models.ride_location_snapshot import RideLocationSnapshot
from app.models.user import User


async def register_and_login(
    client: AsyncClient,
    *,
    email: str,
    phone: str,
    role: str,
) -> tuple[dict, str]:
    registered = await client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": "Secure-pass-123",
            "full_name": "Ride Test User",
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
    return registered.json(), login.json()["access_token"]


def headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def make_online_driver(
    client: AsyncClient,
    *,
    email: str,
    phone: str,
    plate: str,
    lat: float,
    lng: float,
) -> tuple[dict, str]:
    user, token = await register_and_login(
        client,
        email=email,
        phone=phone,
        role="DRIVER",
    )
    profile = await client.post(
        "/api/drivers/profile",
        headers=headers(token),
        json={
            "vehicle_make": "Toyota",
            "vehicle_model": "Camry",
            "vehicle_color": "Black",
            "license_plate": plate,
        },
    )
    assert profile.status_code == 201, profile.text
    availability = await client.post(
        "/api/drivers/availability",
        headers=headers(token),
        json={"is_online": True, "lat": lat, "lng": lng},
    )
    assert availability.status_code == 200, availability.text
    return user, token


async def test_full_ride_lifecycle_and_location_snapshots(
    client: AsyncClient,
    redis_client: Redis,
    db_session: AsyncSession,
    authorize_ride,
):
    rider, rider_token = await register_and_login(
        client,
        email="ride-rider@example.com",
        phone="+15553000001",
        role="RIDER",
    )
    driver, driver_token = await make_online_driver(
        client,
        email="ride-driver@example.com",
        phone="+15553000002",
        plate="RIDE-100",
        lat=19.99,
        lng=73.78,
    )

    requested = await client.post(
        "/api/rides",
        headers=headers(rider_token),
        json={
            "pickup": {"lat": 19.99, "lng": 73.78},
            "pickup_address": "Station",
            "dropoff": {"lat": 19.995, "lng": 73.785},
            "dropoff_address": "Airport",
        },
    )
    assert requested.status_code == 201, requested.text
    ride = requested.json()
    assert ride["status"] == "PENDING_PAYMENT"
    assert ride["route_geometry"]["type"] == "LineString"
    authorized = await authorize_ride(client, ride)
    assert authorized.status_code == 200, authorized.text

    accepted = await client.post(
        f"/api/rides/{ride['id']}/accept",
        headers=headers(driver_token),
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "ACCEPTED"
    assert not await redis_client.sismember(DRIVERS_AVAILABLE_KEY, driver["id"])

    arrived = await client.post(
        f"/api/rides/{ride['id']}/arrive",
        headers=headers(driver_token),
    )
    assert arrived.status_code == 200
    started = await client.post(
        f"/api/rides/{ride['id']}/start",
        headers=headers(driver_token),
    )
    assert started.status_code == 200
    completed = await client.post(
        f"/api/rides/{ride['id']}/complete",
        headers=headers(driver_token),
    )
    assert completed.status_code == 200
    assert completed.json()["status"] == "COMPLETED"
    assert completed.json()["final_fare"] == completed.json()["estimated_fare"]
    assert completed.json()["payment_status"] == "CAPTURED"
    assert await redis_client.sismember(DRIVERS_AVAILABLE_KEY, driver["id"])

    snapshots = list(
        (await db_session.execute(
            select(RideLocationSnapshot.event_type)
            .where(RideLocationSnapshot.ride_id == uuid.UUID(ride["id"]))
            .order_by(RideLocationSnapshot.recorded_at)
        ))
        .scalars()
        .all()
    )
    assert snapshots == [
        "PENDING_PAYMENT",
        "REQUESTED",
        "ACCEPTED",
        "DRIVER_ARRIVED",
        "IN_PROGRESS",
        "COMPLETED",
    ]

    rider_review = await client.post(
        f"/api/rides/{ride['id']}/reviews",
        headers=headers(rider_token),
        json={"rating": 5, "comment": "Great ride"},
    )
    driver_review = await client.post(
        f"/api/rides/{ride['id']}/reviews",
        headers=headers(driver_token),
        json={"rating": 4, "comment": "Good rider"},
    )
    assert rider_review.status_code == 201, rider_review.text
    saved_review = await client.get(
        f"/api/rides/{ride['id']}/reviews/me",
        headers=headers(rider_token),
    )
    assert saved_review.status_code == 200
    assert saved_review.json()["rating"] == 5
    assert driver_review.status_code == 201, driver_review.text

    duplicate = await client.post(
        f"/api/rides/{ride['id']}/reviews",
        headers=headers(rider_token),
        json={"rating": 3},
    )
    assert duplicate.status_code == 409

    driver_user = await db_session.get(User, uuid.UUID(driver["id"]))
    rider_user = await db_session.get(User, uuid.UUID(rider["id"]))
    assert driver_user is not None
    assert rider_user is not None
    assert driver_user.rating_count == 1
    assert driver_user.rating_avg == 5.0
    assert rider_user.rating_count == 1
    assert rider_user.rating_avg == 4.0


@pytest.mark.parametrize("arrive_first", [False, True])
async def test_driver_cancellation_requeues_ride_without_releasing_authorization(
    arrive_first: bool,
    client: AsyncClient,
    redis_client: Redis,
    authorize_ride,
):
    rider, rider_token = await register_and_login(
        client,
        email=f"requeue-rider-{arrive_first}@example.com",
        phone="+15553000011" if arrive_first else "+15553000010",
        role="RIDER",
    )
    driver, driver_token = await make_online_driver(
        client,
        email=f"requeue-driver-{arrive_first}@example.com",
        phone="+15553000013" if arrive_first else "+15553000012",
        plate=f"REQUEUE-{int(arrive_first)}",
        lat=19.99,
        lng=73.78,
    )
    created = await client.post(
        "/api/rides",
        headers=headers(rider_token),
        json={
            "pickup": {"lat": 19.99, "lng": 73.78},
            "pickup_address": "Pickup",
            "dropoff": {"lat": 20.0, "lng": 73.79},
            "dropoff_address": "Dropoff",
        },
    )
    ride = created.json()
    assert created.status_code == 201, created.text
    assert (await authorize_ride(client, ride)).status_code == 200
    assert (await client.post(
        f"/api/rides/{ride['id']}/accept",
        headers=headers(driver_token),
    )).status_code == 200
    if arrive_first:
        assert (await client.post(
            f"/api/rides/{ride['id']}/arrive",
            headers=headers(driver_token),
        )).status_code == 200

    requeued = await client.post(
        f"/api/rides/{ride['id']}/cancel",
        headers=headers(driver_token),
        json={"reason": "Unable to continue"},
    )
    payment = await client.get(
        f"/api/rides/{ride['id']}/payment",
        headers=headers(rider_token),
    )
    assert requeued.status_code == 200, requeued.text
    assert requeued.json()["status"] == "REQUESTED"
    assert requeued.json()["driver_id"] is None
    assert payment.json()["status"] == "AUTHORIZED"
    assert await redis_client.sismember(DRIVERS_AVAILABLE_KEY, driver["id"])


async def test_two_drivers_cannot_accept_the_same_ride(
    client: AsyncClient,
    authorize_ride,
    db_session: AsyncSession,
):
    rider, rider_token = await register_and_login(
        client,
        email="race-rider@example.com",
        phone="+15553000003",
        role="RIDER",
    )
    first, first_token = await make_online_driver(
        client,
        email="race-driver-one@example.com",
        phone="+15553000004",
        plate="RACE-101",
        lat=19.99,
        lng=73.78,
    )
    second, second_token = await make_online_driver(
        client,
        email="race-driver-two@example.com",
        phone="+15553000005",
        plate="RACE-102",
        lat=19.991,
        lng=73.781,
    )
    requested = await client.post(
        "/api/rides",
        headers=headers(rider_token),
        json={
            "pickup": {"lat": 19.99, "lng": 73.78},
            "pickup_address": "Pickup",
            "dropoff": {"lat": 20.0, "lng": 73.79},
            "dropoff_address": "Dropoff",
        },
    )
    ride_id = requested.json()["id"]
    authorization = await authorize_ride(client, requested.json())
    assert authorization.status_code == 200, authorization.text

    await db_session.connection()
    responses = await asyncio.gather(
        client.post(f"/api/rides/{ride_id}/accept", headers=headers(first_token)),
        client.post(f"/api/rides/{ride_id}/accept", headers=headers(second_token)),
    )
    assert sorted(response.status_code for response in responses) == [200, 409]


async def test_invalid_transition_unauthorized_access_and_cancellation(client: AsyncClient, authorize_ride):
    rider, rider_token = await register_and_login(
        client,
        email="cancel-rider@example.com",
        phone="+15553000006",
        role="RIDER",
    )
    other_rider, _ = await register_and_login(
        client,
        email="other-rider@example.com",
        phone="+15553000007",
        role="RIDER",
    )
    driver, driver_token = await make_online_driver(
        client,
        email="cancel-driver@example.com",
        phone="+15553000008",
        plate="CANCEL-103",
        lat=19.99,
        lng=73.78,
    )
    requested = await client.post(
        "/api/rides",
        headers=headers(rider_token),
        json={
            "pickup": {"lat": 19.99, "lng": 73.78},
            "pickup_address": "Pickup",
            "dropoff": {"lat": 20.0, "lng": 73.79},
            "dropoff_address": "Dropoff",
        },
    )
    ride_id = requested.json()["id"]
    authorization = await authorize_ride(client, requested.json())
    assert authorization.status_code == 200, authorization.text

    bad_transition = await client.post(
        f"/api/rides/{ride_id}/start",
        headers=headers(driver_token),
    )
    assert bad_transition.status_code == 403

    wrong_driver, wrong_driver_token = await make_online_driver(
        client,
        email="wrong-driver@example.com",
        phone="+15553000009",
        plate="WRONG-104",
        lat=19.992,
        lng=73.782,
    )
    accepted = await client.post(
        f"/api/rides/{ride_id}/accept",
        headers=headers(driver_token),
    )
    assert accepted.status_code == 200
    wrong_arrive = await client.post(
        f"/api/rides/{ride_id}/arrive",
        headers=headers(wrong_driver_token),
    )
    assert wrong_arrive.status_code == 403

    canceled = await client.post(
        f"/api/rides/{ride_id}/cancel",
        headers=headers(rider_token),
        json={"reason": "Changed plans"},
    )
    assert canceled.status_code == 200
