from decimal import Decimal
import hashlib
import hmac
import json
import os
import time

import pytest
from httpx import AsyncClient
from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.webhook_event import WebhookEvent
from app.repositories.geo_repo import DRIVERS_AVAILABLE_KEY
from app.services.payment_service import amount_to_cents
from app.services.stripe_gateway import StripeGatewayError


def headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_amount_to_cents_rounds_decimal_minor_units():
    assert amount_to_cents(Decimal("12.345")) == 1235
    assert amount_to_cents("12.344") == 1234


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
            "full_name": "Payment Test User",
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


async def create_online_driver(
    client: AsyncClient,
    *,
    email: str,
    phone: str,
    plate: str,
) -> tuple[dict, str]:
    user, token = await register_and_login(client, email=email, phone=phone, role="DRIVER")
    profile = await client.post(
        "/api/drivers/profile",
        headers=headers(token),
        json={
            "vehicle_make": "Honda",
            "vehicle_model": "Civic",
            "vehicle_color": "Silver",
            "license_plate": plate,
        },
    )
    assert profile.status_code == 201, profile.text
    online = await client.post(
        "/api/drivers/availability",
        headers=headers(token),
        json={"is_online": True, "lat": 19.99, "lng": 73.78},
    )
    assert online.status_code == 200, online.text
    return user, token


