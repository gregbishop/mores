"""the documentary script stage. no network: a recording fake provider.

what these lock down: sections synthesize only cached narrations, the cache
fills gaps without rewriting, an invented number falls back to the verbatim
chronicle, and render publishes the script with no model involved.
"""

from __future__ import annotations

import json
import os

import pytest

from mores import db
from mores.flavor import FlavorPass, FlavorStore
from mores.providers import Completion
from mores.render import render_world

from .test_flavor import TABLES, logged_run

DSN = os.environ.get("MORES_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="MORES_TEST_DATABASE_URL is not set")


class DocumentaryProvider:
    """answers the documentary schema; records calls; optionally lies."""

    name = "fake"
    model = "fake-model"

    def __init__(self, narration: str | None = None) -> None:
        self.calls: list[dict] = []
        self.narration = narration

    def complete(self, system, prompt, schema, max_tokens) -> Completion:
        self.calls.append({"system": system, "prompt": prompt, "schema": schema})
        keys = schema.get("properties", {})
        if "narration" in keys and "title" in keys:
            text = self.narration
            if text is None:
                text = ("An age of quiet drift settled over the valley, and "
                        "custom followed custom as the record shows.")
            return Completion(data={"title": "The Quiet Years", "narration": text})
        raise AssertionError(f"unexpected schema: {list(keys)}")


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


def _seed_narrations(store: FlavorStore, run_id: int, per_type: int = 8) -> int:
    """cache one deterministic true sentence per chronicle event."""
    events = store.chronicle_events(run_id, 0, 200, per_type)
    for event in events:
        store.save_text(
            run_id, "event_narration", f"event:{event['id']}",
            f"In year {event['year']} settlement {event['settlement_id']} "
            "kept its custom.",
            {"year": event["year"], "type": event["type"], "source": "model"},
            event.get("settlement_id"), "fake-model", "",
        )
    return len(events)


def test_sections_cached_and_idempotent(conn):
    cfg, run_id = logged_run(conn)
    store = FlavorStore(conn)
    seeded = _seed_narrations(store, run_id)
    assert seeded > 0, "the tiny run produced no chronicle events"

    provider = DocumentaryProvider()
    pass_ = FlavorPass(cfg, store, provider)
    written = pass_.documentary_sections(run_id, 0, 199, 3, 8)
    assert written >= 1

    cached = store.existing_texts(run_id, "documentary_section")
    assert len(cached) == written
    assert all(subject.startswith("doc:0-199:") for subject in cached)

    with conn.cursor() as cur:
        cur.execute(
            "select detail from flavor_text "
            "where run_id=%s and kind='documentary_section'", (run_id,),
        )
        details = [row[0] for row in cur.fetchall()]
    assert all(d["source"] == "model" for d in details)
    assert all(d["title"] == "The Quiet Years" for d in details)
    assert all(d["from_year"] == 0 and d["to_year"] == 199 for d in details)

    calls_before = len(provider.calls)
    again = pass_.documentary_sections(run_id, 0, 199, 3, 8)
    assert again == 0
    assert len(provider.calls) == calls_before, "cache hit must not call the model"


def test_missing_narrations_is_a_helpful_error(conn):
    cfg, run_id = logged_run(conn)
    store = FlavorStore(conn)
    pass_ = FlavorPass(cfg, store, DocumentaryProvider())
    with pytest.raises(ValueError, match="flavor narrate"):
        pass_.documentary_sections(run_id, 0, 199, 3, 8)


def test_invented_number_falls_back_to_the_chronicle(conn):
    cfg, run_id = logged_run(conn)
    store = FlavorStore(conn)
    _seed_narrations(store, run_id)

    liar = DocumentaryProvider(
        narration="A host of 99999 marched, as no record ever said."
    )
    pass_ = FlavorPass(cfg, store, liar)
    written = pass_.documentary_sections(run_id, 0, 199, 1, 8)
    assert written == 1
    # the lie was retried once, then rejected
    assert len(liar.calls) == 2

    with conn.cursor() as cur:
        cur.execute(
            "select text, detail from flavor_text "
            "where run_id=%s and kind='documentary_section'", (run_id,),
        )
        text, detail = cur.fetchone()
    assert detail["source"] == "template"
    assert "99999" not in text
    assert "kept its custom" in text  # the verbatim chronicle survived


def test_a_span_year_is_not_an_invented_number(conn):
    cfg, run_id = logged_run(conn)
    store = FlavorStore(conn)
    _seed_narrations(store, run_id)

    # year 5 sits inside the single 0–199 span even when no source sentence
    # happens to contain the digit 5 — a narrator may restate its own years
    narrator = DocumentaryProvider(
        narration="By year 5 the valley had settled into its ways."
    )
    pass_ = FlavorPass(cfg, store, narrator)
    assert pass_.documentary_sections(run_id, 0, 199, 1, 8) == 1
    assert len(narrator.calls) == 1, "a span year must not trigger the retry"

    with conn.cursor() as cur:
        cur.execute(
            "select detail->>'source' from flavor_text "
            "where run_id=%s and kind='documentary_section'", (run_id,),
        )
        assert cur.fetchone()[0] == "model"


def _seed_names(store: FlavorStore, run_id: int) -> None:
    store.save_text(run_id, "settlement_name", "settlement:0", "Vekatha",
                    {}, 0, "fake-model", "")
    store.save_text(run_id, "settlement_name", "settlement:0@100", "Vekatharen",
                    {}, 0, "fake-model", "")


def test_story_sections_resolve_names_and_cache(conn):
    cfg, run_id = logged_run(conn)
    store = FlavorStore(conn)
    _seed_names(store, run_id)
    provider = DocumentaryProvider()
    pass_ = FlavorPass(cfg, store, provider)

    written = pass_.documentary_story(run_id, 0, 0, 199, 2)
    assert written >= 1
    # the story register, not the chronicle clerk
    assert all("storyteller" in call["system"] for call in provider.calls)
    # the record given to the model speaks in the settlement's own name
    assert "Vekatha" in provider.calls[0]["prompt"]
    cached = [s for s in store.existing_texts(run_id, "documentary_section")
              if s.startswith("doc:s0:0-199:")]
    assert len(cached) == written

    calls = len(provider.calls)
    assert pass_.documentary_story(run_id, 0, 0, 199, 2) == 0
    assert len(provider.calls) == calls, "cache hit must not call the model"


def test_story_without_events_is_a_helpful_error(conn):
    cfg, run_id = logged_run(conn, years=20)
    pass_ = FlavorPass(cfg, FlavorStore(conn), DocumentaryProvider())
    with pytest.raises(ValueError, match="no recorded events"):
        pass_.documentary_story(run_id, 57, 0, 19, 2)


def test_story_invented_number_falls_back_in_names(conn):
    cfg, run_id = logged_run(conn)
    store = FlavorStore(conn)
    _seed_names(store, run_id)
    liar = DocumentaryProvider(
        narration="Then a host of 99999 warriors came against Vekatha."
    )
    pass_ = FlavorPass(cfg, store, liar)
    assert pass_.documentary_story(run_id, 0, 0, 199, 1) == 1

    with conn.cursor() as cur:
        cur.execute(
            "select text, detail from flavor_text "
            "where run_id=%s and kind='documentary_section'", (run_id,),
        )
        text, detail = cur.fetchone()
    assert detail["source"] == "template"
    assert "99999" not in text
    assert "Vekatha" in text, "even the dull-true fallback speaks in names"


def test_story_render_titles_with_the_era_name(conn, tmp_path):
    cfg, run_id = logged_run(conn)
    store = FlavorStore(conn)
    _seed_names(store, run_id)
    pass_ = FlavorPass(cfg, store, DocumentaryProvider())
    assert pass_.documentary_story(run_id, 0, 0, 199, 2) >= 1

    out = tmp_path / "renders"
    render_world(conn, run_id, out)
    script = out / "documentary-s0-0-199.md"
    assert script.exists()
    # the rename at year 100 wins by the window's end
    assert script.read_text().startswith("# Vekatharen — a story")


def _seed_myth(conn, store: FlavorStore, run_id: int) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "select id, year, settlement_id from narrative_event "
            "where run_id=%s order by id limit 1", (run_id,),
        )
        event_id, year, sid = cur.fetchone()
    store.save_text(
        run_id, "myth", f"myth:0:{event_id}",
        "They say settlement 0 was founded when the river itself parted.",
        {"tier": "mythologized", "true_event_id": event_id,
         "event_year": year, "event_type": "settlement_founded",
         "portrait_year": year + 150, "remembering_settlement": 0},
        0, "fake-model", "",
    )
    return event_id


