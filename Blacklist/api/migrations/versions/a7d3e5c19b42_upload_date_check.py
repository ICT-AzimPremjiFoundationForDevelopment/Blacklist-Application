"""uploaded_files: store the upload's date-of-birth check

A nullable JSON text column holding counts and Excel row numbers of date
cells the matcher cannot use (see api/uploads.py:check_dates). Files uploaded
before this have no report and show none.

Revision ID: a7d3e5c19b42
Revises: f3a8c1d27e90
Create Date: 2026-12-07 12:00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "a7d3e5c19b42"
down_revision = "f3a8c1d27e90"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("uploaded_files") as batch:
        batch.add_column(sa.Column("date_check_json", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("uploaded_files") as batch:
        batch.drop_column("date_check_json")
