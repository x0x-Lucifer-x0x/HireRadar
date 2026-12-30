"""verification findings and 'approve anyway'

Revision ID: 0005
Revises: 0004
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: Union[str, None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("email_verification_reports", sa.Column("findings", sa.JSON(), nullable=True))
    op.add_column("application_emails", sa.Column("manually_approved", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("application_emails", sa.Column("approved_codes", sa.JSON(), nullable=True))
    op.add_column("application_emails", sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("application_emails", "approved_at")
    op.drop_column("application_emails", "approved_codes")
    op.drop_column("application_emails", "manually_approved")
    op.drop_column("email_verification_reports", "findings")
