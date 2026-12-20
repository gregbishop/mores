"""Run pytest, optionally against the declared disposable local database."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mores import db
import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo


def redactor(*connections):
    replacements = {}
    for connection in connections:
        replacements[connection] = '[redacted connection]'
        password = conninfo_to_dict(connection).get('password')
        if password:
            replacements[password] = '[redacted password]'
            replacements[quote(password, safe='')] = '[redacted password]'
    ordered = sorted(replacements, key=len, reverse=True)
    def redact(line):
        for value in ordered:
            line = line.replace(value, replacements[value])
        return line
    return redact


def database_tests(command, environment, *connections):
    # Pytest can render call arguments on failure. A DSN supplied to a test
    # must never escape into terminal output or a saved verification log.
    redact = redactor(*connections)
    with subprocess.Popen(command, env=environment, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, bufsize=1) as process:
        for line in process.stdout:
            print(redact(line), end='', flush=True)
        return process.wait()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", action="store_true")
    args, pytest_args = parser.parse_known_args()
    environment = os.environ.copy()
    if not args.database:
        environment.pop("MORES_TEST_DATABASE_URL", None)
        return subprocess.call([sys.executable, "-m", "pytest", *pytest_args], env=environment)
    production = db.resolve_dsn()
    target = os.environ.get("MORES_TEST_DATABASE_URL") or make_conninfo(production, dbname="mores_test")
    if conninfo_to_dict(target).get("dbname") != "mores_test" or conninfo_to_dict(production).get("dbname") == "mores_test":
        raise SystemExit("Database tests require the separate declared mores_test database")
    with psycopg.connect(target, autocommit=True) as guard:
        with guard.cursor() as cur:
            cur.execute("select pg_try_advisory_lock(728041927)")
            if not cur.fetchone()[0]:
                raise SystemExit("Another Mores database test run holds the test lock")
            cur.execute("select count(*) from pg_stat_activity where datname=current_database() and pid<>pg_backend_pid()")
            if cur.fetchone()[0]:
                raise SystemExit("The disposable database is in use; no tests were started")
        environment["MORES_TEST_DATABASE_URL"] = target
        # Application readers exercised by tests must use this same guarded DB.
        environment[db.DSN_ENV] = target
        return database_tests([sys.executable, "-m", "pytest", *pytest_args], environment, production, target)


if __name__ == "__main__":
    raise SystemExit(main())
