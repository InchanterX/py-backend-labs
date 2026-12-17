"""Persist permanently rejected commands without retrying forever."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("outbox", sa.Column(
        "stopped_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        "ck_outbox_terminal", "outbox", "published_at IS NULL OR stopped_at IS NULL"
    )
    op.drop_index("ix_outbox_due", table_name="outbox")
    op.create_index(
        "ix_outbox_due",
        "outbox",
        ["next_attempt_at", "created_at"],
        postgresql_where=sa.text(
            "published_at IS NULL AND stopped_at IS NULL"),
    )


def downgrade():
    op.drop_index("ix_outbox_due", table_name="outbox")
    op.create_index(
        "ix_outbox_due",
        "outbox",
        ["next_attempt_at", "created_at"],
        postgresql_where=sa.text("published_at IS NULL"),
    )
    op.drop_constraint("ck_outbox_terminal", "outbox", type_="check")
    op.drop_column("outbox", "stopped_at")