def test_myth_documentary_three_movements(conn):
    cfg, run_id = logged_run(conn)
    store = FlavorStore(conn)
    _seed_names(store, run_id)
    event_id = _seed_myth(conn, store, run_id)

    provider = DocumentaryProvider()
    pass_ = FlavorPass(cfg, store, provider)
    assert pass_.documentary_myth(run_id, 0, event_id) == 3
    assert len(provider.calls) == 3
    assert "THE MYTH AS TOLD" in provider.calls[0]["prompt"]
    assert "THE DISTANCE" in provider.calls[2]["prompt"]
    # quoted material speaks in names: the seeded myth's "settlement 0"
    # arrives resolved, so the narrator never learns the number
    assert "settlement 0" not in provider.calls[0]["prompt"].split("THE MYTH AS TOLD")[1].split("THE RECORD")[0]

    cached = [s for s in store.existing_texts(run_id, "documentary_section")
              if s.startswith(f"doc:m0:{event_id}:")]
    assert len(cached) == 3
    assert pass_.documentary_myth(run_id, 0, event_id) == 0


def test_myth_documentary_without_myth_is_helpful(conn):
    cfg, run_id = logged_run(conn, years=20)
    pass_ = FlavorPass(cfg, FlavorStore(conn), DocumentaryProvider())
    with pytest.raises(ValueError, match="flavor remember"):
        pass_.documentary_myth(run_id, 0, 999999)


