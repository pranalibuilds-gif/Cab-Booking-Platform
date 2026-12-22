"""Track payment capture failures separately from authorization failures."""

from alembic import op

revision = "0004_capture_failed_status"
down_revision = "0003_webhook_events"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TYPE payment_status ADD VALUE IF NOT EXISTS 'CAPTURE_FAILED'")


def downgrade() -> None:
    op.execute("UPDATE payments SET status = 'FAILED' WHERE status = 'CAPTURE_FAILED'")
    op.execute("ALTER TYPE payment_status RENAME TO payment_status_old")
    op.execute(
        "CREATE TYPE payment_status AS ENUM "
        "('REQUIRES_CONFIRMATION', 'AUTHORIZED', 'CAPTURED', 'CANCELLED', 'FAILED')"
    )
    op.execute(
        "ALTER TABLE payments ALTER COLUMN status TYPE payment_status "
        "USING status::text::payment_status"
    )
    op.execute("DROP TYPE payment_status_old")
