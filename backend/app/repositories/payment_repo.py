import uuid

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.payment import Payment, PaymentStatus


class PaymentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        *,
        ride_id: uuid.UUID,
        stripe_payment_intent_id: str,
        amount,
        currency: str,
        status: PaymentStatus,
    ) -> Payment:
        payment = Payment(
            ride_id=ride_id,
            stripe_payment_intent_id=stripe_payment_intent_id,
            amount=amount,
            currency=currency,
            status=status,
        )
        self.session.add(payment)
        await self.session.flush()
        return payment

    async def get_by_ride_id(self, ride_id: uuid.UUID, *, for_update: bool = False) -> Payment | None:
        statement = select(Payment).where(Payment.ride_id == ride_id)
        if for_update:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        return await self.session.scalar(statement)

    async def get_by_payment_intent_id(
        self,
        payment_intent_id: str,
        *,
        for_update: bool = False,
    ) -> Payment | None:
        statement = select(Payment).where(Payment.stripe_payment_intent_id == payment_intent_id)
        if for_update:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        return await self.session.scalar(statement)

    async def update_status(
        self,
        payment_id: uuid.UUID,
        expected_statuses: tuple[PaymentStatus, ...],
        new_status: PaymentStatus,
    ) -> Payment | None:
        statement = (
            update(Payment)
            .where(Payment.id == payment_id, Payment.status.in_(expected_statuses))
            .values(status=new_status)
            .returning(Payment)
            .execution_options(synchronize_session=False)
        )
        result = await self.session.execute(statement)
        return result.scalar_one_or_none()
