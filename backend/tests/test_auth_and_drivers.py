import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User


async def register(
    client: AsyncClient,
    *,
    email: str = "rider@example.com",
    phone: str = "+15550000001",
    role: str = "RIDER",
) -> dict:
    response = await client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": "Secure-pass-123",
            "full_name": "Test User",
            "phone": phone,
            "role": role,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def login(client: AsyncClient, email: str) -> dict:
    response = await client.post(
        "/api/auth/login",
        json={"email": email, "password": "Secure-pass-123"},
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("role", ["RIDER", "DRIVER"])
async def test_registers_both_roles_without_exposing_password_hash(client: AsyncClient, role: str):
    user = await register(
        client,
        email=f"{role.lower()}@example.com",
        phone=f"+1555000000{1 if role == 'RIDER' else 2}",
        role=role,
    )

    assert user["role"] == role
    assert "hashed_password" not in user
    assert user["rating_avg"] == 5.0
    assert user["rating_count"] == 0


@pytest.mark.parametrize(
    ("email", "phone"),
    [
        ("RIDER@example.com", "+15550000002"),
        ("other@example.com", "+15550000001"),
    ],
)
async def test_duplicate_email_or_phone_returns_conflict(client: AsyncClient, email: str, phone: str):
    await register(client)
    response = await client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": "Secure-pass-123",
            "full_name": "Duplicate User",
            "phone": phone,
            "role": "RIDER",
        },
    )

    assert response.status_code == 409


async def test_login_uses_same_generic_error_for_unknown_email_and_bad_password(client: AsyncClient):
    await register(client)
    wrong_password = await client.post(
        "/api/auth/login",
        json={"email": "rider@example.com", "password": "wrong-password"},
    )
    unknown_email = await client.post(
        "/api/auth/login",
        json={"email": "unknown@example.com", "password": "wrong-password"},
    )

    assert wrong_password.status_code == unknown_email.status_code == 401
    assert wrong_password.json()["detail"] == unknown_email.json()["detail"] == "Invalid email or password"


async def test_refresh_tokens_are_single_use_and_rejected_as_access_tokens(client: AsyncClient):
    await register(client)
    tokens = await login(client, "rider@example.com")

    refresh_as_access = await client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {tokens['refresh_token']}"},
    )
    rotated = await client.post("/api/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert rotated.status_code == 200, rotated.text
    replay = await client.post("/api/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    authenticated = await client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {rotated.json()['access_token']}"},
    )

    assert refresh_as_access.status_code == 401
    assert rotated.status_code == 200
    assert replay.status_code == 401
    assert authenticated.status_code == 200


async def test_inactive_user_cannot_refresh_or_access_profile(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await register(client)
    tokens = await login(client, "rider@example.com")
    user = await db_session.scalar(select(User).where(User.email == "rider@example.com"))
    assert user is not None
    user.is_active = False
    await db_session.commit()

    refreshed = await client.post("/api/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    current_user = await client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )

    assert refreshed.status_code == 401
    assert current_user.status_code == 401


async def test_rider_cannot_create_driver_profile(client: AsyncClient):
    await register(client)
    tokens = await login(client, "rider@example.com")

    response = await client.post(
        "/api/drivers/profile",
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
        json={
            "vehicle_make": "Toyota",
            "vehicle_model": "Corolla",
            "vehicle_color": "Blue",
            "license_plate": "TEST-100",
        },
    )

    assert response.status_code == 403


async def test_driver_can_create_fetch_update_and_cannot_duplicate_profile_or_plate(client: AsyncClient):
    await register(client, email="driver1@example.com", phone="+15550000001", role="DRIVER")
    first_tokens = await login(client, "driver1@example.com")
    first_headers = {"Authorization": f"Bearer {first_tokens['access_token']}"}
    profile_payload = {
        "vehicle_make": "Toyota",
        "vehicle_model": "Corolla",
        "vehicle_color": "Blue",
        "license_plate": "test-100",
    }

    not_onboarded = await client.get("/api/drivers/profile/me", headers=first_headers)
    created = await client.post("/api/drivers/profile", headers=first_headers, json=profile_payload)
    fetched = await client.get("/api/drivers/profile/me", headers=first_headers)
    duplicate_profile = await client.post(
        "/api/drivers/profile",
        headers=first_headers,
        json={**profile_payload, "license_plate": "TEST-101"},
    )
    updated = await client.patch(
        "/api/drivers/profile/me",
        headers=first_headers,
        json={"vehicle_color": "Green"},
    )

    assert created.status_code == 201, created.text
    assert created.json()["license_plate"] == "TEST-100"
    assert created.json()["is_verified"] is True
    assert created.json()["is_online"] is False
    assert not_onboarded.status_code == 404
    assert fetched.status_code == 200
    assert duplicate_profile.status_code == 409
    assert updated.status_code == 200
    assert updated.json()["vehicle_color"] == "Green"

    await register(client, email="driver2@example.com", phone="+15550000002", role="DRIVER")
    second_tokens = await login(client, "driver2@example.com")
    duplicate_plate = await client.post(
        "/api/drivers/profile",
        headers={"Authorization": f"Bearer {second_tokens['access_token']}"},
        json=profile_payload,
    )
    assert duplicate_plate.status_code == 409
