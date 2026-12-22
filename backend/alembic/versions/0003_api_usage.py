"""api usage tracking and controls

Revision ID: 0003
Revises: 0002
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: Union[str, None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "api_usage_days",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("provider", sa.String(60), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("requests", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tokens_in", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tokens_out", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("credits", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("errors", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rate_limited", sa.Integer(), nullable=False, server_default="0"),
        sa.UniqueConstraint("provider", "day", name="uq_api_usage_provider_day"),
    )
    op.create_index("ix_api_usage_days_provider", "api_usage_days", ["provider"])
    op.create_index("ix_api_usage_days_day", "api_usage_days", ["day"])
    op.create_table(
        "api_controls",
        sa.Column("provider", sa.String(60), primary_key=True),
        sa.Column("limit_unit", sa.String(20), nullable=False, server_default="requests"),
        sa.Column("limit_value", sa.Integer(), nullable=True),
        sa.Column("period", sa.String(10), nullable=False, server_default="month"),
        sa.Column("warn_pct", sa.Integer(), nullable=False, server_default="90"),
        sa.Column("auto_stop", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("limit_is_estimate", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("disabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("disabled_reason", sa.String(300), nullable=True),
        sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("api_controls")
    op.drop_index("ix_api_usage_days_day", table_name="api_usage_days")
    op.drop_index("ix_api_usage_days_provider", table_name="api_usage_days")
    op.drop_table("api_usage_days")