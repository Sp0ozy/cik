"""initial schema

Revision ID: 0001
Revises:
Create Date: 2026-12-07 17:59:34.707299
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "app_user",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("telegram_user_id", sa.BigInteger(), nullable=False),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("next_entry_no", sa.Integer(), server_default="1", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("telegram_user_id"),
    )
    op.create_table(
        "category",
        sa.Column("id", sa.SmallInteger(), autoincrement=False, nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("name_lv", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code"),
    )
    # closed list (K1 R-01); ids must match cik.categories.CATEGORY_IDS
    op.bulk_insert(
        sa.table("category", sa.column("id"), sa.column("code"), sa.column("name_lv")),
        [
            {"id": 1, "code": "partika", "name_lv": "Pārtika"},
            {"id": 2, "code": "kafija", "name_lv": "Kafija"},
            {"id": 3, "code": "transports", "name_lv": "Transports"},
            {"id": 4, "code": "izklaide", "name_lv": "Izklaide"},
            {"id": 5, "code": "majoklis", "name_lv": "Mājoklis"},
            {"id": 6, "code": "veseliba", "name_lv": "Veselība"},
            {"id": 7, "code": "cits", "name_lv": "Cits"},
        ],
    )
    op.create_table(
        "processed_update",
        sa.Column("update_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("update_id"),
    )
    op.create_table(
        "entry",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("entry_no", sa.Integer(), nullable=False),
        sa.Column("direction", sa.Text(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("currency", sa.CHAR(length=3), server_default="EUR", nullable=False),
        sa.Column("category_id", sa.SmallInteger(), nullable=True),
        sa.Column("source", sa.Text(), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_message_id", sa.BigInteger(), nullable=False),
        sa.Column("parsed_by", sa.Text(), server_default="parser", nullable=False),
        sa.CheckConstraint(
            "(direction = 'expense') = (category_id IS NOT NULL)", name="category_for_expense"
        ),
        sa.CheckConstraint("currency = 'EUR'", name="currency_eur"),
        sa.CheckConstraint("direction IN ('expense', 'income')", name="direction"),
        sa.CheckConstraint("parsed_by IN ('parser', 'model', 'user')", name="parsed_by"),
        sa.CheckConstraint("amount > 0 AND amount <= 1000000", name="amount_range"),
        sa.CheckConstraint("char_length(source) <= 50", name="source_len"),
        sa.ForeignKeyConstraint(
            ["category_id"],
            ["category.id"],
        ),
        sa.ForeignKeyConstraint(["user_id"], ["app_user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "entry_no"),
        sa.UniqueConstraint("user_id", "source_message_id"),
    )
    op.create_index("ix_entry_user_occurred", "entry", ["user_id", "occurred_at"], unique=False)
    op.create_table(
        "entry_change",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("entry_no", sa.Integer(), nullable=False),
        sa.Column("change_type", sa.Text(), nullable=False),
        sa.Column("old_values", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("new_values", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "changed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("change_type IN ('edit', 'delete')", name="change_type"),
        sa.ForeignKeyConstraint(["user_id"], ["app_user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "spending_limit",
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("currency", sa.CHAR(length=3), server_default="EUR", nullable=False),
        sa.Column("warned_80_month", sa.Date(), nullable=True),
        sa.Column("warned_over_month", sa.Date(), nullable=True),
        sa.CheckConstraint("currency = 'EUR'", name="currency_eur"),
        sa.CheckConstraint("amount > 0 AND amount <= 1000000", name="amount_range"),
        sa.ForeignKeyConstraint(["user_id"], ["app_user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id"),
    )


def downgrade() -> None:
    op.drop_table("spending_limit")
    op.drop_table("entry_change")
    op.drop_index("ix_entry_user_occurred", table_name="entry")
    op.drop_table("entry")
    op.drop_table("processed_update")
    op.drop_table("category")
    op.drop_table("app_user")
