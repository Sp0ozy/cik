"""model consent and daily call counter

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-07 20:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("app_user", sa.Column("model_consent", sa.Boolean(), nullable=True))
    op.add_column(
        "app_user", sa.Column("model_consent_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("app_user", sa.Column("model_calls_day", sa.Date(), nullable=True))
    op.add_column(
        "app_user",
        sa.Column("model_calls_n", sa.SmallInteger(), server_default="0", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("app_user", "model_calls_n")
    op.drop_column("app_user", "model_calls_day")
    op.drop_column("app_user", "model_consent_at")
    op.drop_column("app_user", "model_consent")
