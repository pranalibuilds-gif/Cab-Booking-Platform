import uuid
from datetime import datetime

from geoalchemy2 import Geometry
from sqlalchemy import DateTime, ForeignKey, Index, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class RideLocationSnapshot(Base):
    __tablename__ = "ride_location_snapshots"
    __table_args__ = (
        Index("idx_ride_location_snapshots_location", "location", postgresql_using="gist"),
        Index("ix_ride_location_snapshots_ride_id", "ride_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    ride_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("rides.id", ondelete="CASCADE"), nullable=False
    )
    location = mapped_column(Geometry("POINT", srid=4326, spatial_index=False), nullable=False)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