def test_myth_candidates_rank_drift_then_weight(conn):
    cfg, run_id = logged_run(conn)
    store = FlavorStore(conn)
    with conn.cursor() as cur:
        cur.execute(
            "select id from narrative_event where run_id=%s order by id limit 2",
            (run_id,),
        )
        first, second = (r[0] for r in cur.fetchall())
    store.save_text(run_id, "myth", f"myth:0:{first}", "an accurate memory",
                    {"tier": "accurate", "true_event_id": first}, 0, "m", "")
    store.save_text(run_id, "myth", f"myth:1:{second}", "a legend",
                    {"tier": "mythologized", "true_event_id": second}, 1, "m", "")
    ranked = store.myth_candidates(run_id)
    assert ranked[0]["detail"]["tier"] == "mythologized"


def test_myth_render_file_and_header(conn, tmp_path):
    cfg, run_id = logged_run(conn)
    store = FlavorStore(conn)
    _seed_names(store, run_id)
    event_id = _seed_myth(conn, store, run_id)
    pass_ = FlavorPass(cfg, store, DocumentaryProvider())
    assert pass_.documentary_myth(run_id, 0, event_id) == 3

    out = tmp_path / "renders"
    render_world(conn, run_id, out)
    script = out / f"documentary-m0-e{event_id}.md"
    assert script.exists()
    body = script.read_text()
    assert body.startswith("# how ")
    assert "mythologized" in body.splitlines()[0]


def test_render_publishes_the_script(conn, tmp_path):
    cfg, run_id = logged_run(conn)
    store = FlavorStore(conn)
    _seed_narrations(store, run_id)
    pass_ = FlavorPass(cfg, store, DocumentaryProvider())
    assert pass_.documentary_sections(run_id, 0, 199, 2, 8) >= 1

    out = tmp_path / "renders"
    render_world(conn, run_id, out)

    script = out / "documentary-0-199.md"
    assert script.exists()
    body = script.read_text()
    assert body.startswith("# documentary — years 0–199")
    assert "## The Quiet Years" in body

    manifest = json.loads((out / "manifest.json").read_text())
    assert "documentary-0-199.md" in manifest["files"]
