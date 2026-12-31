"""Zero-knowledge client-side encrypted vault blobs (Chunk 21).

The server stores ONLY opaque base64 metadata + ciphertext produced entirely in
the browser (PBKDF2-SHA256 → AES-256-GCM). One row per user, cascading on user
deletion. Portable across PostgreSQL and SQLite like the rest of the schema.

Revision ID: 0002_encrypted_vault
Revises: 0001_initial_multi_tenant
Create Date: 2026-01-02
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0002_encrypted_vault"
down_revision = "0001_initial_multi_tenant"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # --------------------------------------------- user_encrypted_vaults
    op.create_table(
        "user_encrypted_vaults",
        sa.Column(
            "user_id",
            sa.String(length=36),
            primary_key=True,
        ),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("kdf_iterations", sa.Integer(), nullable=False, server_default="600000"),
        sa.Column("salt_b64", sa.String(length=128), nullable=False),
        sa.Column("iv_b64", sa.String(length=64), nullable=False),
        sa.Column("ciphertext_b64", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    )


def downgrade() -> None:
    op.drop_table("user_encrypted_vaults")