"""engine tables: runs, records, pairs, decisions, history, roster, token_idf

Until now namematch created its own tables on every connection, and Alembic
left them alone. On Postgres that leaves a fresh deployment depending on
whichever process connects first, so the migration job creates them up front.

The definitions are namematch.db.metadata itself rather than a copy, so the
two cannot drift. create_all skips tables that already exist, which makes this
a no-op on a SQLite file the engine has already opened.

Revision ID: c4e1f0a2d7b3
Revises: 9a8e29a91648
Create Date: 2026-11-18 10:00:00
"""
from __future__ import annotations

from alembic import op

from namematch import db as engine

revision = "c4e1f0a2d7b3"
down_revision = "9a8e29a91648"
branch_labels = None
depends_on = None


def upgrade() -> None:
    engine.ensure_schema(op.get_bind())


def downgrade() -> None:
    # Drops every run, record, pair and outcome. There is no partial undo.
    engine.metadata.drop_all(op.get_bind(), checkfirst=True)
