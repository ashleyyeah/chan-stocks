"""SQLAlchemy 2.0 ORM models for the multi-tenant Chan-Stocks application database.

Design notes:
- Portable across PostgreSQL (production / Docker) and SQLite (local dev & tests):
  * UUID primary keys are ``String(36)`` with a Python-side default, not DB-specific types.
  * JSON columns use ``JSONBVariant`` (JSON on SQLite, native JSONB on PostgreSQL).
  * All timestamps use ``DateTime(timezone=True)`` (TIMESTAMPTZ on PostgreSQL) and
    default to UTC via ``datetime.now(timezone.utc)``.
- Every domain table except ``users`` is strictly scoped by ``user_id`` with a
  foreign key to ``users.id``; most use ``ON DELETE CASCADE``.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# Native JSONB on PostgreSQL, portable JSON elsewhere (SQLite, etc).
JSONBVariant = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> datetime:
    """Timezone-aware UTC now — the default for every timestamp column."""
    return datetime.now(timezone.utc)


def _new_uuid() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    """Declarative base shared by every ORM model and the Alembic autogenerate context."""


class User(Base):
    """An application account. Email is always stored lowercased."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    password_hash: Mapped[str | None] = mapped_column(Text, nullable=True)  # null for Google-only accounts
    google_sub: Mapped[str | None] = mapped_column(String(255), unique=True, index=True, nullable=True)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="member")  # "admin" | "member"
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class UserSession(Base):
    """A server-side login session. Only the SHA-256 hash of the cookie token is stored."""

    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    user_agent: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class InviteCode(Base):
    """A single- or multi-use invite code for self-registration."""

    __tablename__ = "invite_codes"

    code: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_by_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    max_uses: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    uses_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class UserSettings(Base):
    """Per-user portfolio/indicator preferences. One row per user (PK is the user id)."""

    __tablename__ = "user_settings"

    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    strategy_mode: Mapped[str] = mapped_column(String(20), nullable=False, default="strategy_b")
    max_individual_stock_pct: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    strict_weekly_sell3_filter: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    overlap_tolerance_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.01)
    divergence_area_threshold: Mapped[float] = mapped_column(Float, nullable=False, default=0.95)
    allow_reclaim_buy2: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    theme: Mapped[str] = mapped_column(String(16), nullable=False, default="light")
    indicator_settings: Mapped[dict] = mapped_column(JSONBVariant, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class UserChartList(Base):
    """A named collection of symbols per user (StockCharts-style ChartList).

    ``UNIQUE(user_id, name)`` lets different users own identically named lists
    while preventing duplicates within one user.
    """

    __tablename__ = "user_chartlists"
    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_user_chartlists_user_name"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    symbols: Mapped[list] = mapped_column(JSONBVariant, nullable=False, default=list)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class UserReport(Base):
    """A generated Morning Report snapshot stored per user."""

    __tablename__ = "user_reports"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    report_date: Mapped[str] = mapped_column(String(10), index=True, nullable=False)  # "YYYY-MM-DD"
    chartlist_name: Mapped[str] = mapped_column(String(120), nullable=False, default="Default Watchlist")
    provider_used: Mapped[str] = mapped_column(String(40), nullable=False, default="template")
    markdown: Mapped[str] = mapped_column(Text, nullable=False)
    html: Mapped[str] = mapped_column(Text, nullable=False, default="")
    payload: Mapped[dict] = mapped_column(JSONBVariant, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class EmailSubscription(Base):
    """Per-user scheduled email delivery of a Morning Report for one ChartList."""

    __tablename__ = "email_subscriptions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    chartlist_name: Mapped[str] = mapped_column(String(120), nullable=False, default="Default Watchlist")
    recipient_email: Mapped[str] = mapped_column(String(255), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    llm_mode: Mapped[str] = mapped_column(String(20), nullable=False, default="template")
    schedule_time: Mapped[str] = mapped_column(String(16), nullable=False, default="07:00")  # ET weekday
    unsubscribe_token: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class UserEncryptedVault(Base):
    """Zero-knowledge client-side encrypted vault blob (Chunk 21).

    The server only ever stores opaque base64 metadata + ciphertext produced
    by the browser's Web Crypto API (PBKDF2-SHA256 → AES-256-GCM). No plaintext,
    passphrase, or key material is ever persisted here. One row per user.
    """

    __tablename__ = "user_encrypted_vaults"

    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    kdf_iterations: Mapped[int] = mapped_column(Integer, nullable=False, default=600000)
    salt_b64: Mapped[str] = mapped_column(String(128), nullable=False)
    iv_b64: Mapped[str] = mapped_column(String(64), nullable=False)
    ciphertext_b64: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)