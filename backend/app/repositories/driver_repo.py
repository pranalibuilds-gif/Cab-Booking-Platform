import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.driver import DriverProfile


class DriverRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_user_id(self, user_id: uuid.UUID) -> DriverProfile | None:
        return await self.session.scalar(select(DriverProfile).where(DriverProfile.user_id == user_id))

    async def get_by_license_plate(self, license_plate: str) -> DriverProfile | None:
        return await self.session.scalar(
            select(DriverProfile).where(DriverProfile.license_plate == license_plate)
        )

    async def add_profile(self, profile: DriverProfile) -> DriverProfile:
        self.session.add(profile)
        await self.session.flush()
        return profile
