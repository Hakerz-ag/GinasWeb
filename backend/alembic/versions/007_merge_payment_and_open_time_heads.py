"""Merge the payment-config and open-time-rate migration branches."""

revision = "007_merge_payment_open_time_heads"
down_revision = ("003_payment_config", "006_open_time_rates")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
