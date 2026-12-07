"""decisions: allow 'policy' (Proceed as per policy)

A third outcome beside Pass (not_match) and Fail (match): the applicant is the
classified entry, and the decision is taken outside the application. The
engine's verdict CHECK constraints are widened to accept it; a fresh database
gets the wider constraint from namematch.db directly.

Revision ID: f3a8c1d27e90
Revises: e5b2d9c81f40
Create Date: 2026-11-27 16:00:00
"""
from __future__ import annotations

from alembic import op

revision = "f3a8c1d27e90"
down_revision = "e5b2d9c81f40"
branch_labels = None
depends_on = None

_TABLES = (
    ("decisions", "ck_decisions_verdict"),
    ("decision_history", "ck_decision_history_verdict"),
)
_WITH = "verdict IN ('match', 'not_match', 'unsure', 'policy')"
_WITHOUT = "verdict IN ('match', 'not_match', 'unsure')"


def _set(condition: str) -> None:
    for table, name in _TABLES:
        # SQLite cannot alter a constraint: batch mode rebuilds the table.
        with op.batch_alter_table(table, recreate="always") as batch:
            batch.drop_constraint(name, type_="check")
            batch.create_check_constraint(name, condition)


def upgrade() -> None:
    _set(_WITH)


def downgrade() -> None:
    # Refused by the database while any 'policy' outcome exists, which is the
    # right answer: dropping the value would orphan those outcomes.
    _set(_WITHOUT)
