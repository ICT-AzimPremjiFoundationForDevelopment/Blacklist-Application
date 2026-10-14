"""sessions.available_roles: directory entitlement, separate from the acting role

Revision ID: 9a8e29a91648
Revises: b991330916fa
Create Date: 2026-10-05 09:53:00.398149
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = '9a8e29a91648'
down_revision = 'b991330916fa'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # server_default is required, not cosmetic: a NOT NULL column cannot be
    # added to a table that already holds sessions without one.
    with op.batch_alter_table("sessions", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "available_roles",
                sa.String(length=256),
                nullable=False,
                server_default="",
            )
        )

    # Sessions issued before this rule existed carry every role the user held
    # in `roles`. That set is exactly their entitlement, so it is also their
    # available_roles. Without this backfill a live multi-role session would
    # have an empty entitlement and could not select any role -- it would be
    # permanently inert rather than merely needing a choice.
    op.execute("UPDATE sessions SET available_roles = roles WHERE available_roles = ''")


def downgrade() -> None:
    with op.batch_alter_table("sessions", schema=None) as batch_op:
        batch_op.drop_column("available_roles")
