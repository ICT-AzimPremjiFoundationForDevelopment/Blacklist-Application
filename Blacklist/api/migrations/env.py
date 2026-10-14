"""Alembic environment.

Two things worth knowing here:

1. The URL comes from api.config, not alembic.ini, so there is one place that
   decides which database is in play.

2. `include_object` restricts autogenerate to the tables in api/models.py.
   The engine's tables (runs, records, pairs, decisions, token_idf) are
   created by namematch.db.connect() on every connection and are not
   Alembic's to manage -- without this filter, autogenerate would see them as
   unexpected and write a migration that drops them.
"""

from __future__ import annotations

from alembic import context
from sqlalchemy import engine_from_config, pool

from api.config import settings
from api.models import Base

config = context.config
target_metadata = Base.metadata

API_TABLES = set(Base.metadata.tables)
# Alembic's own bookkeeping table.
API_TABLES.add("alembic_version")


def include_object(obj, name, type_, reflected, compare_to):
    if type_ == "table":
        return name in API_TABLES
    return True


def run_migrations_offline() -> None:
    context.configure(
        url=settings().db_url,
        target_metadata=target_metadata,
        literal_binds=True,
        include_object=include_object,
        # SQLite cannot ALTER most things in place; batch mode rewrites the
        # table instead, which is the only way these migrations work there.
        render_as_batch=True,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = settings().db_url
    connectable = engine_from_config(section, prefix="sqlalchemy.", poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_object=include_object,
            render_as_batch=True,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
