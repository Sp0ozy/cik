from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

AMOUNT = Numeric(12, 2, asdecimal=True)
NOW = func.now()


class Base(DeclarativeBase):
    pass


class AppUser(Base):
    __tablename__ = "app_user"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    chat_id: Mapped[int] = mapped_column(BigInteger)
    next_entry_no: Mapped[int] = mapped_column(Integer, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)
    # DR-02: NULL means not asked yet
    model_consent: Mapped[bool | None] = mapped_column(Boolean)
    model_consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # R-05: calls made on model_calls_day (Riga date)
    model_calls_day: Mapped[date | None] = mapped_column(Date)
    model_calls_n: Mapped[int] = mapped_column(SmallInteger, server_default="0")


class Category(Base):
    """Built-in (user_id NULL, ASCII code) or a user's own (code NULL); names are unique per
    (user, kind) ignoring case (index category_name_key in migration 0004)."""

    __tablename__ = "category"
    __table_args__ = (
        UniqueConstraint("kind", "code"),
        CheckConstraint("kind IN ('expense', 'income')", name="kind"),
        CheckConstraint("(user_id IS NULL) = (code IS NOT NULL)", name="builtin_has_code"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str | None] = mapped_column(Text)
    name_lv: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))


class UserKeyword(Base):
    """A normalized word the user once filed under a category of a kind; it decides next time.
    kind is the category's kind, so one word can have an expense and an income category."""

    __tablename__ = "user_keyword"
    __table_args__ = (CheckConstraint("kind IN ('expense', 'income')", name="kind"),)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("app_user.id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    word: Mapped[str] = mapped_column(Text, primary_key=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("category.id", ondelete="CASCADE"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)


class Entry(Base):
    __tablename__ = "entry"
    __table_args__ = (
        UniqueConstraint("user_id", "entry_no"),
        UniqueConstraint("user_id", "source_message_id"),
        CheckConstraint("direction IN ('expense', 'income')", name="direction"),
        CheckConstraint("amount > 0 AND amount <= 1000000", name="amount_range"),
        CheckConstraint("currency = 'EUR'", name="currency_eur"),
        CheckConstraint("char_length(source) <= 50", name="source_len"),
        CheckConstraint("parsed_by IN ('parser', 'model', 'user')", name="parsed_by"),
        Index("ix_entry_user_occurred", "user_id", "occurred_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    entry_no: Mapped[int] = mapped_column(Integer)
    direction: Mapped[str] = mapped_column(Text)
    amount: Mapped[Decimal] = mapped_column(AMOUNT)
    currency: Mapped[str] = mapped_column(CHAR(3), server_default="EUR")
    category_id: Mapped[int] = mapped_column(ForeignKey("category.id"))
    source: Mapped[str | None] = mapped_column(Text)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_message_id: Mapped[int] = mapped_column(BigInteger)
    parsed_by: Mapped[str] = mapped_column(Text, server_default="parser")


class RawMessage(Base):
    """Original text, kept only when the parser found no category (FR-05); 30 days."""

    __tablename__ = "raw_message"

    entry_id: Mapped[int] = mapped_column(
        ForeignKey("entry.id", ondelete="CASCADE"), primary_key=True
    )
    text: Mapped[str] = mapped_column(Text)
    stored_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)


class EntryChange(Base):
    __tablename__ = "entry_change"
    __table_args__ = (CheckConstraint("change_type IN ('edit', 'delete')", name="change_type"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    # no FK: the change row outlives a deleted entry (K3, 2.1.)
    entry_no: Mapped[int] = mapped_column(Integer)
    change_type: Mapped[str] = mapped_column(Text)
    old_values: Mapped[dict[str, Any]] = mapped_column(JSONB)
    new_values: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)


class SpendingLimit(Base):
    __tablename__ = "spending_limit"
    __table_args__ = (
        CheckConstraint("amount > 0 AND amount <= 1000000", name="amount_range"),
        CheckConstraint("currency = 'EUR'", name="currency_eur"),
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey("app_user.id", ondelete="CASCADE"), primary_key=True
    )
    amount: Mapped[Decimal] = mapped_column(AMOUNT)
    currency: Mapped[str] = mapped_column(CHAR(3), server_default="EUR")
    warned_80_month: Mapped[date | None] = mapped_column(Date)
    warned_over_month: Mapped[date | None] = mapped_column(Date)


class ProcessedUpdate(Base):
    __tablename__ = "processed_update"

    update_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)
