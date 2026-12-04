from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_redis
from app.core.database import get_db
from app.repositories.geo_repo import GeoRepository
from app.services.payment_service import PaymentService
from app.services.stripe_gateway import StripeGateway, get_stripe_gateway

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])


@router.post("/stripe")
async def stripe_webhook(
    request: Request,
    stripe_signature: str | None = Header(default=None, alias="Stripe-Signature"),
    session: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
    gateway: StripeGateway = Depends(get_stripe_gateway),
) -> dict[str, object]:
    if not stripe_signature:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Stripe-Signature header is required")
    raw_body = await request.body()
    return await PaymentService(session, gateway, GeoRepository(redis)).handle_webhook(
        raw_body,
        stripe_signature,
    )
