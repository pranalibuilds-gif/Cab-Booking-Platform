"""Store Stripe webhook event IDs and route geometry."""

from alembic import op
import sqlalchemy as sa

revision = "0003_webhook_events"
down_revision = "0002_auth_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "webhook_events",
        sa.Column("event_id", sa.String(length=255), primary_key=True, nullable=False),
        sa.Column("event_type", sa.String(length=255), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.add_column("rides", sa.Column("route_geometry", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("rides", "route_geometry")
    op.drop_table("webhook_events")
