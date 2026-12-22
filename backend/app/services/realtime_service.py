import json
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi.encoders import jsonable_encoder
from redis.asyncio import Redis

from app.core.config import get_settings

class RealtimePublisher:
    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    @staticmethod
    def user_channel(user_id: uuid.UUID | str) -> str:
        return f"ws:user:{user_id}"

    @staticmethod
    def ride_channel(ride_id: uuid.UUID | str) -> str:
        return f"ws:ride:{ride_id}"

    @staticmethod
    def make_event(event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
        return {
            "type": event_type,
            "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "event_id": str(uuid.uuid4()),
            "payload": payload,
        }

    async def publish_to_user(
        self,
        user_id: uuid.UUID | str,
        event_type: str,
        payload: dict[str, Any],
    ) -> int:
        return await self.publish_event(
            (self.user_channel(user_id),),
            self.make_event(event_type, payload),
        )

    async def publish_to_ride(
        self,
        ride_id: uuid.UUID | str,
        event_type: str,
        payload: dict[str, Any],
    ) -> int:
        return await self.publish_event(
            (self.ride_channel(ride_id),),
            self.make_event(event_type, payload),
        )

    async def publish_ride_event(
        self,
        *,
        ride_id: uuid.UUID | str,
        rider_id: uuid.UUID | str,
        driver_id: uuid.UUID | str | None,
        event_type: str,
        payload: dict[str, Any],
    ) -> int:
        channels = [self.ride_channel(ride_id), self.user_channel(rider_id)]
        if driver_id is not None:
            channels.append(self.user_channel(driver_id))
        return await self.publish_event(channels, self.make_event(event_type, payload))

    async def publish_event(
        self,
        channels: tuple[str, ...] | list[str],
        event: dict[str, Any],
    ) -> int:
        serialized = json.dumps(jsonable_encoder(event), separators=(",", ":"))
        delivered = 0
        for channel in dict.fromkeys(channels):
            delivered += int(await self.redis.publish(channel, serialized))
        return delivered

    async def dispatch_ride_offers(
        self,
        *,
        ride_id: uuid.UUID,
        candidate_driver_ids: list[uuid.UUID],
        payload: dict[str, Any],
    ) -> None:
        timeout = get_settings().offer_timeout_secs
        await self.redis.set(
            f"ride:offer_deadline:{ride_id}",
            "1",
            ex=timeout,
        )
        if not candidate_driver_ids:
            return
        candidate_key = f"ride:candidates:{ride_id}"
        offered_key = f"ride:offered:{ride_id}"
        async with self.redis.pipeline(transaction=True) as pipeline:
            pipeline.sadd(candidate_key, *(str(driver_id) for driver_id in candidate_driver_ids))
            pipeline.expire(candidate_key, 3600)
            pipeline.sadd(offered_key, *(str(driver_id) for driver_id in candidate_driver_ids))
            pipeline.expire(offered_key, 3600)
            await pipeline.execute()
        for driver_id in candidate_driver_ids:
            await self.publish_to_user(driver_id, "ride.offer", payload)

    async def get_ride_offered_driver_ids(self, ride_id: uuid.UUID) -> set[uuid.UUID]:
        values = await self.redis.smembers(f"ride:offered:{ride_id}")
        return {uuid.UUID(value) for value in values}

    async def claim_ride_redispatch(self, ride_id: uuid.UUID) -> bool:
        deadline_key = f"ride:offer_deadline:{ride_id}"
        if await self.redis.exists(deadline_key):
            return False
        lock_key = f"ride:redispatch_lock:{ride_id}"
        timeout = get_settings().offer_timeout_secs
        return await self.redis.set(lock_key, "1", nx=True, ex=timeout + 1) is not None

    async def close_ride_offers(
        self,
        ride_id: uuid.UUID,
        accepted_driver_id: uuid.UUID | None,
    ) -> None:
        candidate_key = f"ride:candidates:{ride_id}"
        candidates = await self.redis.smembers(candidate_key)
        payload = {"ride_id": str(ride_id)}
        for candidate_id in candidates:
            if accepted_driver_id is None or candidate_id != str(accepted_driver_id):
                await self.publish_to_user(candidate_id, "ride.offer_closed", payload)
        await self.redis.delete(candidate_key, f"ride:offer_deadline:{ride_id}")
