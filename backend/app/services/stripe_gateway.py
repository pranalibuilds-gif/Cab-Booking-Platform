import asyncio
from collections.abc import Mapping
from functools import partial
from typing import Any

import stripe

from app.core.config import get_settings


class StripeGatewayError(RuntimeError):
    pass


class StripeGateway:
    def __init__(self) -> None:
        self.settings = get_settings()

    def _api_key(self) -> str:
        if not self.settings.stripe_secret_key:
            raise StripeGatewayError("Stripe secret key is not configured")
        return self.settings.stripe_secret_key

    async def create_manual_payment_intent(
        self,
        amount_cents: int,
        currency: str,
        metadata: Mapping[str, str],
        idempotency_key: str,
    ) -> tuple[str, str, str]:
        try:
            intent = await asyncio.to_thread(
                partial(
                    stripe.PaymentIntent.create,
                    amount=amount_cents,
                    currency=currency,
                    capture_method="manual",
                    metadata=dict(metadata),
                    idempotency_key=idempotency_key,
                    api_key=self._api_key(),
                )
            )
        except stripe.StripeError as exc:
            raise StripeGatewayError("Stripe could not authorize the payment") from exc
        return intent.id, intent.client_secret, intent.status

    async def capture_payment_intent(
        self,
        payment_intent_id: str,
        amount_cents: int,
        idempotency_key: str,
    ) -> Any:
        try:
            return await asyncio.to_thread(
                partial(
                    stripe.PaymentIntent.capture,
                    payment_intent_id,
                    amount_to_capture=amount_cents,
                    idempotency_key=idempotency_key,
                    api_key=self._api_key(),
                )
            )
        except stripe.StripeError as exc:
            raise StripeGatewayError("Stripe could not capture the payment") from exc

    async def cancel_payment_intent(
        self,
        payment_intent_id: str,
        idempotency_key: str,
    ) -> Any:
        try:
            return await asyncio.to_thread(
                partial(
                    stripe.PaymentIntent.cancel,
                    payment_intent_id,
                    idempotency_key=idempotency_key,
                    api_key=self._api_key(),
                )
            )
        except stripe.StripeError as exc:
            raise StripeGatewayError("Stripe could not release the payment authorization") from exc

    async def construct_webhook_event(self, payload: bytes, sig_header: str) -> Any:
        if not self.settings.stripe_webhook_secret:
            raise StripeGatewayError("Stripe webhook secret is not configured")
        try:
            return await asyncio.to_thread(
                stripe.Webhook.construct_event,
                payload,
                sig_header,
                self.settings.stripe_webhook_secret,
            )
        except (stripe.SignatureVerificationError, ValueError):
            raise


def get_stripe_gateway() -> StripeGateway:
    return StripeGateway()
