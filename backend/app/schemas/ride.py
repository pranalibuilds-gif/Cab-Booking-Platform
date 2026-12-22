import math
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.config import get_settings
from app.schemas.geo import CoordinatePoint
from app.utils.geo import haversine_km
from datetime import datetime
from decimal import Decimal
from uuid import UUID


class RideCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pickup: CoordinatePoint
    pickup_address: str = Field(min_length=1, max_length=500)
    dropoff: CoordinatePoint
    dropoff_address: str = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def reject_zero_distance(self) -> "RideCreateRequest":
        distance = haversine_km(
            self.pickup.lat,
            self.pickup.lng,
            self.dropoff.lat,
            self.dropoff.lng,
        )
        if not math.isfinite(distance) or distance <= 1e-9:
            raise ValueError("Pickup and dropoff must be different locations")
        return self


class RideCancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=255)


class RideResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    rider_id: UUID
    driver_id: UUID | None
    pickup_lat: float
    pickup_lng: float
    pickup_address: str
    dropoff_lat: float
    dropoff_lng: float
    dropoff_address: str
    status: str
    estimated_distance_km: float
    estimated_duration_mins: float
    estimated_fare: Decimal
    final_fare: Decimal | None
    route_geometry: dict[str, object] | None = None
    payment_status: str | None = None
    cancelled_by: str | None
    cancellation_reason: str | None
    requested_at: datetime
    accepted_at: datetime | None
    arrived_at: datetime | None
    started_at: datetime | None
    completed_at: datetime | None
    cancelled_at: datetime | None


class RideBookingResponse(RideResponse):
    payment_intent_id: str
    client_secret: str
    payment_status: str


class PaymentSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    ride_id: UUID
    amount: Decimal
    currency: str
    status: str
    created_at: datetime
    updated_at: datetime


class RideEstimateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pickup: CoordinatePoint
    dropoff: CoordinatePoint

    @model_validator(mode="after")
    def reject_zero_distance(self) -> "RideEstimateRequest":
        distance = haversine_km(
            self.pickup.lat,
            self.pickup.lng,
            self.dropoff.lat,
            self.dropoff.lng,
        )
        if not math.isfinite(distance) or distance <= 1e-9:
            raise ValueError("Pickup and dropoff must be different locations")
        return self


class RideEstimateResponse(BaseModel):
    estimated_distance_km: float
    estimated_duration_mins: float
    estimated_fare: Decimal
    currency: str
    route_geometry: dict[str, object]


class DriverLocationUpdateRequest(CoordinatePoint):
    pass


class DriverAvailabilityRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_online: bool
    lat: Annotated[float, Field(ge=-90, le=90, allow_inf_nan=False)] | None = None
    lng: Annotated[float, Field(ge=-180, le=180, allow_inf_nan=False)] | None = None

    @model_validator(mode="after")
    def require_coordinate_pair(self) -> "DriverAvailabilityRequest":
        if (self.lat is None) != (self.lng is None):
            raise ValueError("lat and lng must be supplied together")
        if not self.is_online and self.lat is not None:
            raise ValueError("Coordinates can only be supplied when going online")
        return self


class NearbyDriverResponse(BaseModel):
    driver_id: str
    distance_km: float
    lat: float
    lng: float
    vehicle_make: str
    vehicle_model: str
    vehicle_color: str
    license_plate: str
    rating_avg: float


class DriverLocationUpdateResponse(BaseModel):
    status: str
    persisted_to_database: bool
