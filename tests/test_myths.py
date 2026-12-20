import os

from psycopg.types.json import Jsonb
import pytest

from mores.config import FlavorCfg
from mores.cli import main
from mores.flavor import FlavorPass, FlavorStore
from mores.providers import Completion
from mores.render import render_settlements

from .conftest import tiny_config
from .test_flavor import (
    FakeProvider,
    bare_run,
    conn,
    fake_voice,
    put_event,
    put_settlement,
    put_text,
)
from .test_render import named_world

requires_database = pytest.mark.skipif(
    not os.environ.get("MORES_TEST_DATABASE_URL"),
    reason="MORES_TEST_DATABASE_URL is not set",
)


class MythProvider(FakeProvider):
    def __init__(self, responses):
        super().__init__()
        self.responses = iter(responses)

    def complete(self, system, prompt, schema, max_tokens):
        if list(schema.get("properties", {})) == ["myths"]:
            self.calls.append({
                "system": system,
                "prompt": prompt,
                "schema": schema,
            })
            return Completion(data={"myths": next(self.responses)})
        return super().complete(system, prompt, schema, max_tokens)


def test_myth_tiers_include_their_boundary_years():
    from mores.flavor import myth_tier

    assert myth_tier(400, 500, 100, 400) == "accurate"
    assert myth_tier(399, 500, 100, 400) == "drifted"
    assert myth_tier(100, 500, 100, 400) == "drifted"
    assert myth_tier(99, 500, 100, 400) == "mythologized"


def test_myth_horizons_must_be_ordered():
    with pytest.raises(ValueError, match="myth horizons"):
        FlavorCfg(myth_horizon_years=400, myth_deep_years=100)
    with pytest.raises(ValueError, match="myth horizons"):
        FlavorCfg(myth_horizon_years=-1, myth_deep_years=400)


@requires_database
def test_myths_fan_out_from_true_narrations_without_changing_truth(conn):
    run_id = bare_run(conn, last_year=500)
    put_settlement(conn, run_id, 0)
    put_settlement(conn, run_id, 1)
    old_event = put_event(
        conn, run_id, 50, "settlement_conquered", 0, 1, {"killed": 4}
    )
    recent_event = put_event(
        conn, run_id, 450, "trait_majority_gained", 0, None,
        {"holders": 12, "population": 20},
    )
    unnarrated_event = put_event(
        conn, run_id, 20, "settlement_founded", 1, 0, {"party": 8}
    )
    conn.execute(
        "update narrative_event set participants=%s where id=%s",
        ([0, 1], old_event),
    )
    conn.execute(
        "update narrative_event set participants=%s where id=%s",
        ([0], recent_event),
    )
    put_text(
        conn, run_id, "event_narration", f"event:{old_event}",
        "In 50, settlement 0 was conquered by settlement 1.",
        {"year": 50, "type": "settlement_conquered"}, settlement=0,
    )
    true_recent = "In 450, settlement 0 adopted a new greeting form."
    put_text(
        conn, run_id, "event_narration", f"event:{recent_event}", true_recent,
        {"year": 450, "type": "trait_majority_gained"}, settlement=0,
    )
    conn.commit()
    before = conn.execute(
        "select year, type, settlement_id, other_id, participants, detail "
        "from narrative_event where run_id=%s order by id",
        (run_id,),
    ).fetchall()

    provider = MythProvider([
        [{"event_id": old_event, "text": "We remember their victory as a betrayal."}],
        [{"event_id": old_event, "text": "We remember our victory as deliverance."}],
    ])
    pass_ = FlavorPass(tiny_config(5, 6, 7), FlavorStore(conn), provider)
    voices = {0: fake_voice(0, 0), 1: fake_voice(1, 1)}

    written = pass_.generate_myths(run_id, voices, portrait_year=500)

    assert written == 3
    rows = {
        subject: (text, detail)
        for subject, text, detail in conn.execute(
            "select subject, text, detail from flavor_text "
            "where run_id=%s and kind='myth' order by subject",
            (run_id,),
        )
    }
    assert set(rows) == {
        f"myth:0:{old_event}", f"myth:1:{old_event}",
        f"myth:0:{recent_event}",
    }
    assert rows[f"myth:0:{recent_event}"][0] == true_recent
    assert rows[f"myth:0:{recent_event}"][1]["tier"] == "accurate"
    assert rows[f"myth:0:{old_event}"][1]["true_event_id"] == old_event
    assert rows[f"myth:1:{old_event}"][1]["source_subject"] == f"event:{old_event}"
    assert all(str(unnarrated_event) not in subject for subject in rows)
    assert conn.execute(
        "select year, type, settlement_id, other_id, participants, detail "
        "from narrative_event where run_id=%s order by id",
        (run_id,),
    ).fetchall() == before
    calls = len(provider.calls)
    assert pass_.generate_myths(run_id, voices, portrait_year=500) == 0
    assert len(provider.calls) == calls


