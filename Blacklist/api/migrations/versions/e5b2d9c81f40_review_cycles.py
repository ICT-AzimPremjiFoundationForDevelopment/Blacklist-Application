"""review_cycles, and run_files.cycle_id: the Admission Team's fresh start

Existing runs get a null cycle_id: they belong to the implicit first cycle,
which stays current until someone starts a new one.

Revision ID: e5b2d9c81f40
Revises: c4e1f0a2d7b3
Create Date: 2026-11-20 10:00:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "e5b2d9c81f40"
down_revision = "c4e1f0a2d7b3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "review_cycles",
        sa.Column("cycle_id", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_by", sa.String(length=128), nullable=False),
        sa.Column("started_by_email", sa.String(length=320), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("history_floor", sa.Integer(), nullable=False, server_default="0"),
        sa.PrimaryKeyConstraint("cycle_id"),
    )
    with op.batch_alter_table("run_files", schema=None) as batch_op:
        batch_op.add_column(sa.Column("cycle_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_run_files_cycle_id", "review_cycles", ["cycle_id"], ["cycle_id"]
        )
        batch_op.create_index("ix_run_files_cycle", ["cycle_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("run_files", schema=None) as batch_op:
        batch_op.drop_index("ix_run_files_cycle")
        batch_op.drop_constraint("fk_run_files_cycle_id", type_="foreignkey")
        batch_op.drop_column("cycle_id")
    op.drop_table("review_cycles")
