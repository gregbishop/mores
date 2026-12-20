"""story fact-sheet selection — pure logic, no db, no model.

a 5000-year war-heavy world put 1,766 events into one documentary
section's window; the uncapped fact sheet became a prompt so large that
gemma's prompt processing outlived the provider timeout, twice. the fix:
a section's fact sheet carries the heaviest `cap` events, chronology
restored — the pivotal event is by definition the heaviest, so the
section's anchor always survives.
"""

from __future__ import annotations

from mores.flavor import select_story_events


def event(year, killed=0, type_="flood", id_=None):
    return {"id": id_ or year, "year": year, "type": type_,
            "detail": {"killed": killed}}


def test_under_the_cap_nothing_changes():
    events = [event(1), event(2), event(3)]
    assert select_story_events(events, cap=10) == events


def test_the_heaviest_survive_and_chronology_is_restored():
    events = [
        event(100, killed=1),
        event(200, killed=90),
        event(300, killed=2),
        event(400, killed=50, type_="settlement_conquered"),
        event(500, killed=0),
    ]
    kept = select_story_events(events, cap=2)
    assert [e["year"] for e in kept] == [200, 400], (
        "the two heaviest events, back in year order"
    )


def test_the_pivotal_event_always_survives_the_cut():
    events = [event(y, killed=y % 7) for y in range(1, 300)]
    events.append(event(150, killed=9000, type_="settlement_conquered", id_="pivot"))
    kept = select_story_events(events, cap=50)
    assert any(e["id"] == "pivot" for e in kept)
    assert len(kept) == 50
    years = [e["year"] for e in kept]
    assert years == sorted(years)


def test_a_zero_cap_means_uncapped():
    events = [event(y) for y in range(40)]
    assert select_story_events(events, cap=0) == events


def test_the_age_rules_the_section_fact_sheet():
    """narration must modernize with the eras: each section's facts open
    with THE AGE lines carrying the ladder's world and vocabulary."""
    from mores.config import AdvancementCfg, EraCfg
    from mores.flavor import FlavorPass

    class Store:
        def era_timeline(self, run_id, settlement):
            return [(700, "the age of kilns"), (1450, "the age of iron")]

    pass_ = FlavorPass.__new__(FlavorPass)
    pass_.store = Store()

    class Cfg:
        advancement = AdvancementCfg(eras=(
            EraCfg(name="the mudbrick age", style="mud huts", vocabulary="clay"),
            EraCfg(name="the age of kilns", style="fired-brick town", vocabulary="bronze"),
            EraCfg(name="the age of iron", style="walled iron town", vocabulary="forge"),
        ))
    pass_.cfg = Cfg()

    lines = pass_._eras_of_span(1, 4, span_from=1000, span_to=2000)
    assert len(lines) == 2
    assert "the age of kilns" in lines[0] and "fired-brick town" in lines[0]
    assert "THE AGE from year 1450" in lines[1] and "forge" in lines[1]
    early = pass_._eras_of_span(1, 4, span_from=0, span_to=600)
    assert len(early) == 1 and "the mudbrick age" in early[0]


def test_saga_weight_puts_blood_above_headcounts():
    """the saga's first draft dramatized fashion trends: a custom with
    14,366 practitioners outweighed a massacre of 34 by 400x under the
    story weight. in a war drama, blood and oaths always outrank customs."""
    from mores.flavor import _saga_event_weight as w

    massacre = {"type": "settlement_conquered", "detail": {"killed": 34}}
    fashion = {"type": "trait_majority_gained",
               "detail": {"peak_practitioners": 14366}}
    betrayal = {"type": "alliance_broken", "detail": {"years_held": 7}}
    pact = {"type": "marriage_alliance", "detail": {}}
    assert w(massacre) > w(fashion) * 10
    assert w(betrayal) > w(fashion)
    assert w(massacre) > w(betrayal) > w(pact) > w(fashion)


def test_saga_call_names_are_short_and_distinct():
    """the naming pass escapes collisions by growing tails, so a cast's
    full names are 70-character near-twins; the saga calls them by the
    shortest mutually distinct leading segments."""
    from mores.flavor import FlavorPass

    fulls = [
        "Klurafi-praki Iliu Gruthani-shluti-bzili-thlava-klupa-phlavi",
        "Klurafi-praki Iliu Gruthani-shluti-bzili-thlava-klupa-flavi",
        "Sturafi-phlura Drani-sthavi Iliu Gruti-klupa",
    ]
    shorts = FlavorPass.saga_call_names(fulls)
    assert len(set(shorts)) == 3
    assert shorts[2].startswith("Sturafi")
    assert all(len(s) < len(f) for s, f in zip(shorts, fulls))
