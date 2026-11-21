"""What can be checked about Postgres without a Postgres server.

The SQL the engine *builds* -- its tables and its upserts -- is compiled here
for the Postgres dialect, which catches anything SQLite accepts and Postgres
would not. Hand-written text() queries cannot be checked this way; those are
covered by running the whole suite with NAMEMATCH_TEST_DATABASE_URL set (see
conftest.py).
"""

from __future__ import annotations

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

from namematch import db as engine

PG = postgresql.dialect()


@pytest.mark.parametrize("name", engine.ENGINE_TABLES)
def test_every_engine_table_compiles_for_postgres(name):
    table = engine.metadata.tables[name]
    ddl = str(CreateTable(table).compile(dialect=PG))
    assert f"CREATE TABLE {name}" in ddl
    # Postgres has no AUTOINCREMENT keyword; ids come from SERIAL/identity.
    assert "AUTOINCREMENT" not in ddl
    for index in table.indexes:
        CreateIndex(index).compile(dialect=PG)


def test_ids_are_generated_by_postgres():
    ddl = str(CreateTable(engine.t_records).compile(dialect=PG))
    assert "record_id SERIAL" in ddl


class _Recorder:
    """A connection that records the statement instead of running it."""

    dialect = PG

    def __init__(self) -> None:
        self.statements = []

    def execute(self, statement, params=None):
        self.statements.append((statement, params))


@pytest.mark.parametrize(
    "table, keys, update, expect",
    [
        (engine.t_pairs, ("run_id", "new_record_id", "list_record_id"), True, "DO UPDATE SET"),
        (engine.t_token_idf, ("run_id", "field", "token"), True, "DO UPDATE SET"),
        (engine.t_run_roster, ("run_id", "source_key"), False, "DO NOTHING"),
    ],
)
def test_upserts_use_postgres_on_conflict(table, keys, update, expect):
    conn = _Recorder()
    # Every column but a generated id (pairs.pair_id).
    row = {c.name: 1 for c in table.columns if c.name in keys or not c.primary_key}
    engine._upsert(conn, table, [row], keys, update=update)
    statement, _ = conn.statements[0]
    sql = str(statement.compile(dialect=PG))
    assert f"ON CONFLICT ({', '.join(keys)}) {expect}" in sql
    if update:
        # The conflict keys and the generated id are never overwritten.
        set_clause = sql.split("DO UPDATE SET", 1)[1]
        for key in keys:
            assert f"{key} = excluded.{key}" not in set_clause


def test_postgres_upsert_keeps_the_last_of_a_repeated_key():
    """Postgres refuses ON CONFLICT DO UPDATE meeting one key twice in a
    statement; SQLite's INSERT OR REPLACE let the last win. _upsert keeps
    SQLite's behaviour by de-duplicating first."""
    conn = _Recorder()
    rows = [
        {"run_id": 1, "field": "name", "token": "ram", "doc_count": 1, "idf": 0.1},
        {"run_id": 1, "field": "name", "token": "ram", "doc_count": 2, "idf": 0.2},
        {"run_id": 1, "field": "name", "token": "sita", "doc_count": 3, "idf": 0.3},
    ]
    engine._upsert(conn, engine.t_token_idf, rows, ("run_id", "field", "token"), update=True)
    _, params = conn.statements[0]
    assert [(p["token"], p["doc_count"]) for p in params] == [("ram", 2), ("sita", 3)]


def test_a_database_url_is_used_as_given_and_a_path_becomes_sqlite(tmp_path):
    url = "postgresql+psycopg://user:pw@/namematch?host=/cloudsql/p:r:i"
    assert engine.url_for(url) == url
    assert engine.url_for(tmp_path / "m.db").startswith("sqlite+pysqlite:///")


def test_cli_db_argument_passes_a_url_through():
    from namematch import paths

    url = "postgresql+psycopg://localhost/namematch"
    assert paths.db_path(url) == url
