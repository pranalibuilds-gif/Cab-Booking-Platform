import hashlib
import hmac
import json
import time
import uuid

import pytest
import stripe
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from sqlalchemy import delete, select

from app.api.deps import get_redis
from app.core.config import get_settings
from app.core.database import async_sessionmaker_factory
from app.models.driver import DriverProfile
from app.models.ride import Ride
from app.models.user import User
from app.services.realtime_service import RealtimePublisher
from app.services.stripe_gateway import get_stripe_gateway


class FakeStripeGateway:
    async def create_manual_payment_intent(
        self,
        amount_cents: int,
        currency: str,
        metadata: dict[str, str],
        idempotency_key: str,
    ) -> tuple[str, str, str]:
        intent_id = f"pi_ws_{uuid.uuid4().hex}"
        return intent_id, f"{intent_id}_secret_test", "requires_payment_method"

    async def capture_payment_intent(
        self,
        payment_intent_id: str,
        amount_cents: int,
        idempotency_key: str,
    ) -> dict[str, str]:
        return {"id": payment_intent_id, "status": "succeeded"}

    async def cancel_payment_intent(
        self,
        payment_intent_id: str,
        idempotency_key: str,
    ) -> dict[str, str]:
        return {"id": payment_intent_id, "status": "canceled"}

    async def construct_webhook_event(self, payload: bytes, sig_header: str):
        return stripe.Webhook.construct_event(
            payload,
            sig_header,
            get_settings().stripe_webhook_secret,
        )


def signed_authorization_event(payment_intent_id: str) -> tuple[bytes, str]:
    raw_body = json.dumps(
        {
            "id": f"evt_{uuid.uuid4().hex}",
            "object": "event",
            "type": "payment_intent.amount_capturable_updated",
            "data": {"object": {"id": payment_intent_id}},
        },
        indent=2,
    ).encode()
    timestamp = int(time.time())
    signed_payload = f"{timestamp}.{raw_body.decode()}".encode()
    signature = hmac.new(
        get_settings().stripe_webhook_secret.encode(),
        signed_payload,
        hashlib.sha256,
    ).hexdigest()
    return raw_body, f"t={timestamp},v1={signature}"


def create_account(client: TestClient, email: str, phone: str, role: str) -> tuple[dict, str]:
    registration = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": "Secure-pass-123",
            "full_name": f"Realtime {role.title()}",
            "phone": phone,
            "role": role,
        },
    )
    assert registration.status_code == 201, registration.text
    login = client.post(
        "/api/auth/login",
        json={"email": email, "password": "Secure-pass-123"},
    )
    assert login.status_code == 200, login.text
    return registration.json(), login.json()["access_token"]


def auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def receive_json(websocket, timeout: float = 5.0) -> dict:
    message = websocket._send_queue.get(timeout=timeout)
    if isinstance(message, BaseException):
        raise message
    websocket._raise_on_close(message)
    return json.loads(message["text"])


async def test_offer_timeout_allows_only_one_redispatch_claim(redis_client):
    publisher = RealtimePublisher(redis_client)
    ride_id = uuid.uuid4()

    await publisher.dispatch_ride_offers(
        ride_id=ride_id,
        candidate_driver_ids=[],
        payload={"ride_id": str(ride_id)},
    )
    assert not await publisher.claim_ride_redispatch(ride_id)

    await redis_client.delete(f"ride:offer_deadline:{ride_id}")
    assert await publisher.claim_ride_redispatch(ride_id)
    assert not await publisher.claim_ride_redispatch(ride_id)


