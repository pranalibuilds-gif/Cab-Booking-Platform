import uuid
from dataclasses import dataclass

from redis.asyncio import Redis

from app.core.config import get_settings

DRIVER_LOCATIONS_KEY = "drivers:locations"
DRIVERS_AVAILABLE_KEY = "drivers:available"
DRIVERS_BUSY_KEY = "drivers:busy"


class DriverNotOnlineError(ValueError):
    pass


@dataclass(frozen=True)
class NearbyDriverLocation:
    driver_id: uuid.UUID
    distance_km: float
    lat: float
    lng: float


class GeoRepository:
    def __init__(self, redis: Redis) -> None:
        self.redis = redis
        self.settings = get_settings()

    @staticmethod
    def heartbeat_key(driver_id: uuid.UUID) -> str:
        return f"driver:heartbeat:{driver_id}"

    @staticmethod
    def last_db_sync_key(driver_id: uuid.UUID) -> str:
        return f"driver:last_db_sync:{driver_id}"

    async def set_driver_online(
        self,
        driver_id: uuid.UUID,
        lat: float | None = None,
        lng: float | None = None,
    ) -> None:
        driver_key = str(driver_id)
        async with self.redis.pipeline(transaction=True) as pipeline:
            if lat is not None and lng is not None:
                pipeline.geoadd(DRIVER_LOCATIONS_KEY, [lng, lat, driver_key])
            pipeline.srem(DRIVERS_BUSY_KEY, driver_key)
            pipeline.sadd(DRIVERS_AVAILABLE_KEY, driver_key)
            pipeline.set(
                self.heartbeat_key(driver_id),
                "1",
                ex=self.settings.driver_heartbeat_ttl_seconds,
            )
            pipeline.delete(self.last_db_sync_key(driver_id))
            await pipeline.execute()

    async def set_driver_offline(self, driver_id: uuid.UUID) -> None:
        driver_key = str(driver_id)
        async with self.redis.pipeline(transaction=True) as pipeline:
            pipeline.zrem(DRIVER_LOCATIONS_KEY, driver_key)
            pipeline.srem(DRIVERS_AVAILABLE_KEY, driver_key)
            pipeline.srem(DRIVERS_BUSY_KEY, driver_key)
            pipeline.delete(
                self.heartbeat_key(driver_id),
                self.last_db_sync_key(driver_id),
            )
            await pipeline.execute()

    async def is_driver_available(self, driver_id: uuid.UUID) -> bool:
        driver_key = str(driver_id)
        if not await self.redis.sismember(DRIVERS_AVAILABLE_KEY, driver_key):
            return False
        if await self.redis.exists(self.heartbeat_key(driver_id)):
            return True
        async with self.redis.pipeline(transaction=True) as pipeline:
            pipeline.zrem(DRIVER_LOCATIONS_KEY, driver_key)
            pipeline.srem(DRIVERS_AVAILABLE_KEY, driver_key)
            await pipeline.execute()
        return False

    async def set_driver_busy(self, driver_id: uuid.UUID) -> None:
        driver_key = str(driver_id)
        async with self.redis.pipeline(transaction=True) as pipeline:
            pipeline.srem(DRIVERS_AVAILABLE_KEY, driver_key)
            pipeline.sadd(DRIVERS_BUSY_KEY, driver_key)
            await pipeline.execute()

    async def restore_driver_available_if_online(self, driver_id: uuid.UUID) -> bool:
        driver_key = str(driver_id)
        has_heartbeat = bool(await self.redis.exists(self.heartbeat_key(driver_id)))
        async with self.redis.pipeline(transaction=True) as pipeline:
            pipeline.srem(DRIVERS_BUSY_KEY, driver_key)
            if has_heartbeat:
                pipeline.sadd(DRIVERS_AVAILABLE_KEY, driver_key)
            await pipeline.execute()
        return has_heartbeat

    async def update_driver_location(self, driver_id: uuid.UUID, lat: float, lng: float) -> None:
        driver_key = str(driver_id)
        await self.redis.eval(
            """
            redis.call('GEOADD', KEYS[1], ARGV[1], ARGV[2], ARGV[3])
            redis.call('SET', KEYS[2], '1', 'EX', ARGV[4])
            if redis.call('SISMEMBER', KEYS[3], ARGV[3]) == 0 then
                redis.call('SADD', KEYS[4], ARGV[3])
            end
            return 1
            """,
            4,
            DRIVER_LOCATIONS_KEY,
            self.heartbeat_key(driver_id),
            DRIVERS_BUSY_KEY,
            DRIVERS_AVAILABLE_KEY,
            lng,
            lat,
            driver_key,
            self.settings.driver_heartbeat_ttl_seconds,
        )

    async def get_driver_location(self, driver_id: uuid.UUID) -> tuple[float, float] | None:
        locations = await self.redis.geopos(DRIVER_LOCATIONS_KEY, str(driver_id))
        if not locations or locations[0] is None:
            return None
        longitude, latitude = locations[0]
        return float(latitude), float(longitude)

    async def acquire_location_db_sync(self, driver_id: uuid.UUID) -> bool:
        result = await self.redis.set(
            self.last_db_sync_key(driver_id),
            "1",
            ex=self.settings.driver_location_db_sync_seconds,
            nx=True,
        )
        return result is not None

    async def release_location_db_sync(self, driver_id: uuid.UUID) -> None:
        await self.redis.delete(self.last_db_sync_key(driver_id))

    async def find_nearby_available_drivers(
        self,
        lat: float,
        lng: float,
        radius_km: float = 5.0,
        limit: int = 10,
        excluded_driver_ids: set[uuid.UUID] | None = None,
    ) -> list[NearbyDriverLocation]:
        if radius_km <= 0 or limit <= 0:
            return []

        nearby = await self.redis.geosearch(
            DRIVER_LOCATIONS_KEY,
            longitude=lng,
            latitude=lat,
            radius=radius_km,
            unit="km",
            sort="ASC",
            withdist=True,
            withcoord=True,
        )
        if not nearby:
            return []

        driver_ids = [str(item[0]) for item in nearby]
        available_results = await self.redis.smismember(DRIVERS_AVAILABLE_KEY, driver_ids)
        heartbeats = await self.redis.mget([self.heartbeat_key(uuid.UUID(driver_id)) for driver_id in driver_ids])

        results: list[NearbyDriverLocation] = []
        stale_ids: list[str] = []
        for item, is_available, heartbeat in zip(nearby, available_results, heartbeats, strict=True):
            driver_id_text, distance_km, (driver_lng, driver_lat) = item
            driver_id = str(driver_id_text)
            parsed_driver_id = uuid.UUID(driver_id)
            if heartbeat is None:
                stale_ids.append(driver_id)
                continue
            if not is_available:
                continue
            if excluded_driver_ids and parsed_driver_id in excluded_driver_ids:
                continue
            if len(results) < limit:
                results.append(
                    NearbyDriverLocation(
                        driver_id=parsed_driver_id,
                        distance_km=float(distance_km),
                        lat=float(driver_lat),
                        lng=float(driver_lng),
                    )
                )

        if stale_ids:
            async with self.redis.pipeline(transaction=True) as pipeline:
                pipeline.zrem(DRIVER_LOCATIONS_KEY, *stale_ids)
                pipeline.srem(DRIVERS_AVAILABLE_KEY, *stale_ids)
                await pipeline.execute()
        return results
