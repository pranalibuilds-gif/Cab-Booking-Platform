import enum
import uuid
from datetime import datetime
from decimal import Decimal

from geoalchemy2 import Geometry
from sqlalchemy import DateTime, Enum, Float, ForeignKey, Index, JSON, Numeric, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class RideStatus(str, enum.Enum):
    PENDING_PAYMENT = "PENDING_PAYMENT"
    REQUESTED = "REQUESTED"
    ACCEPTED = "ACCEPTED"
    DRIVER_ARRIVED = "DRIVER_ARRIVED"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class CancellationActor(str, enum.Enum):
    RIDER = "RIDER"
    DRIVER = "DRIVER"
    SYSTEM = "SYSTEM"


class Ride(Base):
    __tablename__ = "rides"
    __table_args__ = (
        Index("idx_rides_pickup_location", "pickup_location", postgresql_using="gist"),
        Index("idx_rides_dropoff_location", "dropoff_location", postgresql_using="gist"),
        Index("ix_rides_rider_id", "rider_id"),
        Index("ix_rides_driver_id", "driver_id"),
        Index("ix_rides_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    rider_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    driver_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    pickup_location = mapped_column(Geometry("POINT", srid=4326, spatial_index=False), nullable=False)
    pickup_address: Mapped[str] = mapped_column(String(500), nullable=False)
    dropoff_location = mapped_column(Geometry("POINT", srid=4326, spatial_index=False), nullable=False)
    dropoff_address: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[RideStatus] = mapped_column(Enum(RideStatus, name="ride_status"), nullable=False)
    estimated_distance_km: Mapped[float] = mapped_column(Float, nullable=False)
    estimated_duration_mins: Mapped[float] = mapped_column(Float, nullable=False)
    estimated_fare: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    final_fare: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    route_geometry: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    cancelled_by: Mapped[CancellationActor | None] = mapped_column(
        Enum(CancellationActor, name="cancellation_actor"), nullable=True
    )
    cancellation_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    arrived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
