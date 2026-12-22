from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from decimal import Decimal


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/cab_booking"
    redis_url: str = "redis://localhost:6379/0"
    jwt_secret_key: str = Field(default="replace-this-with-a-secret-at-least-32-characters", min_length=32)
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = Field(default=7, ge=1, le=90)
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    stripe_currency: str = Field(default="usd", min_length=3, max_length=3)
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    road_factor: float = Field(default=1.3, gt=0)
    avg_speed_kmh: float = Field(default=30.0, gt=0)
    osrm_url: str = ""
    offer_timeout_secs: int = Field(default=20, ge=1)
    base_fare: Decimal = Field(default=Decimal("2.50"), ge=0)
    per_km_rate: Decimal = Field(default=Decimal("1.25"), ge=0)
    per_minute_rate: Decimal = Field(default=Decimal("0.25"), ge=0)
    minimum_fare: Decimal = Field(default=Decimal("5.00"), ge=0)
    fare_currency: str = Field(default="usd", min_length=3, max_length=3)
    driver_heartbeat_ttl_seconds: int = Field(default=30, ge=1)
    driver_location_db_sync_seconds: int = Field(default=30, ge=1)


def get_settings() -> Settings:
    return Settings()