async def create_ride(client: AsyncClient, token: str) -> dict:
    response = await client.post(
        "/api/rides",
        headers=headers(token),
        json={
            "pickup": {"lat": 19.99, "lng": 73.78},
            "pickup_address": "Pickup",
            "dropoff": {"lat": 20.0, "lng": 73.79},
            "dropoff_address": "Dropoff",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_manual_authorization_webhook_and_capture_lifecycle(
    client: AsyncClient,
    redis_client: Redis,
    authorize_ride,
):
    from app.main import app

    rider, rider_token = await register_and_login(
        client,
        email="payment-rider@example.com",
        phone="+15554000001",
        role="RIDER",
    )
    driver, driver_token = await create_online_driver(
        client,
        email="payment-driver@example.com",
        phone="+15554000002",
        plate="PAY-100",
    )
    ride = await create_ride(client, rider_token)
    assert ride["status"] == "PENDING_PAYMENT"
    assert ride["payment_status"] == "REQUIRES_CONFIRMATION"
    assert ride["client_secret"].startswith(ride["payment_intent_id"])
    gateway = app.state.test_stripe_gateway
    created = gateway.created[-1]
    assert created["amount_cents"] == amount_to_cents(ride["estimated_fare"])
    assert created["currency"] == "usd"
    assert created["idempotency_key"] == f"ride-create-{ride['id']}"

    not_authorized = await client.post(
        f"/api/rides/{ride['id']}/accept",
        headers=headers(driver_token),
    )
    assert not_authorized.status_code == 409

    authorized = await authorize_ride(client, ride)
    duplicate = await authorize_ride(client, ride)
    assert authorized.status_code == duplicate.status_code == 200
    payment = await client.get(
        f"/api/rides/{ride['id']}/payment",
        headers=headers(rider_token),
    )
    assert payment.status_code == 200
    assert payment.json()["status"] == "AUTHORIZED"

    accepted = await client.post(
        f"/api/rides/{ride['id']}/accept",
        headers=headers(driver_token),
    )
    assert accepted.status_code == 200, accepted.text
    assert not await redis_client.sismember(DRIVERS_AVAILABLE_KEY, driver["id"])
    arrived = await client.post(
        f"/api/rides/{ride['id']}/arrive",
        headers=headers(driver_token),
    )
    started = await client.post(
        f"/api/rides/{ride['id']}/start",
        headers=headers(driver_token),
    )
    completed = await client.post(
        f"/api/rides/{ride['id']}/complete",
        headers=headers(driver_token),
    )
    assert arrived.status_code == started.status_code == completed.status_code == 200

    payment = await client.get(
        f"/api/rides/{ride['id']}/payment",
        headers=headers(rider_token),
    )
    assert payment.json()["status"] == "CAPTURED"
    assert gateway.captured == [ride["payment_intent_id"]]


async def test_webhook_requires_and_verifies_signature(client: AsyncClient):
    missing = await client.post("/api/webhooks/stripe", content=b'{"type":"noop"}')
    invalid = await client.post(
        "/api/webhooks/stripe",
        content=b'{"type":"noop"}',
        headers={"Stripe-Signature": "t=1,v1=not-a-valid-signature"},
    )
    assert missing.status_code == invalid.status_code == 400


async def test_duplicate_webhook_event_is_only_recorded_once(
    client: AsyncClient,
    db_session: AsyncSession,
):
    raw_body = json.dumps({
        "id": "evt_test_idempotent",
        "object": "event",
        "type": "unhandled.event",
    }).encode()
    timestamp = int(time.time())
    signed_payload = f"{timestamp}.{raw_body.decode()}".encode()
    signature = hmac.new(
        os.environ["STRIPE_WEBHOOK_SECRET"].encode(),
        signed_payload,
        hashlib.sha256,
    ).hexdigest()
    headers = {"Stripe-Signature": f"t={timestamp},v1={signature}"}

    first = await client.post("/api/webhooks/stripe", content=raw_body, headers=headers)
    duplicate = await client.post("/api/webhooks/stripe", content=raw_body, headers=headers)
    event_count = await db_session.scalar(
        select(func.count()).select_from(WebhookEvent).where(
            WebhookEvent.event_id == "evt_test_idempotent"
        )
    )

    assert first.status_code == duplicate.status_code == 200
    assert event_count == 1


async def test_capture_failure_completes_ride_and_restores_driver(
    client: AsyncClient,
    redis_client: Redis,
    authorize_ride,
    monkeypatch: pytest.MonkeyPatch,
):
    from app.main import app

    rider, rider_token = await register_and_login(
        client,
        email="capture-failure-rider@example.com",
        phone="+15554000021",
        role="RIDER",
    )
    driver, driver_token = await create_online_driver(
        client,
        email="capture-failure-driver@example.com",
        phone="+15554000022",
        plate="CAP-100",
    )
    ride = await create_ride(client, rider_token)
    assert (await authorize_ride(client, ride)).status_code == 200
    for action in ("accept", "arrive", "start"):
        response = await client.post(
            f"/api/rides/{ride['id']}/{action}",
            headers=headers(driver_token),
        )
        assert response.status_code == 200, response.text

    async def fail_capture(
        _payment_intent_id: str,
        _amount_cents: int,
        _idempotency_key: str,
    ) -> None:
        raise StripeGatewayError("temporary Stripe failure")

    monkeypatch.setattr(app.state.test_stripe_gateway, "capture_payment_intent", fail_capture)
    completed = await client.post(
        f"/api/rides/{ride['id']}/complete",
        headers=headers(driver_token),
    )
    payment = await client.get(
        f"/api/rides/{ride['id']}/payment",
        headers=headers(rider_token),
    )

    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "COMPLETED"
    assert completed.json()["payment_status"] == "CAPTURE_FAILED"
    assert payment.json()["status"] == "CAPTURE_FAILED"
    assert await redis_client.sismember(DRIVERS_AVAILABLE_KEY, driver["id"])


async def test_cancellation_releases_unconfirmed_and_authorized_intents(
    client: AsyncClient,
    authorize_ride,
):
    from app.main import app

    _rider, rider_token = await register_and_login(
        client,
        email="cancel-payment-rider@example.com",
        phone="+15554000003",
        role="RIDER",
    )
    gateway = app.state.test_stripe_gateway

    pending = await create_ride(client, rider_token)
    cancelled_pending = await client.post(
        f"/api/rides/{pending['id']}/cancel",
        headers=headers(rider_token),
        json={"reason": "Not confirmed"},
    )
    assert cancelled_pending.status_code == 200
    assert cancelled_pending.json()["status"] == "CANCELLED"
    summary = await client.get(
        f"/api/rides/{pending['id']}/payment",
        headers=headers(rider_token),
    )
    assert summary.json()["status"] == "CANCELLED"
    assert pending["payment_intent_id"] in gateway.cancelled

    authorized = await create_ride(client, rider_token)
    webhook = await authorize_ride(client, authorized)
    assert webhook.status_code == 200
    cancelled_authorized = await client.post(
        f"/api/rides/{authorized['id']}/cancel",
        headers=headers(rider_token),
        json={"reason": "Changed plans"},
    )
    assert cancelled_authorized.status_code == 200
    summary = await client.get(
        f"/api/rides/{authorized['id']}/payment",
        headers=headers(rider_token),
    )
    assert summary.json()["status"] == "CANCELLED"
    assert gateway.cancelled.count(authorized["payment_intent_id"]) == 1


async def test_payment_summary_is_participant_only(client: AsyncClient):
    _rider, rider_token = await register_and_login(
        client,
        email="payment-owner@example.com",
        phone="+15554000004",
        role="RIDER",
    )
    _other, other_token = await register_and_login(
        client,
        email="payment-outsider@example.com",
        phone="+15554000005",
        role="RIDER",
    )
    ride = await create_ride(client, rider_token)
    response = await client.get(
        f"/api/rides/{ride['id']}/payment",
        headers=headers(other_token),
    )
    assert response.status_code == 403
