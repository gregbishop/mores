"""seeded terrain, persisted against real postgres where available."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest
from psycopg.errors import ForeignKeyViolation

from mores import db
from mores.config import TerrainCfg, WorldCfg


DSN = os.environ.get("MORES_TEST_DATABASE_URL")

TABLES = [
    "ecology_snapshot",
    "community_snapshot",
    "life_snapshot",
    "run_checkpoint",
    "settlement_region", "region", "flavor_text", "voice_profile",
    "trait_variant", "narrative_principal", "narrative_cause",
    "narrative_event", "culture_census", "culture_snapshot", "trait_change",
    "settlement_event", "life_event", "settlement", "run",
    "schema_migrations",
]


@pytest.fixture
def conn():
    if not DSN:
        pytest.skip("MORES_TEST_DATABASE_URL is not set")
    connection = db.connect(DSN)
    with connection.cursor() as cur:
        for table in TABLES:
            cur.execute(f"drop table if exists {table} cascade")
    connection.commit()
    db.migrate(connection)
    yield connection
    connection.close()


def _run(conn, label: str) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "insert into run (label, seed, trait_fingerprint, trait_schema, config) "
            "values (%s, 7, 'f', '[]'::jsonb, '{}'::jsonb) returning id",
            (label,),
        )
        run_id = cur.fetchone()[0]
        cur.execute(
            "insert into settlement (run_id, id, founded, x, y) "
            "values (%s, 0, 0, 10, 10)",
            (run_id,),
        )
    conn.commit()
    return run_id


def _world(conn, label: str, seed: int = 17) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "insert into run (label, seed, trait_fingerprint, trait_schema, config) "
            "values (%s, %s, 'f', '[]'::jsonb, '{}'::jsonb) returning id",
            (label, seed),
        )
        run_id = cur.fetchone()[0]
        for sid, x, y in ((0, 1.0, 1.0), (1, 16.0, 16.0), (2, 31.0, 8.0)):
            cur.execute(
                "insert into settlement (run_id, id, founded, x, y) "
                "values (%s, %s, 0, %s, %s)",
                (run_id, sid, x, y),
            )
    conn.commit()
    return run_id


def test_terrain_schema_is_run_scoped_and_cascades_with_its_run(conn):
    first = _run(conn, "first")
    second = _run(conn, "second")
    with conn.cursor() as cur:
        for run_id, kind in ((first, "plain"), (second, "forest")):
            cur.execute(
                "insert into region (run_id, id, kind) values (%s, 0, %s)",
                (run_id, kind),
            )
            cur.execute(
                "insert into settlement_region (run_id, settlement_id, region_id) "
                "values (%s, 0, 0)",
                (run_id,),
            )
        cur.execute("delete from run where id = %s", (first,))
    conn.commit()

    assert conn.execute(
        "select run_id, id, kind from region order by run_id"
    ).fetchall() == [(second, 0, "forest")]
    assert conn.execute(
        "select run_id, settlement_id, region_id from settlement_region"
    ).fetchall() == [(second, 0, 0)]


def test_terrain_schema_rejects_unknown_settlements_and_regions(conn):
    run_id = _run(conn, "foreign-keys")
    with pytest.raises(ForeignKeyViolation):
        with conn.transaction():
            conn.execute(
                "insert into settlement_region "
                "(run_id, settlement_id, region_id) values (%s, 0, 999)",
                (run_id,),
            )
    conn.execute("insert into region (run_id, id, kind) values (%s, 0, 'plain')",
                 (run_id,))
    with pytest.raises(ForeignKeyViolation):
        with conn.transaction():
            conn.execute(
                "insert into settlement_region "
                "(run_id, settlement_id, region_id) values (%s, 999, 0)",
                (run_id,),
            )


def test_seeded_layout_is_identical_across_python_processes():
    script = (
        "import json; from mores.config import TerrainCfg, WorldCfg; "
        "from mores.terrain import _layout; "
        "print(json.dumps(_layout(17, WorldCfg(width=32, height=32), "
        "TerrainCfg(sites=4)), sort_keys=True, separators=(',', ':')))"
    )
    first = subprocess.run(
        [sys.executable, "-c", script], check=True, capture_output=True, text=True,
        env={**os.environ, "PYTHONHASHSEED": "1"},
    ).stdout
    second = subprocess.run(
        [sys.executable, "-c", script], check=True, capture_output=True, text=True,
        env={**os.environ, "PYTHONHASHSEED": "999"},
    ).stdout

    assert first == second


def test_same_seed_paints_identical_rows_and_assigns_every_settlement(conn):
    from mores.terrain import paint, regions_for

    first = _world(conn, "first")
    second = _world(conn, "second")
    world = WorldCfg(width=32.0, height=32.0)
    terrain = TerrainCfg(sites=4)

    first_result = paint(conn, first, 17, world, terrain)
    second_result = paint(conn, second, 17, world, terrain)
    before = conn.execute(
        "select id, kind, detail from region where run_id=%s order by id", (first,)
    ).fetchall()
    assignments = conn.execute(
        "select settlement_id, region_id from settlement_region "
        "where run_id=%s order by settlement_id", (first,),
    ).fetchall()

    assert first_result == {"regions": 6, "settlements": 3, "painted": True}
    assert second_result == first_result
    assert before == conn.execute(
        "select id, kind, detail from region where run_id=%s order by id", (second,)
    ).fetchall()
    assert assignments == conn.execute(
        "select settlement_id, region_id from settlement_region "
        "where run_id=%s order by settlement_id", (second,),
    ).fetchall()
    assert len(assignments) == 3
    assert set(regions_for(conn, first)) == {0, 1, 2}

    assert paint(conn, first, 17, world, terrain) == {
        "regions": 6, "settlements": 3, "painted": False,
    }
    assert before == conn.execute(
        "select id, kind, detail from region where run_id=%s order by id", (first,)
    ).fetchall()


def test_repainting_repairs_a_missing_settlement_assignment(conn):
    from mores.terrain import paint

    run_id = _world(conn, "repair")
    world = WorldCfg(width=32.0, height=32.0)
    terrain = TerrainCfg(sites=4)
    paint(conn, run_id, 17, world, terrain)
    conn.execute(
        "delete from settlement_region where run_id=%s and settlement_id=1",
        (run_id,),
    )
    conn.commit()

    result = paint(conn, run_id, 17, world, terrain)

    assert result == {"regions": 6, "settlements": 3, "painted": False}
    assert conn.execute(
        "select count(*) from settlement_region where run_id=%s", (run_id,)
    ).fetchone()[0] == 3


def test_terrain_command_dispatches_the_action_and_run(monkeypatch):
    from mores import cli

    seen = {}

    def dispatch(args):
        seen.update(vars(args))
        return 23

    monkeypatch.setattr(cli, "_terrain", dispatch, raising=False)

    assert cli.main(["terrain", "status", "--run-id", "41"]) == 23
    assert seen["action"] == "status"
    assert seen["run_id"] == 41


def test_terrain_cli_paints_once_and_status_reports_assignment_coverage(conn, capsys):
    from mores.cli import main

    run_id = _world(conn, "cli")
    assert main([
        "terrain", "paint", "--run-id", str(run_id), "--dsn", DSN,
    ]) == 0
    painted = capsys.readouterr().out
    assert "painted run" in painted
    assert "3 settlements assigned" in painted

    assert main([
        "terrain", "paint", "--run-id", str(run_id), "--dsn", DSN,
    ]) == 0
    assert "already painted" in capsys.readouterr().out

    assert main([
        "terrain", "status", "--run-id", str(run_id), "--dsn", DSN,
    ]) == 0
    assert "3/3 settlements assigned" in capsys.readouterr().out


def test_terrain_cli_restores_the_run_stored_painter_config(conn, capsys):
    import json

    from mores.cli import main

    run_id = _world(conn, "stored-config")
    stored = {
        "terrain.sites": 4,
        "terrain.coast_halfwidth": 0.0,
        "terrain.river_halfwidth": 0.0,
        "terrain.kinds": ["plain"],
        "world.width": 32.0,
        "world.height": 32.0,
    }
    conn.execute("update run set config=%s where id=%s", (json.dumps(stored), run_id))
    conn.commit()

    assert main([
        "terrain", "paint", "--run-id", str(run_id), "--dsn", DSN,
    ]) == 0
    assert "4 regions" in capsys.readouterr().out