@requires_database
def test_a_myth_retries_invented_names_and_dates_before_caching(conn):
    run_id = bare_run(conn, last_year=500)
    put_settlement(conn, run_id, 0)
    event_id = put_event(
        conn, run_id, 50, "settlement_conquered", 0, None, {"killed": 4}
    )
    conn.execute(
        "update narrative_event set participants=%s where id=%s",
        ([0], event_id),
    )
    true_text = "In 50, settlement 0 was conquered after a short battle."
    put_text(
        conn, run_id, "event_narration", f"event:{event_id}", true_text,
        {"year": 50, "type": "settlement_conquered"}, settlement=0,
    )
    conn.commit()
    provider = MythProvider([
        [{
            "event_id": event_id,
            "text": "In 999, Shath Granu defeated a new enemy."
        }],
        [{
            "event_id": event_id,
            "text": "They remember the conquest as a betrayal before the battle."
        }],
    ])
    pass_ = FlavorPass(
        tiny_config(5, 6, 7), FlavorStore(conn), provider
    )

    assert pass_.generate_myths(
        run_id, {0: fake_voice(0, 0)}, portrait_year=500
    ) == 1
    assert len(provider.calls) == 2
    assert "In 999, Shath Granu defeated a new enemy." in provider.calls[1]["prompt"]
    assert "do not repeat its wording or defects" in provider.calls[1]["prompt"]
    assert pass_.stats["myth_faults"] == 1
    assert any(
        "unsupplied name" in " ".join(item["faults"])
        and "number" in " ".join(item["faults"])
        for item in pass_.myth_rejections
    )
    assert conn.execute(
        "select text from flavor_text where run_id=%s and kind='myth'",
        (run_id,),
    ).fetchone()[0].startswith("They remember")


def test_a_myth_rejects_coined_terms_and_invented_labels(monkeypatch):
    monkeypatch.setattr("mores.flavor._dictionary", {
        "four", "walk", "away", "after", "hear", "they", "call", "conqueror", "others",
    })
    pass_ = FlavorPass(tiny_config(5, 6, 7), store=None, provider=FakeProvider())
    faults = pass_._myth_faults(
        "Four walked away after hearing prathila and flakhina. "
        "They called the conquerors ‘others’.",
        "In year 210, settlement 19 was founded from settlement 4.",
    )

    assert any("unsupplied name" in fault for fault in faults)
    assert "invented prose word: flakhina, prathila" in faults
    assert any("invented quoted label" in fault for fault in faults)


def test_a_myth_accepts_common_irregular_words_and_ordinary_starters():
    pass_ = FlavorPass(tiny_config(5, 6, 7), store=None, provider=FakeProvider())

    faults = pass_._myth_faults(
        "Only then began the songs they had heard. Soon they changed. "
        "Though some remained, others left.",
        "The songs were heard before the gathering began.",
    )

    assert faults == []

    assert pass_._myth_faults(
        "An elder remembered the gathering.",
        "The elder remembered the gathering.",
    ) == []

    faults = pass_._myth_faults(
        "Then there were fewer people, though they couldn't stay. "
        "Most became quiet and weren't asked to return. "
        "Seventeen followed Prithulvan's path as the elder oversaw them.",
        "In year 346, 17 people followed Prithulvan.",
    )

    assert faults == []


