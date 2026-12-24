"""indexes for the application list and counts

Revision ID: 0004
Revises: 0003
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0004"
down_revision: Union[str, None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # counts and list filters: WHERE method = ? AND status IN (...)
    op.create_index("ix_application_method_status", "applications", ["method", "status"])


def downgrade() -> None:
    op.drop_index("ix_application_method_status", table_name="applications")
