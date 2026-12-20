"""the promoted renderer: `mores render` writes the obsidian vault.

no model, no network — render reads what the run recorded and what the
flavour pass cached, and writes markdown. the fixture world is synthetic so
every assertion is against a value this file states.
"""

from __future__ import annotations

import json
import os

import pytest

from mores import db

DSN = os.environ.get("MORES_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="MORES_TEST_DATABASE_URL is not set")

TABLES = [
    "ecology_snapshot",
    "community_snapshot",
    "life_snapshot",
    "run_checkpoint",
    "settlement_region", "region",
    "flavor_text", "voice_profile", "trait_variant", "narrative_principal",
    "narrative_cause", "narrative_event", "culture_census", "culture_snapshot",
    "trait_change", "settlement_event", "life_event", "settlement", "run",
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


def named_world(conn):
    """two founding lines, one daughter, a war, and a fully named cache."""
    with conn.cursor() as cur:
        cur.execute(
            "insert into run (label, seed, trait_fingerprint, trait_schema, "
            "config, last_year) values ('render', 1, 'f', '[]'::jsonb, "
            "'{}'::jsonb, 500) returning id"
        )
        run_id = cur.fetchone()[0]
        for sid, parent, founded in ((0, None, 0), (1, 0, 150), (9, None, 0)):
            cur.execute(
                "insert into settlement (run_id, id, founded, parent_id, x, y) "
                "values (%s, %s, %s, %s, 0, 0)",
                (run_id, sid, founded, parent),
            )
        cur.execute(
            "insert into region (run_id, id, kind) values (%s, 4, 'forest')",
            (run_id,),
        )
        cur.execute(
            "insert into settlement_region (run_id, settlement_id, region_id) "
            "values (%s, 0, 4)",
            (run_id,),
        )

        def event(year, type_, s, other, participants, detail=None,
                  dimension=None, to_value=None, from_value=None):
            cur.execute(
                "insert into narrative_event (run_id, year, type, settlement_id, "
                "other_id, dimension, from_value, to_value, trigger, "
                "participants, detail) values (%s, %s, %s, %s, %s, %s, %s, %s, "
                "'conquest', %s, %s) returning id",
                (run_id, year, type_, s, other, dimension, from_value,
                 to_value, participants, json.dumps(detail or {})),
            )
            return cur.fetchone()[0]

        founded_0 = event(0, "settlement_founded", 0, None, [0],
                          {"party": 40, "world_start": True})
        event(150, "settlement_founded", 1, 0, [0, 1], {"party": 20})
        conquered = event(200, "settlement_conquered", 0, 9, [0, 9], {"killed": 5})
        event(260, "settlement_freed", 0, 9, [0, 9],
              {"years_held": 60, "held_by": 9})
        event(100, "trait_majority_gained", 0, None, [0],
              {"holders": 30}, dimension="dim0", to_value="dim0#4")
        # un-narrated, so the template line renders — the own-name rule's case
        event(400, "settlement_conquered", 1, 9, [1, 9], {"killed": 2})

        cur.execute(
            "insert into trait_variant (run_id, dimension, variant_id, label, "
            "parent_id, born_year, born_in, peak_holders, is_seed) "
            "values (%s, 'dim0', 4, 'Klavu', null, 50, 0, 30, false)",
            (run_id,),
        )
        for event_id in (founded_0, conquered):
            cur.execute(
                "insert into narrative_principal (run_id, event_id, "
                "settlement_id, agent_id, rank, standing, age) "
                "values (%s, %s, 0, 7, 1, 1.0, 40)",
                (run_id, event_id),
            )
        for kind, agent, year in (("birth", 7, 140), ("death", 7, 210)):
            cur.execute(
                "insert into life_event (run_id, year, kind, agent_id, "
                "settlement_id) values (%s, %s, %s, %s, 0)",
                (run_id, year, kind, agent),
            )

        def text(kind, subject, body, detail=None, settlement=None):
            cur.execute(
                "insert into flavor_text (run_id, kind, subject, text, detail, "
                "settlement_id, model, prompt_sha) "
                "values (%s, %s, %s, %s, %s, %s, 'fake', '')",
                (run_id, kind, subject, body, json.dumps(detail or {}), settlement),
            )

        text("settlement_name", "settlement:0", "Vekatha",
             {"lineage": 0, "parent": None, "parent_name": None}, 0)
        text("settlement_name", "settlement:0@300", "Vekathi",
             {"prior": "Vekatha", "year": 300,
              "changed": {"dim0": ["Prenu", "Klavu"]}}, 0)
        text("settlement_name", "settlement:1", "Vekala",
             {"lineage": 0, "parent": 0, "parent_name": "Vekatha"}, 1)
        text("settlement_name", "settlement:9", "Klavuna",
             {"lineage": 9, "parent": None, "parent_name": None}, 9)
        text("line_name", "line:0", "Velkani", {"lineage": 0}, 0)
        text("line_name", "line:9", "Klavi", {"lineage": 9}, 9)
        text("exonym", "exonym:9:0", "Vekra",
             {"target": 0, "target_name": "Vekatha"}, 9)
        text("imposed_name", "imposed:0:200", "Vek Tharu",
             {"settlement": 0, "conqueror": 9, "conqueror_line": 9,
              "from_year": 200, "to_year": 260}, 9)
        text("festival", f"festival:0:{founded}", "Vekatha Turning",
             {"lineage": 0, "event_id": founded, "event_year": 0,
              "event_type": "settlement_founded", "event_settlement": 0,
              "rite": "Families carry carved tokens to the old ground. "
                      "At dusk they exchange them beside the communal fire."}, 0)
        text("figure_name", "figure:7", "Tharek Onu",
             {"settlement": 0, "led": 2, "first_year": 0, "last_year": 200}, 0)
        text("dynasty_name", "dynasty:7", "Onuvar", {"members": [7]}, 0)
        text("event_narration", f"event:{conquered}",
             "In 200, Klavuna conquered Vekatha, killing 5.",
             {"year": 200, "type": "settlement_conquered", "source": "model"}, 0)
        text("custom_description", "custom:dim0:4",
             "The Klavu rite is kept at dusk.", {"dimension": "dim0"}, 0)
    conn.commit()
    return run_id


def test_render_writes_one_file_per_settlement_plus_the_index(conn, tmp_path):
    from mores.render import render_settlements

    run_id = named_world(conn)
    written = render_settlements(conn, run_id, str(tmp_path))

    assert written == 3
    for name in ("settlement-0.md", "settlement-1.md", "settlement-9.md", "index.md"):
        assert (tmp_path / name).is_file(), name


def test_the_header_carries_the_current_endonym_and_history_retains_renames(conn, tmp_path):
    from mores.render import render_settlements

    run_id = named_world(conn)
    render_settlements(conn, run_id, str(tmp_path))
    page = (tmp_path / "settlement-0.md").read_text()

    # The rename is current; stable identity remains in the filename/link.
    assert page.splitlines()[0] == "# Vekathi — forest"
    assert "Vekatha" in page, "the founding name belongs to the history"
    assert "300" in page, "the rename's year must be stated"


def test_written_history_without_generated_place_names_uses_stable_proper_names(conn, tmp_path):
    from mores.render import render_settlements
    from mores.place_names import PLACE, from_database
    from mores.cli import _chronicle_markdown
    run_id = named_world(conn)
    conn.execute("delete from flavor_text where run_id=%s and kind in ('settlement_name','event_narration')", (run_id,))
    conn.commit()
    places = from_database(conn, run_id)
    render_settlements(conn, run_id, str(tmp_path))
    for path in tmp_path.glob('*.md'):
        assert not PLACE.search(path.read_text()), path.name
    assert (tmp_path / 'settlement-0.md').read_text().startswith('# ' + places.name(0, 500))
    prose = _chronicle_markdown(conn, run_id, ['year', 'narration'], [(400, 'Food was traded between settlement 0 and settlement 9.')])
    assert places.name(0, 400) in prose and places.name(9, 400) in prose
    assert not PLACE.search(prose)


def test_the_name_history_names_the_others_and_the_conquerors(conn, tmp_path):
    from mores.render import render_settlements

    run_id = named_world(conn)
    render_settlements(conn, run_id, str(tmp_path))
    page = (tmp_path / "settlement-0.md").read_text()

    assert "Klavi" in page, "the observer line's own name for itself"
    assert "Vekra" in page, "the observer line's exonym for this place"
    assert "held by [[settlement-9|Klavuna]]" in page
    assert "Vek Tharu" in page and "years 200" in page and "260" in page


def test_the_festivals_render_for_every_settlement_in_the_line(conn, tmp_path):
    from mores.render import render_settlements

    run_id = named_world(conn)
    render_settlements(conn, run_id, str(tmp_path))

    for sid in (0, 1):
        page = (tmp_path / f"settlement-{sid}.md").read_text()
        assert "## The festivals" in page
        assert "**Vekatha Turning**" in page
        assert "Families carry carved tokens" in page
        assert "[[settlement-0#Year 0|year 0]]" in page


def test_the_figures_section_bolds_the_named_cast_with_their_lives(conn, tmp_path):
    from mores.render import render_settlements

    run_id = named_world(conn)
    render_settlements(conn, run_id, str(tmp_path))
    page = (tmp_path / "settlement-0.md").read_text()

    assert "**Tharek Onu**" in page
    assert "140" in page and "210" in page, "birth and death years from life_event"
    assert "Onuvar" in page, "the dynasty a figure belongs to is named"


def test_bulk_cast_selection_matches_individual_settlement_results(conn):
    from mores import queries
    run_id = named_world(conn)
    _, all_figures = queries.run(conn, 'settlement-figures', {'run_id': run_id, 'settlement': None})
    assert all_figures
    for sid in (0, 1, 9):
        _, individual = queries.run(conn, 'settlement-figures', {'run_id': run_id, 'settlement': sid})
        assert individual == [row for row in all_figures if row[-1] == sid]


def test_the_chronicle_attributes_events_to_their_named_leader(conn, tmp_path):
    from mores.render import render_settlements

    run_id = named_world(conn)
    render_settlements(conn, run_id, str(tmp_path))
    page = (tmp_path / "settlement-0.md").read_text()

    assert "led by **Tharek Onu**" in page
    # narrated sentences get the same bolding the chronicle command applies
    assert "**Vekatha**" in page


def test_conquest_lines_use_the_settlements_own_name_for_itself(conn, tmp_path):
    from mores.render import render_settlements

    run_id = named_world(conn)
    render_settlements(conn, run_id, str(tmp_path))

    own = (tmp_path / "settlement-1.md").read_text()
    assert "**Vekala** conquered by [[settlement-9|Klavuna]]" in own
    theirs = (tmp_path / "settlement-9.md").read_text()
    assert "[[settlement-1|Vekala]] conquered by **Klavuna**" in theirs


def test_the_index_links_every_settlement_by_name(conn, tmp_path):
    from mores.render import render_settlements

    run_id = named_world(conn)
    render_settlements(conn, run_id, str(tmp_path))
    index = (tmp_path / "index.md").read_text()

    assert "[[settlement-0|Vekathi]]" in index
    assert "[[settlement-1|Vekala]]" in index
    assert "[[settlement-9|Klavuna]]" in index
    assert "150" in index, "founding years belong in the index"


def test_the_render_command_writes_to_the_chosen_out_dir(conn, tmp_path, capsys):
    from mores.cli import main

    run_id = named_world(conn)
    rc = main(["render", "--run-id", str(run_id), "--dsn", DSN,
               "--out", str(tmp_path)])
    out = capsys.readouterr().out

    assert rc == 0
    assert "3" in out and str(tmp_path) in out
    assert (tmp_path / "index.md").is_file()
    assert (tmp_path / "settlement-0.md").is_file()


def test_render_never_imports_the_flavour_pass():
    """render is a reading surface; only cli.py may wire up a model."""
    import ast
    from pathlib import Path

    path = Path(__file__).resolve().parent.parent / "mores" / "render.py"
    tree = ast.parse(path.read_text())
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module.split(".")[0])
            found.add(node.module)
    banned = {"flavor", "providers", "mores.flavor", "mores.providers",
              "anthropic", "httpx"}
    assert not (found & banned), sorted(found & banned)


def test_what_stands_here_raises_stones_shrines_and_ruins(conn, tmp_path):
    from mores.render import render_settlements

    run_id = named_world(conn)
    with conn.cursor() as cur:
        # klavuna dies out, within sight of vekatha (both sit at 0,0)
        cur.execute(
            "update settlement set extinct = 450 where run_id = %s and id = 9",
            (run_id,),
        )
        # a slaughter heavy enough for a mass grave at the default threshold
        cur.execute(
            "insert into narrative_event (run_id, year, type, settlement_id, "
            "other_id, trigger, participants, detail) values "
            "(%s, 430, 'settlement_conquered', 1, 0, 'conquest', %s, %s)",
            (run_id, [0, 1], json.dumps({"killed": 30})),
        )
    conn.commit()
    render_settlements(conn, run_id, str(tmp_path))

    winner = (tmp_path / "settlement-9.md").read_text()
    assert "## What remains" in winner, "an extinct settlement keeps its stones"
    assert "victory stone" in winner

    loser = (tmp_path / "settlement-1.md").read_text()
    assert "## What stands here" in loser
    assert "mass grave of year 430" in loser
    assert "30 dead" in loser
    assert "founding shrine of year 150" in loser

    hearth = (tmp_path / "settlement-0.md").read_text()
    assert "the first hearth" in hearth
    assert "within sight: the ruin of" in hearth
    assert "empty since year 450" in hearth


def test_the_wiki_writes_figures_customs_and_lines_with_wikilinks(conn, tmp_path):
    from mores.render import RenderTarget, render_world

    run_id = named_world(conn)
    render_world(conn, run_id, RenderTarget(tmp_path, run_id=run_id))

    figure = (tmp_path / "figures" / "figure-7.md").read_text()
    assert "# Tharek Onu" in figure
    assert "Of the **Onuvar** line." in figure
    assert "Born year 140" in figure and "died year 210" in figure
    assert "## What they led" in figure
    assert "[[../settlement-0|Vekathi]]" in figure, "events link back to places"

    custom = (tmp_path / "customs" / "dim0-4.md").read_text()
    assert "# Klavu (dim0)" in custom
    assert "Arose in year 50" in custom

    line = (tmp_path / "lines" / "line-0.md").read_text()
    assert "# Velkani" in line
    assert "## Settlements" in line
    assert "[[../settlement-1|Vekala]]" in line

    index = (tmp_path / "index.md").read_text()
    assert "## The wiki" in index
    assert "[[figures/index|the figures]] (1)" in index
    assert "[[customs/index|the customs]]" in index
    assert "[[lines/index|the founding lines]]" in index


def test_settlement_pages_link_into_the_wiki(conn, tmp_path):
    from mores.render import RenderTarget, render_world

    run_id = named_world(conn)
    render_world(conn, run_id, RenderTarget(tmp_path, run_id=run_id))
    page = (tmp_path / "settlement-0.md").read_text()
    assert "[[figures/figure-7|Tharek Onu]]" in page, (
        "the cast links to figure pages, not bare bold names"
    )
    assert "[[customs/dim0-4|Klavu]]" in page, (
        "a named custom's majority entry links to its wiki page"
    )


def test_settlement_frontmatter_carries_line_region_and_fate_tags(conn, tmp_path):
    from mores.render import export_vault

    run_id = named_world(conn)
    with conn.cursor() as cur:
        cur.execute("update run set keep = true where id = %s", (run_id,))
        cur.execute(
            "update settlement set extinct = 400 where run_id = %s and id = 9",
            (run_id,),
        )
    conn.commit()
    vault = tmp_path / "vault"
    vault.mkdir()
    target = export_vault(conn, run_id, "river-people", vault)
    page = (target / "settlement-0.md").read_text()
    assert "tags:" in page
    assert "  - line-0" in page
    assert "  - forest" in page  # its painted region kind
    assert "  - standing" in page
    dead = (target / "settlement-9.md").read_text()
    assert "  - extinct" in dead


def seed_era_events(conn, run_id):
    with conn.cursor() as cur:
        for year, type_, detail in (
            (320, "era_entered", {"from_tier": 0, "to_tier": 1,
                                  "era": "the age of kilns",
                                  "previous_era": "the mudbrick age"}),
            (450, "era_lost", {"from_tier": 1, "to_tier": 0,
                               "era": "the mudbrick age",
                               "previous_era": "the age of kilns"}),
        ):
            cur.execute(
                "insert into narrative_event (run_id, year, type, settlement_id, "
                "other_id, trigger, participants, detail) values "
                "(%s, %s, %s, 0, null, 'advancement', %s, %s)",
                (run_id, year, type_, [0], json.dumps(detail)),
            )
    conn.commit()


def test_the_eras_section_tells_the_climb_and_the_fall(conn, tmp_path):
    from mores.render import render_settlements

    run_id = named_world(conn)
    seed_era_events(conn, run_id)
    render_settlements(conn, run_id, str(tmp_path))
    page = (tmp_path / "settlement-0.md").read_text()

    assert "## The eras" in page
    assert "- year 320 — entered **the age of kilns**" in page
    assert ("- year 450 — lost the age of kilns, falling back to "
            "**the mudbrick age**") in page
    # the chronicle names the ages too, never the tiers behind them
    assert "entered **the age of kilns**" in page
    assert "tier" not in page.lower()


def test_settlements_without_era_events_get_no_eras_section(conn, tmp_path):
    from mores.render import render_settlements

    run_id = named_world(conn)
    render_settlements(conn, run_id, str(tmp_path))
    assert "## The eras" not in (tmp_path / "settlement-0.md").read_text()
