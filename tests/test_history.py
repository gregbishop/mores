"""history logging, against a real postgres.

skipped entirely unless MORES_TEST_DATABASE_URL is set. it must point at a
throwaway database — the fixture drops every mores table before each test.
"""

from __future__ import annotations

import json
import os
from dataclasses import replace

import pytest

from mores import db, queries
from mores.config import HistoryCfg
from mores.engine import Simulation
from mores.history import NullSink, PostgresSink

from .conftest import tiny_config

DSN = os.environ.get("MORES_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="MORES_TEST_DATABASE_URL is not set")

TABLES = [
    "ecology_snapshot",
    "community_snapshot",
    "life_snapshot",
    "run_checkpoint",
    "settlement_region",
    "region",
    "flavor_text",
    "voice_profile",
    "trait_variant",
    "narrative_principal",
    "narrative_cause",
    "narrative_event",
    "culture_census",
    "culture_snapshot",
    "trait_change",
    "settlement_event",
    "life_event",
    "settlement",
    "run",
    "schema_migrations",
]


@pytest.fixture
def conn():
    connection = db.connect(DSN)
    with connection.cursor() as cur:
        for table in TABLES:
            cur.execute(f"drop table if exists {table} cascade")
    connection.commit()
    db.migrate(connection)
    yield connection
    connection.close()


def logged_config(*sizes, **history):
    cfg = tiny_config(*sizes)
    return replace(cfg, history=HistoryCfg(enabled=True, census_every=10, **history))


def log_a_run(conn, cfg, years=120):
    sink = PostgresSink(DSN, cfg)
    sim = Simulation(cfg)
    sink.begin(sim)
    for _ in range(years):
        sink.record(sim, sim.step())
    sink.finish(sim)
    run_id = sink.run_id
    sink.close()
    return run_id, sim


def scalar(conn, sql, params=()):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()[0]


def test_narration_type_filter_applies_before_the_row_limit(conn, monkeypatch, capsys):
    from mores.cli import main
    from mores.config import DiseaseCfg
    cfg = replace(logged_config(3, 3), disease=DiseaseCfg(enabled=True, initial_cases=1))
    run_id, _ = log_a_run(conn, cfg, years=2)
    monkeypatch.setenv(db.DSN_ENV, DSN)
    affected = scalar(conn, "select settlement_id from narrative_event where run_id=%s and type='outbreak' order by year,id limit 1", (run_id,))
    for selection in ([], ['--settlement', str(affected)]):
        assert main(['narrate', '--run-id', str(run_id), '--type', 'outbreak', '--limit', '1', *selection]) == 0
        assert 'Disease broke out' in capsys.readouterr().out


@pytest.mark.parametrize('name', ['narrative-chronicle', 'settlement-story'])
def test_generic_narrative_queries_run_without_a_type_filter(conn, monkeypatch, capsys, name):
    from mores.cli import main

    run_id, _ = log_a_run(conn, logged_config(3, 3), years=2)
    monkeypatch.setenv(db.DSN_ENV, DSN)
    assert main(['query', name, '--run-id', str(run_id), '--settlement', '0']) == 0
    assert 'settlement_founded' in capsys.readouterr().out


# ---------------------------------------------------------------- schema


def test_migrations_are_idempotent(conn):
    assert db.migrate(conn) == []          # fixture already applied them
    status = db.status(conn)
    assert status, "no migrations discovered"
    assert all(applied for _, applied in status)


# ------------------------------------------------------------ run record


def test_a_run_records_the_trait_config_that_was_active(conn):
    cfg = logged_config(5, 6, 7)
    run_id, _ = log_a_run(conn, cfg)
    with conn.cursor() as cur:
        cur.execute(
            "select label, seed, trait_fingerprint, trait_schema, config, last_year "
            "from run where id = %s",
            (run_id,),
        )
        label, seed, fingerprint, schema, config, last_year = cur.fetchone()
    assert fingerprint == cfg.traits.fingerprint()
    assert [len(d["values"]) for d in schema] == [5, 6, 7]
    assert config["culture.mutation_rate"] == cfg.culture.mutation_rate
    assert last_year == 120


def test_a_logged_run_paints_every_settlement_including_later_foundings(conn):
    run_id, _ = log_a_run(conn, logged_config(5, 6, 7), years=300)
    settlements = scalar(
        conn, "select count(*) from settlement where run_id = %s", (run_id,)
    )
    assigned = scalar(
        conn, "select count(*) from settlement_region where run_id = %s", (run_id,)
    )
    regions = scalar(conn, "select count(*) from region where run_id = %s", (run_id,))

    assert settlements > 4, "the run founded no daughter settlements"
    assert regions > 0
    assert assigned == settlements


def test_later_settlement_persistence_rolls_back_when_assignment_fails(
    conn, monkeypatch
):
    from mores import terrain

    cfg = logged_config(5, 6, 7)
    sink = PostgresSink(DSN, cfg)
    sim = Simulation(cfg)
    sink.begin(sim)
    run_id = sink.run_id
    synthetic = (run_id, 999, sim.year, 0, 1.0, 1.0)
    sink._settlements.append(synthetic)

    def fail_assignment(*args, **kwargs):
        raise RuntimeError("assignment failed")

    monkeypatch.setattr(terrain, "assign_pending", fail_assignment)
    with pytest.raises(RuntimeError, match="assignment failed"):
        sink.flush()
    sink.close()

    assert scalar(
        conn,
        "select count(*) from settlement where run_id=%s and id=999",
        (run_id,),
    ) == 0


def test_the_stored_config_is_every_resolved_value_not_a_file_path(conn):
    """an old run has to stay interpretable after config/mores.toml moves on.

    walks every field of every config section and asserts it is present in the
    stored jsonb with its actual value — so adding a knob later cannot silently
    go unrecorded.
    """
    import dataclasses

    cfg = logged_config(5, 6, 7)
    run_id, _ = log_a_run(conn, cfg, years=20)
    stored = scalar(conn, "select config from run where id = %s", (run_id,))

    checked = 0
    for section in dataclasses.fields(cfg):
        if section.name in {"traits", "source", "structures"}:
            continue
        value = getattr(cfg, section.name)
        for knob in dataclasses.fields(value):
            key = f"{section.name}.{knob.name}"
            assert key in stored, f"{key} is not recorded on the run"
            expected = getattr(value, knob.name)
            if isinstance(expected, tuple):
                expected = list(expected)
            assert stored[key] == expected, f"{key}: stored {stored[key]!r}, was {expected!r}"
            checked += 1
    assert checked > 40, f"only {checked} knobs checked — the walk is not finding sections"
    assert stored["traits.dimensions"], "the trait set itself must be stored"


def test_a_run_is_scratch_unless_told_otherwise(conn):
    scratch_id, _ = log_a_run(conn, logged_config(4, 4, 4), years=20)
    assert scalar(conn, "select keep from run where id = %s", (scratch_id,)) is False

    sink = PostgresSink(DSN, logged_config(4, 4, 4), keep=True, note="baseline")
    sim = Simulation(logged_config(4, 4, 4))
    sink.begin(sim)
    for _ in range(20):
        sink.record(sim, sim.step())
    sink.finish(sim)
    kept_id = sink.run_id
    sink.close()
    assert scalar(conn, "select keep from run where id = %s", (kept_id,)) is True
    assert scalar(conn, "select note from run where id = %s", (kept_id,)) == "baseline"


def test_prune_deletes_scratch_runs_and_everything_they_produced(conn):
    scratch_id, _ = log_a_run(conn, logged_config(4, 4, 4), years=60)
    sink = PostgresSink(DSN, logged_config(4, 4, 4), keep=True)
    sim = Simulation(logged_config(4, 4, 4))
    sink.begin(sim)
    for _ in range(60):
        sink.record(sim, sim.step())
    sink.finish(sim)
    kept_id = sink.run_id
    sink.close()

    before = scalar(conn, "select count(*) from narrative_event where run_id = %s", (scratch_id,))
    assert before > 0, "the scratch run produced nothing to delete"

    dry = db.prune(conn, dry_run=True)
    assert [row[0] for row in dry] == [scratch_id]
    assert scalar(conn, "select count(*) from run where id = %s", (scratch_id,)) == 1, \
        "a dry run must delete nothing"

    doomed = db.prune(conn)
    assert [row[0] for row in doomed] == [scratch_id]
    assert scalar(conn, "select count(*) from run where id = %s", (scratch_id,)) == 0
    assert scalar(conn, "select count(*) from run where id = %s", (kept_id,)) == 1
    # cascade took the history with it
    for table in ("narrative_event", "life_event", "settlement", "culture_census"):
        assert scalar(conn, f"select count(*) from {table} where run_id = %s", (scratch_id,)) == 0
        assert scalar(conn, f"select count(*) from {table} where run_id = %s", (kept_id,)) > 0


def test_keep_and_scratch_flip_a_run(conn):
    run_id, _ = log_a_run(conn, logged_config(4, 4, 4), years=20)
    assert db.set_keep(conn, run_id, True, "worth it") is True
    assert scalar(conn, "select keep from run where id = %s", (run_id,)) is True
    assert db.prune(conn, dry_run=True) == []
    assert db.set_keep(conn, run_id, False) is True
    assert [row[0] for row in db.prune(conn, dry_run=True)] == [run_id]
    assert db.set_keep(conn, 999_999, True) is False


def test_runs_with_different_trait_sets_coexist_without_a_migration(conn):
    """the extensibility guarantee, end to end: a nine-dimension run and a
    three-dimension run land in the same tables and stay distinguishable."""
    small_id, _ = log_a_run(conn, logged_config(4, 4, 4), years=60)
    big_id, _ = log_a_run(conn, logged_config(*([5] * 9)), years=60)

    assert db.migrate(conn) == [], "logging a new trait set must not need a migration"

    fingerprints = {
        row[0]: row[1]
        for row in _rows(conn, "select id, trait_fingerprint from run")
    }
    assert fingerprints[small_id] != fingerprints[big_id]

    small_dims = scalar(
        conn, "select count(distinct dimension) from culture_census where run_id = %s", (small_id,)
    )
    big_dims = scalar(
        conn, "select count(distinct dimension) from culture_census where run_id = %s", (big_id,)
    )
    assert small_dims == 3
    assert big_dims == 9


def _rows(conn, sql, params=()):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


# ---------------------------------------------------------------- events


def test_births_and_deaths_are_logged_with_kin(conn):
    run_id, sim = log_a_run(conn, logged_config(5, 5, 5))
    births = scalar(
        conn, "select count(*) from life_event where run_id = %s and kind = 'birth'", (run_id,)
    )
    deaths = scalar(
        conn, "select count(*) from life_event where run_id = %s and kind = 'death'", (run_id,)
    )
    assert births > 0
    assert deaths > 0
    with_kin = scalar(
        conn,
        "select count(*) from life_event where run_id = %s and kind = 'birth' "
        "and mother_id is not null and father_id is not null",
        (run_id,),
    )
    assert with_kin == births
    aged = scalar(
        conn,
        "select count(*) from life_event where run_id = %s and kind = 'death' and age is not null",
        (run_id,),
    )
    assert aged == deaths


def test_foundings_and_conquests_are_logged(conn):
    run_id, _ = log_a_run(conn, logged_config(5, 5, 5), years=300)
    foundings = _rows(
        conn,
        "select settlement_id, other_id, detail from settlement_event "
        "where run_id = %s and kind = 'founding'",
        (run_id,),
    )
    assert foundings
    for settlement_id, parent_id, detail in foundings:
        assert parent_id is not None
        assert detail["party"] > 0

    conquests = _rows(
        conn,
        "select settlement_id, other_id, detail from settlement_event "
        "where run_id = %s and kind = 'conquest'",
        (run_id,),
    )
    assert conquests
    for loser, winner, detail in conquests:
        assert loser != winner
        assert "killed" in detail


def test_settlement_founding_rows_carry_the_parent_link(conn):
    run_id, _ = log_a_run(conn, logged_config(5, 5, 5), years=300)
    daughters = scalar(
        conn, "select count(*) from settlement where run_id = %s and parent_id is not null",
        (run_id,),
    )
    assert daughters > 0


def test_settlement_trait_changes_are_logged_as_name_value_rows(conn):
    cfg = logged_config(5, 6, 7)
    run_id, _ = log_a_run(conn, cfg, years=200)
    rows = _rows(
        conn,
        "select dimension, old_value, new_value from trait_change "
        "where run_id = %s and scope = 'settlement' limit 50",
        (run_id,),
    )
    assert rows
    names = set(cfg.traits.names)
    for dimension, old, new in rows:
        assert dimension in names
        assert old != new
        allowed = next(d.values for d in cfg.traits.dimensions if d.name == dimension)
        assert new in allowed
        assert old in allowed


def test_agent_trait_copies_are_off_by_default_and_can_be_sampled(conn):
    quiet_id, _ = log_a_run(conn, logged_config(5, 5, 5), years=60)
    assert scalar(
        conn, "select count(*) from trait_change where run_id = %s and scope = 'agent'", (quiet_id,)
    ) == 0

    loud = logged_config(5, 5, 5, agent_trait_sample=1.0)
    loud_id, _ = log_a_run(conn, loud, years=20)
    assert scalar(
        conn, "select count(*) from trait_change where run_id = %s and scope = 'agent'", (loud_id,)
    ) > 0


def test_independent_partial_history_records_copies_without_changing_the_world(conn):
    from mores import checkpoint
    results, counts = [], []
    for sample in (0., .5, 1.):
        cfg = logged_config(3, 3, 3, agent_trait_sample=sample, copy_sampling='independent_v1')
        run_id, sim = log_a_run(conn, cfg, years=10)
        results.append(checkpoint.encode({'pop': sim.pop, 'st': sim.st, 'rng': sim.rng}))
        counts.append(scalar(conn, "select count(*) from trait_change where run_id=%s and scope='agent'", (run_id,)))
        recorded = scalar(conn, 'select config from run where id=%s', (run_id,))
        assert recorded['history.copy_sampling'] == 'independent_v1'
        assert recorded['history.agent_trait_sample'] == sample
    assert results[0] == results[1] == results[2]
    assert counts[0] == 0 < counts[1] < counts[2]


def test_census_and_snapshot_describe_the_same_world(conn):
    cfg = logged_config(5, 6, 7)
    run_id, _ = log_a_run(conn, cfg, years=100)

    year = scalar(conn, "select max(year) from culture_snapshot where run_id = %s", (run_id,))
    snapshots = _rows(
        conn,
        "select settlement_id, population, traits from culture_snapshot "
        "where run_id = %s and year = %s",
        (run_id, year),
    )
    assert snapshots
    for settlement_id, population, traits in snapshots:
        assert set(traits) == set(cfg.traits.names)
        # census holders for any one dimension must total the settlement's people
        holders = scalar(
            conn,
            "select sum(holders) from culture_census where run_id = %s and year = %s "
            "and settlement_id = %s and dimension = %s",
            (run_id, year, settlement_id, cfg.traits.names[0]),
        )
        assert holders == population


def test_a_sim_with_no_sink_is_unaffected():
    """logging must not change the world it observes."""
    plain = Simulation(tiny_config(5, 5, 5))
    plain.run(80)
    logged = Simulation(tiny_config(5, 5, 5))
    sink = NullSink()
    sink.begin(logged)
    for _ in range(80):
        sink.record(logged, logged.step())
    sink.finish(logged)
    a, b = plain.pop.living(), logged.pop.living()
    assert a.size == b.size
    assert (plain.pop.traits[a] == logged.pop.traits[b]).all()


# --------------------------------------------------------------- queries


@pytest.mark.parametrize("name", ["runs", "cultural-ancestry", "trait-cooccurrence"])
def test_the_general_queries_execute(conn, name):
    cfg = logged_config(5, 6, 7)
    run_id, _ = log_a_run(conn, cfg, years=250)
    year = queries.latest_year(conn, run_id)
    columns, rows = queries.run(
        conn, name, {"run_id": run_id, "year": year, "limit": 20, "min_settlements": 1}
    )
    assert columns
    assert rows, f"{name} returned nothing"


@pytest.mark.parametrize("name", ["trait-spread", "trait-adoption-order"])
def test_the_trait_queries_execute(conn, name):
    cfg = logged_config(5, 6, 7)
    run_id, _ = log_a_run(conn, cfg, years=250)
    dimension = cfg.traits.names[0]
    value = scalar(
        conn,
        "select value from culture_census where run_id = %s and dimension = %s "
        "order by holders desc limit 1",
        (run_id, dimension),
    )
    columns, rows = queries.run(
        conn,
        name,
        {"run_id": run_id, "dimension": dimension, "value": value, "limit": 20},
    )
    assert columns
    assert rows, f"{name} returned nothing for {dimension}={value}"


def test_cultural_ancestry_groups_daughters_with_their_founding_line(conn):
    cfg = logged_config(5, 6, 7)
    run_id, _ = log_a_run(conn, cfg, years=300)
    year = queries.latest_year(conn, run_id)
    columns, rows = queries.run(
        conn, "cultural-ancestry", {"run_id": run_id, "year": year}
    )
    index = {name: i for i, name in enumerate(columns)}
    total = sum(row[index["settlements"]] for row in rows)
    live = scalar(conn, "select count(*) from settlement where run_id = %s", (run_id,))
    assert total == live, "every settlement belongs to exactly one founding line"
    assert any(row[index["settlements"]] > 1 for row in rows), "no line ever branched"


def test_cooccurrence_lift_is_computed_against_chance(conn):
    cfg = logged_config(5, 6, 7)
    run_id, _ = log_a_run(conn, cfg, years=250)
    year = queries.latest_year(conn, run_id)
    columns, rows = queries.run(
        conn,
        "trait-cooccurrence",
        {"run_id": run_id, "year": year, "limit": 50, "min_settlements": 1},
    )
    index = {name: i for i, name in enumerate(columns)}
    assert rows
    for row in rows:
        assert row[index["dim_a"]] < row[index["dim_b"]], "pairs must not be double-counted"
        assert row[index["lift"]] > 0
    lifts = [float(row[index["lift"]]) for row in rows]
    assert max(lifts) >= 1.0


def test_weighted_causes_persist_and_sum_to_one(conn):
    cfg = logged_config(5, 6, 7)
    run_id, _ = log_a_run(conn, cfg, years=200)

    stored = scalar(conn, "select count(*) from narrative_cause where run_id = %s", (run_id,))
    assert stored > 0, "no causes were written"

    bad = _rows(
        conn,
        """
        select event_id, sum(weight) from narrative_cause
         where run_id = %s group by event_id having abs(sum(weight) - 1.0) > 0.02
        """,
        (run_id,),
    )
    assert not bad, f"{len(bad)} events have causes that do not sum to 1"

    # the erasure regression: a diffuse channel must touch many events even
    # though it dominates almost none
    touched, dominant = _rows(
        conn,
        "select count(*), count(*) filter (where weight > 0.5) from narrative_cause "
        "where run_id = %s and cause = 'migration_wave'",
        (run_id,),
    )[0]
    assert touched > dominant, "migration only shows up where it wins — erasure is back"


def test_principals_persist_with_their_standing(conn):
    cfg = logged_config(5, 6, 7)
    run_id, _ = log_a_run(conn, cfg, years=150)
    rows = _rows(
        conn,
        "select event_id, settlement_id, agent_id, rank, standing, age "
        "from narrative_principal where run_id = %s limit 200",
        (run_id,),
    )
    assert rows, "no principals were written"
    for _event_id, settlement, agent, rank, standing, age in rows:
        assert settlement >= 0 and agent >= 0
        assert 1 <= rank <= cfg.narrative.principals_per_settlement
        assert 0.0 <= standing <= 1.0
        assert age >= 0

    # a principal must be a real agent with a real birth record
    linked = scalar(
        conn,
        "select count(*) from narrative_principal p join life_event l "
        "on l.run_id = p.run_id and l.agent_id = p.agent_id and l.kind = 'birth' "
        "where p.run_id = %s",
        (run_id,),
    )
    assert linked > 0, "no principal could be tied back to a birth — dynasties impossible"


def test_pruning_a_run_takes_its_causes_and_principals(conn):
    run_id, _ = log_a_run(conn, logged_config(5, 5, 5), years=80)
    for table in ("narrative_cause", "narrative_principal"):
        assert scalar(conn, f"select count(*) from {table} where run_id = %s", (run_id,)) > 0
    db.prune(conn)
    for table in ("narrative_cause", "narrative_principal"):
        assert scalar(conn, f"select count(*) from {table} where run_id = %s", (run_id,)) == 0


# ------------------------------------------------------------ earned eras


def crafted_logged_config():
    from mores.config import AdvancementCfg, Dimension, EraCfg, TraitSchema

    cfg = logged_config(3, 2)
    schema = TraitSchema(
        dimensions=(
            Dimension(name="toolcraft", values=("flint", "bone", "shell"), craft=True),
            Dimension(name="greeting", values=("bow", "gift")),
        )
    )
    advancement = AdvancementCfg(
        enabled=True,
        eras=(
            EraCfg(name="the mudbrick age", style="mud"),
            EraCfg(name="the age of kilns", style="kilns"),
        ),
    )
    cfg = replace(cfg, traits=schema, advancement=advancement)
    cfg.validate()
    return cfg


def test_tiers_and_era_events_reach_the_record(conn):
    cfg = crafted_logged_config()
    sink = PostgresSink(DSN, cfg)
    sim = Simulation(cfg)
    sink.begin(sim)
    events = sim.step()
    events.eras.append({"settlement": 0, "from": 0, "to": 1})
    sink.record(sim, events)
    sink.finish(sim)
    run_id = sink.run_id
    sink.close()

    with conn.cursor() as cur:
        cur.execute(
            "select detail from settlement_event "
            "where run_id = %s and kind = 'era_entered'",
            (run_id,),
        )
        details = [row[0] for row in cur.fetchall()]
    assert details, "the era change never reached the chronicle"
    assert details[0]["era"] == "the age of kilns"
    assert details[0]["previous_era"] == "the mudbrick age"
    assert details[0]["from_tier"] == 0 and details[0]["to_tier"] == 1

    craft_seed_tiers = scalar(
        conn,
        "select count(*) from trait_variant "
        "where run_id = %s and dimension = 'toolcraft' and is_seed and tier = 0",
        (run_id,),
    )
    assert craft_seed_tiers == 3, "craft seeds must be recorded at tier 0"
    unexpected = scalar(
        conn,
        "select count(*) from trait_variant "
        "where run_id = %s and dimension = 'greeting' and tier is not null",
        (run_id,),
    )
    assert unexpected == 0, "customs have no tier"
