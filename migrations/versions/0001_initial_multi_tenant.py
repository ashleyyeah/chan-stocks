"""Initial multi-tenant schema: users, sessions, invites, settings, chartlists, reports, subscriptions.

Portable across PostgreSQL and SQLite: UUID keys are String(36), JSON columns use
JSONB on PostgreSQL / JSON elsewhere, timestamps are DateTime(timezone=True).

Revision ID: 0001_initial_multi_tenant
Revises:
Create Date: 2026-01-01
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0001_initial_multi_tenant"
down_revision = None
branch_labels = None
depends_on = None

# JSONB natively on PostgreSQL, plain JSON on SQLite.
JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    # ------------------------------------------------------------------ users
    op.create_table(
        "users",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=True),
        sa.Column("google_sub", sa.String(length=255), nullable=True),
        sa.Column("display_name", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("role", sa.String(length=20), nullable=False, server_default="member"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(op.f("ix_users_email"), "users", ["email"], unique=True)
    op.create_index(op.f("ix_users_google_sub"), "users", ["google_sub"], unique=True)

    # ------------------------------------------------------------- sessions
    op.create_table(
        "sessions",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "user_id",
            sa.String(length=36),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_agent", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(op.f("ix_sessions_token_hash"), "sessions", ["token_hash"], unique=True)
    op.create_index(op.f("ix_sessions_user_id"), "sessions", ["user_id"], unique=False)

    # --------------------------------------------------------- invite_codes
    op.create_table(
        "invite_codes",
        sa.Column("code", sa.String(length=64), primary_key=True),
        sa.Column(
            "created_by_user_id",
            sa.String(length=36),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("max_uses", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("uses_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    # ------------------------------------------------------- user_settings
    op.create_table(
        "user_settings",
        sa.Column(
            "user_id",
            sa.String(length=36),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("strategy_mode", sa.String(length=20), nullable=False, server_default="strategy_b"),
        sa.Column("max_individual_stock_pct", sa.Integer(), nullable=False, server_default="30"),
        sa.Column("strict_weekly_sell3_filter", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("overlap_tolerance_pct", sa.Float(), nullable=False, server_default="0.01"),
        sa.Column("divergence_area_threshold", sa.Float(), nullable=False, server_default="0.95"),
        sa.Column("allow_reclaim_buy2", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("theme", sa.String(length=16), nullable=False, server_default="light"),
        sa.Column("indicator_settings", JSON_TYPE, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    # ----------------------------------------------------- user_chartlists
    op.create_table(
        "user_chartlists",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "user_id",
            sa.String(length=36),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("symbols", JSON_TYPE, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "name", name="uq_user_chartlists_user_name"),
    )
    op.create_index(op.f("ix_user_chartlists_user_id"), "user_chartlists", ["user_id"], unique=False)

    # -------------------------------------------------------- user_reports
    op.create_table(
        "user_reports",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "user_id",
            sa.String(length=36),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("report_date", sa.String(length=10), nullable=False),
        sa.Column(
            "chartlist_name", sa.String(length=120), nullable=False, server_default="Default Watchlist"
        ),
        sa.Column("provider_used", sa.String(length=40), nullable=False, server_default="template"),
        sa.Column("markdown", sa.Text(), nullable=False),
        sa.Column("html", sa.Text(), nullable=False, server_default=""),
        sa.Column("payload", JSON_TYPE, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(op.f("ix_user_reports_user_id"), "user_reports", ["user_id"], unique=False)
    op.create_index(op.f("ix_user_reports_report_date"), "user_reports", ["report_date"], unique=False)

    # ------------------------------------------------- email_subscriptions
    op.create_table(
        "email_subscriptions",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "user_id",
            sa.String(length=36),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "chartlist_name", sa.String(length=120), nullable=False, server_default="Default Watchlist"
        ),
        sa.Column("recipient_email", sa.String(length=255), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("llm_mode", sa.String(length=20), nullable=False, server_default="template"),
        sa.Column("schedule_time", sa.String(length=16), nullable=False, server_default="07:00"),
        sa.Column("unsubscribe_token", sa.String(length=64), nullable=False),
        sa.Column("last_sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(op.f("ix_email_subscriptions_user_id"), "email_subscriptions", ["user_id"], unique=False)
    op.create_index(
        op.f("ix_email_subscriptions_unsubscribe_token"),
        "email_subscriptions",
        ["unsubscribe_token"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_table("email_subscriptions")
    op.drop_table("user_reports")
    op.drop_table("user_chartlists")
    op.drop_table("user_settings")
    op.drop_table("invite_codes")
    op.drop_table("sessions")
    op.drop_table("users")