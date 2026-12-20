"""migration discovery and naming. no database needed."""

from __future__ import annotations

import pytest
import re

from mores import db


def test_migrations_are_numbered_and_ordered():
    found = db.discover()
    assert found, "no migrations found"
    numbers = [m.number for m in found]
    assert numbers == sorted(numbers)
    assert len(set(numbers)) == len(numbers)


def test_every_migration_is_forward_only():
    """the house pattern has no down-migrations; nothing should look like one."""
    migrations = db.discover()
    assert migrations, "no migrations found — this test would prove nothing"
    for migration in migrations:
        assert "drop table" not in migration.sql.lower()
        assert "-- down" not in migration.sql.lower()


def _sql_identifiers(sql: str) -> set[str]:
    """Inspect schema names, excluding comments and stored text values."""
    tokens = re.findall(r"--[^\n]*|/\*[\s\S]*?\*/|'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|[a-z_][a-z0-9_$]*", sql, re.IGNORECASE)
    return {token[1:-1].replace('""', '"').lower() if token.startswith('"') else token.lower()
            for token in tokens if not token.startswith(("'", '--', '/*'))}


def _schema_identifiers() -> set[str]:
    return set().union(*(_sql_identifiers(migration.sql) for migration in db.discover()))


def test_schema_name_scan_distinguishes_identifiers_from_literal_substrings():
    assert 'reed' not in _sql_identifiers("create table events (kind text check (kind in ('breeding_selected'))); -- reed")
    assert 'reed' in _sql_identifiers('create table sample (reed integer)')
    assert 'reed' in _sql_identifiers('create table sample ("Reed" integer)')


def test_the_schema_never_names_a_trait_dimension():
    """a dimension must never become a column. this is the whole extensibility
    guarantee, expressed as a test against the sql itself."""
    from mores import config as config_mod

    cfg = config_mod.load("config/mores.toml")
    sql = _schema_identifiers()
    assert sql, "no schema sql to check"
    assert cfg.traits.dimensions, "no dimensions to look for"
    for dimension in cfg.traits.dimensions:
        assert dimension.values
        assert dimension.name not in sql, f"{dimension.name} appears in the schema"
        for value in dimension.values:
            assert value not in sql, f"trait value {value!r} appears in the schema"


def test_bad_migration_names_are_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "migrations_dir", lambda: tmp_path)
    (tmp_path / "1_bad.sql").write_text("select 1")
    with pytest.raises(db.DatabaseError, match="NNN_slug.sql"):
        db.discover()


def test_duplicate_migration_numbers_are_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "migrations_dir", lambda: tmp_path)
    (tmp_path / "001_one.sql").write_text("select 1")
    (tmp_path / "001_two.sql").write_text("select 1")
    with pytest.raises(db.DatabaseError, match="duplicate migration number"):
        db.discover()


def test_missing_dsn_says_what_to_do(monkeypatch):
    monkeypatch.delenv(db.DSN_ENV, raising=False)
    monkeypatch.setattr(db, "_from_dotenv", lambda key: None)
    with pytest.raises(db.DatabaseError, match=db.DSN_ENV):
        db.resolve_dsn(None)


def test_dotenv_is_read_when_the_environment_is_empty(monkeypatch, tmp_path):
    monkeypatch.delenv(db.DSN_ENV, raising=False)
    env = tmp_path / ".env"
    env.write_text(
        "# a comment\n"
        "\n"
        f'export {db.DSN_ENV}="postgresql://x:y@127.0.0.1:5432/z"\n'
        "OTHER=ignored\n"
    )
    monkeypatch.setattr(db, "_from_dotenv", lambda key: db._read_dotenv(env, key))
    assert db.resolve_dsn(None) == "postgresql://x:y@127.0.0.1:5432/z"


def test_the_environment_beats_dotenv(monkeypatch):
    monkeypatch.setenv(db.DSN_ENV, "postgresql://from-env/db")
    monkeypatch.setattr(db, "_from_dotenv", lambda key: "postgresql://from-file/db")
    assert db.resolve_dsn(None) == "postgresql://from-env/db"


def test_database_example_resolves_as_two_distinct_valid_connections():
    from pathlib import Path
    from psycopg.conninfo import conninfo_to_dict

    example = Path(__file__).resolve().parents[1] / '.env.example'
    connections = [conninfo_to_dict(db._read_dotenv(example, key))
                   for key in (db.DSN_ENV, 'MORES_TEST_DATABASE_URL')]
    assert [connection['dbname'] for connection in connections] == ['mores', 'mores_test']
    assert all(connection['host'] == '127.0.0.1' for connection in connections)
    assert all(connection['password'] == 'CHANGEME' for connection in connections)


@pytest.mark.parametrize('name', ['narrative-chronicle', 'settlement-story'])
def test_generic_narrative_query_cli_binds_optional_filters(monkeypatch, capsys, name):
    from types import SimpleNamespace
    from psycopg.adapt import Transformer
    from psycopg._queries import PostgresQuery
    from mores import cli, queries

    closed = []
    connection = SimpleNamespace(close=lambda: closed.append(True))
    monkeypatch.setattr(db, 'connect', lambda dsn: connection)
    def bind(actual, selected, params):
        assert actual is connection and selected == name
        PostgresQuery(Transformer()).convert(queries.load(selected), params)
        assert params['types'] is None
        return ['type'], [('settlement_founded',)]
    monkeypatch.setattr(queries, 'run', bind)
    assert cli.main(['query', name, '--dsn', 'synthetic', '--run-id', '1', '--settlement', '0']) == 0
    assert 'settlement_founded' in capsys.readouterr().out
    assert closed == [True]
