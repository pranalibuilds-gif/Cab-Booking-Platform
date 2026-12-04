import os
import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
import stripe
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession


def pytest_configure() -> None:
    test_database_url = os.getenv("TEST_DATABASE_URL")
    if test_database_url:
        os.environ["DATABASE_URL"] = test_database_url
    test_redis_url = os.getenv("TEST_REDIS_URL", "redis://127.0.0.1:6379/1")
    os.environ["REDIS_URL"] = test_redis_url
    os.environ.setdefault("STRIPE_SECRET_KEY", "sk_test_phase5")
    os.environ.setdefault("STRIPE_WEBHOOK_SECRET", "whsec_test_phase5_secret")


class FakeStripeGateway:
    def __init__(self) -> None:
        self.created: list[dict[str, object]] = []
        self.captured: list[str] = []
        self.cancelled: list[str] = []

    async def create_manual_payment_intent(
        self,
        amount_cents: int,
        currency: str,
        metadata: dict[str, str],
        idempotency_key: str,
    ) -> tuple[str, str, str]:
        intent_id = f"pi_test_{uuid.uuid4().hex}"
        self.created.append(
            {
                "amount_cents": amount_cents,
                "currency": currency,
                "metadata": metadata,
                "idempotency_key": idempotency_key,
                "intent_id": intent_id,
            }
        )
        return intent_id, f"{intent_id}_secret_test", "requires_payment_method"

    async def capture_payment_intent(
        self,
        payment_intent_id: str,
        amount_cents: int,
        idempotency_key: str,
    ) -> dict[str, str]:
        self.captured.append(payment_intent_id)
        return {"id": payment_intent_id, "status": "succeeded"}

    async def cancel_payment_intent(
        self,
        payment_intent_id: str,
        idempotency_key: str,
    ) -> dict[str, str]:
        self.cancelled.append(payment_intent_id)
        return {"id": payment_intent_id, "status": "canceled"}

    async def construct_webhook_event(self, payload: bytes, sig_header: str):
        return stripe.Webhook.construct_event(
            payload,
            sig_header,
            os.environ["STRIPE_WEBHOOK_SECRET"],
        )


@pytest_asyncio.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    from app.core.database import engine

    async with engine.connect() as connection:
        outer_transaction = await connection.begin()
        session = AsyncSession(
            bind=connection,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            yield session
        finally:
            await session.close()
            await outer_transaction.rollback()
            await engine.dispose()


@pytest_asyncio.fixture
async def redis_client() -> AsyncIterator[Redis]:
    client = Redis.from_url(os.environ["REDIS_URL"], decode_responses=True)
    await client.flushdb()
    try:
        yield client
    finally:
        await client.flushdb()
        await client.aclose()


@pytest_asyncio.fixture
async def client(
    db_session: AsyncSession,
    redis_client: Redis,
) -> AsyncIterator[AsyncClient]:
    from app.api.deps import get_redis
    from app.core.database import get_db
    from app.main import app
    from app.services.stripe_gateway import get_stripe_gateway

    async def override_get_db() -> AsyncIterator[AsyncSession]:
        yield db_session

    async def override_get_redis() -> Redis:
        return redis_client

    fake_gateway = FakeStripeGateway()

    def override_get_stripe_gateway() -> FakeStripeGateway:
        return fake_gateway

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_redis] = override_get_redis
    app.dependency_overrides[get_stripe_gateway] = override_get_stripe_gateway
    app.state.test_stripe_gateway = fake_gateway
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_redis, None)
        app.dependency_overrides.pop(get_stripe_gateway, None)
        del app.state.test_stripe_gateway


@pytest.fixture
def authorize_ride():
    async def authorize(client, ride: dict[str, object]) -> dict:
        import hashlib
        import hmac
        import json
        import time

        event = {
            "id": f"evt_{uuid.uuid4().hex}",
            "object": "event",
            "type": "payment_intent.amount_capturable_updated",
            "data": {"object": {"id": ride["payment_intent_id"]}},
        }
        raw_body = json.dumps(event, indent=2).encode()
        timestamp = int(time.time())
        signed_payload = f"{timestamp}.{raw_body.decode()}".encode()
        signature = hmac.new(
            os.environ["STRIPE_WEBHOOK_SECRET"].encode(),
            signed_payload,
            hashlib.sha256,
        ).hexdigest()
        return await client.post(
            "/api/webhooks/stripe",
            content=raw_body,
            headers={"Stripe-Signature": f"t={timestamp},v1={signature}"},
        )

    return authorize