@requires_database
def test_remembered_render_is_separate_and_canonical_files_do_not_change(
    conn, tmp_path
):
    from mores.render import render_remembered

    run_id = named_world(conn)
    canonical = tmp_path / "settlements"
    render_settlements(conn, run_id, str(canonical))
    before = {
        path.name: path.read_bytes()
        for path in canonical.glob("settlement-*.md")
    }
    conn.execute(
        "insert into flavor_text "
        "(run_id, kind, subject, text, detail, settlement_id, model, prompt_sha) "
        "values (%s, 'myth', 'myth:0:17', %s, %s, 0, 'fake', '')",
        (
            run_id,
            "They remember the defeat as a betrayal by oath-breakers.",
            Jsonb({
                "tier": "drifted",
                "true_event_id": 17,
                "event_year": 200,
                "event_type": "settlement_conquered",
                "portrait_year": 500,
                "source_subject": "event:17",
            }),
        ),
    )
    conn.commit()

    written = render_remembered(conn, run_id, str(canonical / "remembered"))

    assert written == 3
    remembered = canonical / "remembered" / "settlement-0.md"
    assert remembered.exists()
    text = remembered.read_text()
    assert "# Remembered history" in text
    assert "This is not the canonical chronicle" in text
    assert "They remember the defeat as a betrayal" in text
    assert "drifted" in text
    assert {
        path.name: path.read_bytes()
        for path in canonical.glob("settlement-*.md")
    } == before


@requires_database
def test_cli_remember_reports_generates_status_and_forgets(
    conn, monkeypatch, capsys
):
    run_id = bare_run(conn, last_year=500)
    put_settlement(conn, run_id, 0)
    event_id = put_event(
        conn, run_id, 50, "settlement_conquered", 0, None, {"killed": 4}
    )
    conn.execute(
        "update narrative_event set participants=%s where id=%s",
        ([0], event_id),
    )
    put_text(
        conn, run_id, "event_narration", f"event:{event_id}",
        "In 50, settlement 0 survived a conquest.",
        {"year": 50, "type": "settlement_conquered"}, settlement=0,
    )
    FlavorStore(conn).save_voice(run_id, fake_voice(0, 0), "fake", "")
    conn.commit()
    monkeypatch.setenv("MORES_DATABASE_URL", os.environ["MORES_TEST_DATABASE_URL"])
    provider = MythProvider([[
        {"event_id": event_id, "text": "We remember survival as a sacred victory."}
    ]])
    monkeypatch.setattr("mores.providers.build", lambda cfg: provider)
    monkeypatch.setattr("builtins.input", lambda prompt: "n")

    assert main([
        "flavor", "remember", "--run-id", str(run_id), "--year", "500"
    ]) == 0
    assert "to remember" in capsys.readouterr().out
    assert not conn.execute(
        "select exists(select 1 from flavor_text where run_id=%s and kind='myth')",
        (run_id,),
    ).fetchone()[0]

    assert main([
        "flavor", "remember", "--run-id", str(run_id), "--year", "500", "--yes"
    ]) == 0
    output = capsys.readouterr().out
    assert "remembered 1 event" in output
    assert len(provider.calls) == 1

    assert main(["flavor", "status", "--run-id", str(run_id)]) == 0
    assert "myths" in capsys.readouterr().out
    assert main([
        "flavor", "forget", "--run-id", str(run_id),
        "--kinds", "myth", "--yes",
    ]) == 0
    assert "1 myth(s)" in capsys.readouterr().out


@requires_database
def test_cli_render_remembered_writes_both_surfaces(conn, tmp_path, monkeypatch):
    run_id = named_world(conn)
    conn.execute(
        "insert into flavor_text "
        "(run_id, kind, subject, text, detail, settlement_id, model, prompt_sha) "
        "values (%s, 'myth', 'myth:0:17', 'Remembered account.', %s, 0, 'fake', '')",
        (
            run_id,
            Jsonb({
                "tier": "drifted", "true_event_id": 17,
                "event_year": 200, "event_type": "settlement_conquered",
                "portrait_year": 500, "source_subject": "event:17",
            }),
        ),
    )
    conn.commit()
    monkeypatch.setenv("MORES_DATABASE_URL", os.environ["MORES_TEST_DATABASE_URL"])
    out = tmp_path / "settlements"

    assert main([
        "render", "--run-id", str(run_id), "--out", str(out), "--remembered"
    ]) == 0

    assert (out / "settlement-0.md").exists()
    assert (out / "index.md").exists()
    assert (out / "remembered" / "settlement-0.md").exists()