@pytest.mark.asyncio
async def test_authenticated_websocket_ride_offer_location_and_status_flow(redis_client):
    from app.main import app
    from app.api.ws.manager import websocket_manager

    await redis_client.flushdb()
    gateway = FakeStripeGateway()
    app.dependency_overrides[get_stripe_gateway] = lambda: gateway
    emails: list[str] = []
    suffix = str(uuid.uuid4().int % 100000000)

    try:
        with TestClient(app) as client:
            rider, rider_token = create_account(
                client,
                f"ws-rider-{suffix}@example.com",
                f"+15556{suffix}",
                "RIDER",
            )
            emails.append(f"ws-rider-{suffix}@example.com")
            driver, driver_token = create_account(
                client,
                f"ws-driver-{suffix}@example.com",
                f"+15557{suffix}",
                "DRIVER",
            )
            emails.append(f"ws-driver-{suffix}@example.com")
            other_driver, other_driver_token = create_account(
                client,
                f"ws-driver-two-{suffix}@example.com",
                f"+15558{suffix}",
                "DRIVER",
            )
            emails.append(f"ws-driver-two-{suffix}@example.com")

            for token, plate in (
                (driver_token, f"WS-{suffix[:5]}A"),
                (other_driver_token, f"WS-{suffix[:5]}B"),
            ):
                profile = client.post(
                    "/api/drivers/profile",
                    headers=auth_header(token),
                    json={
                        "vehicle_make": "Toyota",
                        "vehicle_model": "Prius",
                        "vehicle_color": "Blue",
                        "license_plate": plate,
                    },
                )
                assert profile.status_code == 201, profile.text
                online = client.post(
                    "/api/drivers/availability",
                    headers=auth_header(token),
                    json={"is_online": True, "lat": 19.99, "lng": 73.78},
                )
                assert online.status_code == 200, online.text

            nearby = client.get(
                "/api/drivers/nearby",
                headers=auth_header(rider_token),
                params={"lat": 19.99, "lng": 73.78},
            )
            assert {item["driver_id"] for item in nearby.json()} == {
                driver["id"],
                other_driver["id"],
            }

            with client.websocket_connect("/ws/rider") as unauthenticated_socket:
                with pytest.raises(WebSocketDisconnect) as unauthenticated:
                    receive_json(unauthenticated_socket)
            assert unauthenticated.value.code == 4401

            with client.websocket_connect(f"/ws/rider?token={driver_token}") as wrong_role_socket:
                with pytest.raises(WebSocketDisconnect) as wrong_role:
                    receive_json(wrong_role_socket)
            assert wrong_role.value.code == 4403

            with (
                client.websocket_connect(f"/ws/driver?token={driver_token}") as driver_socket,
                client.websocket_connect(f"/ws/driver?token={other_driver_token}") as other_driver_socket,
                client.websocket_connect(f"/ws/rider?token={rider_token}") as rider_socket,
            ):
                assert receive_json(driver_socket)["type"] == "connection.ready"
                assert receive_json(other_driver_socket)["type"] == "connection.ready"
                ready = receive_json(rider_socket)
                assert ready["type"] == "connection.ready"
                assert ready["payload"]["active_ride"] is None

                ride_response = client.post(
                    "/api/rides",
                    headers=auth_header(rider_token),
                    json={
                        "pickup": {"lat": 19.99, "lng": 73.78},
                        "pickup_address": "Pickup",
                        "dropoff": {"lat": 20.0, "lng": 73.79},
                        "dropoff_address": "Dropoff",
                    },
                )
                assert ride_response.status_code == 201, ride_response.text
                ride = ride_response.json()
                raw_body, signature = signed_authorization_event(ride["payment_intent_id"])
                webhook = client.post(
                    "/api/webhooks/stripe",
                    content=raw_body,
                    headers={"Stripe-Signature": signature},
                )
                assert webhook.status_code == 200, webhook.text
                assert await redis_client.smembers(f"ride:candidates:{ride['id']}") == {
                    driver["id"],
                    other_driver["id"],
                }

                offer = receive_json(driver_socket)
                other_offer = receive_json(other_driver_socket)
                assert offer["type"] == "ride.offer"
                assert other_offer["type"] == "ride.offer"
                assert offer["payload"]["ride_id"] == ride["id"]
                requested_update = receive_json(rider_socket)
                assert requested_update["type"] == "ride.status_updated"
                assert requested_update["payload"]["status"] == "REQUESTED"

                accepted = client.post(
                    f"/api/rides/{ride['id']}/accept",
                    headers=auth_header(driver_token),
                )
                assert accepted.status_code == 200, accepted.text
                rider_accepted = receive_json(rider_socket)
                assert rider_accepted["type"] == "ride.accepted"
                assert rider_accepted["payload"]["driver"]["id"] == driver["id"]
                assert receive_json(driver_socket)["type"] == "ride.accepted"
                assert uuid.UUID(ride["id"]) in websocket_manager._by_ride
                closed_offer = receive_json(other_driver_socket)
                assert closed_offer["type"] == "ride.offer_closed"

                driver_socket.send_text("{invalid-json")
                assert receive_json(driver_socket)["type"] == "error"
                driver_socket.send_json(
                    {"type": "driver.location_update", "payload": {"lat": 500, "lng": 73.78}}
                )
                assert receive_json(driver_socket)["type"] == "error"
                driver_socket.send_json({"type": "ping"})
                assert receive_json(driver_socket)["type"] == "pong"

                driver_socket.send_json(
                    {"type": "driver.location_update", "payload": {"lat": 19.992, "lng": 73.782}}
                )
                driver_socket.send_json({"type": "ping"})
                assert receive_json(driver_socket)["type"] == "pong"
                updated_location = await redis_client.geopos(
                    "drivers:locations",
                    driver["id"],
                )
                assert updated_location[0] is not None
                assert float(updated_location[0][1]) == pytest.approx(19.992, abs=1e-4)
                location = receive_json(rider_socket)
                assert location["type"] == "driver.location_updated"
                assert location["payload"]["lat"] == pytest.approx(19.992)
                assert location["payload"]["lng"] == pytest.approx(73.782)

                with client.websocket_connect(f"/ws/rider?token={rider_token}") as reconnected_socket:
                    reconnected = receive_json(reconnected_socket)
                    assert reconnected["type"] == "connection.ready"
                    assert reconnected["payload"]["active_ride"]["status"] == "ACCEPTED"
                    assert reconnected["payload"]["driver_location"]["lat"] == pytest.approx(19.992)

                for action, expected_status in (
                    ("arrive", "DRIVER_ARRIVED"),
                    ("start", "IN_PROGRESS"),
                    ("complete", "COMPLETED"),
                ):
                    response = client.post(
                        f"/api/rides/{ride['id']}/{action}",
                        headers=auth_header(driver_token),
                    )
                    assert response.status_code == 200, response.text
                    update = receive_json(rider_socket)
                    assert update["type"] == "ride.status_updated"
                    assert update["payload"]["status"] == expected_status

                second_ride_response = client.post(
                    "/api/rides",
                    headers=auth_header(rider_token),
                    json={
                        "pickup": {"lat": 19.99, "lng": 73.78},
                        "pickup_address": "Pickup",
                        "dropoff": {"lat": 20.0, "lng": 73.79},
                        "dropoff_address": "Dropoff",
                    },
                )
                assert second_ride_response.status_code == 201
                second_ride = second_ride_response.json()
                second_body, second_signature = signed_authorization_event(
                    second_ride["payment_intent_id"]
                )
                assert client.post(
                    "/api/webhooks/stripe",
                    content=second_body,
                    headers={"Stripe-Signature": second_signature},
                ).status_code == 200
                assert receive_json(rider_socket)["payload"]["status"] == "REQUESTED"
                cancelled = client.post(
                    f"/api/rides/{second_ride['id']}/cancel",
                    headers=auth_header(rider_token),
                    json={"reason": "No longer needed"},
                )
                assert cancelled.status_code == 200
                cancelled_update = receive_json(rider_socket)
                assert cancelled_update["type"] == "ride.status_updated"
                assert cancelled_update["payload"]["status"] == "CANCELLED"

            time.sleep(0.1)
            assert websocket_manager.connection_count == 0, list(
                str(connection.user_id)
                for connection in websocket_manager._connections.values()
            )
    finally:
        app.dependency_overrides.pop(get_stripe_gateway, None)
        if emails:
            async with async_sessionmaker_factory() as session:
                persisted_ids = list(
                    (
                        await session.execute(
                            select(User.id).where(User.email.in_(emails))
                        )
                    )
                    .scalars()
                    .all()
                )
                if persisted_ids:
                    await session.execute(
                        delete(Ride).where(
                            (Ride.rider_id.in_(persisted_ids))
                            | (Ride.driver_id.in_(persisted_ids))
                        )
                    )
                    await session.execute(
                        delete(DriverProfile).where(DriverProfile.user_id.in_(persisted_ids))
                    )
                    await session.execute(delete(User).where(User.id.in_(persisted_ids)))
                await session.commit()
        await redis_client.flushdb()
