"""Add hourly rates to admin-managed open times."""

from alembic import op
import sqlalchemy as sa


revision = "006_open_time_rates"
down_revision = ("005_contract_schedule", "005_spotlight_sort_order")
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("open_times", sa.Column("rate", sa.Float(), nullable=False, server_default="54"))


def downgrade() -> None:
    op.drop_column("open_times", "rate")