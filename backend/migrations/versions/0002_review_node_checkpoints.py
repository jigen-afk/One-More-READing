"""Add reference-only checkpoints for read-only review nodes."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "review_checkpoints",
        sa.Column("run_id", sa.String(32), sa.ForeignKey("agent_runs.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("state", sa.JSON(), nullable=False),
        if_not_exists=True,
    )


def downgrade():
    op.drop_table("review_checkpoints")
