import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

VehicleDetail = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
VehicleColor = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
LicensePlate = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]


class DriverProfileCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vehicle_make: VehicleDetail
    vehicle_model: VehicleDetail
    vehicle_color: VehicleColor
    license_plate: LicensePlate


class DriverProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vehicle_make: VehicleDetail | None = None
    vehicle_model: VehicleDetail | None = None
    vehicle_color: VehicleColor | None = None
    license_plate: LicensePlate | None = None

    @model_validator(mode="after")
    def require_update_fields(self) -> "DriverProfileUpdate":
        if not self.model_fields_set:
            raise ValueError("At least one vehicle field must be provided")
        if any(getattr(self, field_name) is None for field_name in self.model_fields_set):
            raise ValueError("Vehicle fields cannot be null")
        return self


class DriverProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    vehicle_make: str
    vehicle_model: str
    vehicle_color: str
    license_plate: str
    is_verified: bool
    is_online: bool
    updated_at: datetime
