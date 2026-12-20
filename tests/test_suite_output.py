"""Guarded database diagnostics must not print resolved connection secrets."""
import importlib.util
from pathlib import Path


def test_test_runner_redacts_connection_and_encoded_password_diagnostics():
    path = Path(__file__).resolve().parents[1] / 'scripts/test_suite.py'
    spec = importlib.util.spec_from_file_location('guarded_mores_suite', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    dsn = 'user=fixture password=synthetic-password dbname=mores_test'
    redact = module.redactor(dsn)
    assert redact('dsn=' + repr(dsn)) == "dsn='[redacted connection]'"
    assert redact('password=synthetic-password') == 'password=[redacted password]'
    assert redact('1100 passed in 200s') == '1100 passed in 200s'


def test_database_runner_routes_ordinary_reads_to_the_guarded_disposable_database(monkeypatch):
    from unittest.mock import MagicMock
    from scripts import test_suite

    production = 'host=production.invalid dbname=mores'
    target = 'host=127.0.0.1 dbname=mores_test'
    monkeypatch.setenv('MORES_DATABASE_URL', production)
    monkeypatch.setenv('MORES_TEST_DATABASE_URL', target)
    monkeypatch.setattr(test_suite.sys, 'argv', ['test_suite.py', '--database', '-q'])
    connection = MagicMock()
    cursor = connection.__enter__.return_value.cursor.return_value.__enter__.return_value
    cursor.fetchone.side_effect = [(True,), (0,)]
    connect = MagicMock(return_value=connection)
    monkeypatch.setattr(test_suite.psycopg, 'connect', connect)
    child = {}
    def launch(command, environment, *redacted_connections):
        child.update(environment)
        return 0
    monkeypatch.setattr(test_suite, 'database_tests', launch)
    assert test_suite.main() == 0
    connect.assert_called_once_with(target, autocommit=True)
    assert child['MORES_DATABASE_URL'] == child['MORES_TEST_DATABASE_URL'] == target
    assert test_suite.os.environ['MORES_DATABASE_URL'] == production
