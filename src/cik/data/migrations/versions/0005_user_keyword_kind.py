"""user_keyword per kind: one word can mean an expense and an income category

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-08 10:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("user_keyword", sa.Column("kind", sa.Text(), nullable=True))
    op.execute("UPDATE user_keyword k SET kind = c.kind FROM category c WHERE c.id = k.category_id")
    op.alter_column("user_keyword", "kind", nullable=False)
    op.create_check_constraint("kind", "user_keyword", "kind IN ('expense', 'income')")
    op.drop_constraint("user_keyword_pkey", "user_keyword")
    op.create_primary_key("user_keyword_pkey", "user_keyword", ["user_id", "kind", "word"])


def downgrade() -> None:
    """Keeps the newest row per word."""
    op.execute(
        "DELETE FROM user_keyword k USING user_keyword n "
        "WHERE k.user_id = n.user_id AND k.word = n.word AND k.kind <> n.kind "
        "AND (k.updated_at, k.kind) < (n.updated_at, n.kind)"
    )
    op.drop_constraint("user_keyword_pkey", "user_keyword")
    op.create_primary_key("user_keyword_pkey", "user_keyword", ["user_id", "word"])
    op.drop_constraint("kind", "user_keyword")
    op.drop_column("user_keyword", "kind")
