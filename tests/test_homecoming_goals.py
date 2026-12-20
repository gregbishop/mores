"""A persistent intention must change actual movement and retain its evidence."""
from copy import deepcopy
from dataclasses import replace

import numpy as np
import pytest

from mores import checkpoint, households, life
from mores.engine import Simulation, YearEvents
from .test_life_checkpoint import life_config


def displaced(*, enabled=True, patience=20):
    cfg = life_config(True)
    cfg = replace(cfg, life=replace(cfg.life, homecoming_enabled=enabled,
        homecoming_wait_years=2, homecoming_patience=patience, return_years=8,
        relationships_enabled=False, construction_enabled=False),
        migration=replace(cfg.migration, rate=0.))
    sim = Simulation(cfg)
    sim.field = None
    sim.st.x[:4], sim.st.y[:4] = [0., 6., 12., 18.], [0., 0., 0., 0.]
    sim._refresh_geometry()
    homes = sim.life['households']
    party = np.flatnonzero(homes['membership'] == 0)
    sim.year = 1
    sim.life['year'] = 1
    sim.events = YearEvents(year=1)
    households._move(sim, 0, party, 0, 1, 'hunger', [])
    households.finish_year(sim)
    return sim, party


def advance_movement(sim, year, *, home_support=1., host_support=1.):
    sim.year = year
    sim.life['year'] = year
    sim.events = YearEvents(year=year)
    for sid, row in sim.ecology.settlements.items():
        row['food_support'] = home_support if sid == 0 else host_support
    households.movement(sim)
    return getattr(sim.events, 'life', [])


def goal(sim):
    return next(iter(sim.life['homecoming']['goals'].values()))


def test_goal_changes_actual_return_timing_and_conserves_resources():
    active, party = displaced()
    ordinary, old_party = displaced(enabled=False)
    sums = lambda s: (float(s.st.wealth.sum()),
        sum(r['food_reserves'] for r in s.ecology.settlements.values()),
        sum(r['livestock'] for r in s.ecology.settlements.values()))
    before, rng = sums(active), deepcopy(active.rng.bit_generator.state)
    started = goal(active)['started_key']
    advance_movement(active, 2)
    assert goal(active)['status'] == 'active'
    events = advance_movement(active, 3)
    advance_movement(ordinary, 3)
    assert np.all(active.pop.settlement[party] == 0)
    assert np.all(ordinary.pop.settlement[old_party] == 1)
    assert goal(active)['status'] == 'returned'
    decision = next(e for e in events if e['type'] == 'homecoming_decision')
    assert decision['detail']['choice'] == 'return'
    assert decision['detail']['ordinary'] == 'wait'
    assert decision['detail']['changed'] is True
    returned = next(e for e in events if e['type'] == 'household_returned')
    assert any(link['source_key'] == decision['detail']['key'] for link in returned['detail']['links'])
    assert goal(active)['started_key'] == started
    assert sums(active) == pytest.approx(before)
    assert active.rng.bit_generator.state == rng


def test_unsafe_home_persists_then_safe_exile_can_become_a_new_home():
    sim, party = displaced(patience=4)
    start = goal(sim)['started_key']
    for year in (2, 3, 4):
        advance_movement(sim, year, home_support=.2)
        assert goal(sim)['status'] == 'active'
        assert goal(sim)['started_key'] == start
    events = advance_movement(sim, 5, home_support=.2)
    assert goal(sim)['status'] == 'settled'
    assert np.all(sim.pop.settlement[party] == 1)
    assert np.all(sim.life['households']['refuge_origin'][party] == -1)
    assert any(e['type'] == 'homecoming_decision' and e['detail']['choice'] == 'settle' for e in events)
    assert not any(e['type'] == 'household_returned' for e in events)


def test_dangerous_exile_never_counts_as_accepting_a_safe_new_home():
    sim, _ = displaced(patience=4)
    advance_movement(sim, 5, home_support=.2, host_support=.2)
    assert goal(sim)['status'] == 'active'
    assert not goal(sim)['settled']


def test_funded_work_can_still_delay_a_goal_driven_return(monkeypatch):
    sim, party = displaced()
    sim.pop.age[party] = 30
    monkeypatch.setattr(households, '_departure_restriction', lambda *args: {
        'source_key': 'life:2:1:project_started:0', 'reason': 'unfinished_project',
        'remaining_years': 2, 'labor_fraction': .12})
    for year in (3, 4):
        advance_movement(sim, year)
        assert np.all(sim.pop.settlement[party] == 1)
        assert goal(sim)['status'] == 'active'
    advance_movement(sim, 5)
    assert np.all(sim.pop.settlement[party] == 0)
    assert goal(sim)['status'] == 'returned'


def test_partial_return_and_death_do_not_invent_reunification():
    sim, party = displaced()
    sim.pop.settlement[party[0]] = 0
    households.finish_year(sim)
    assert goal(sim)['status'] == 'active'
    assert goal(sim)['returned'] == [int(party[0])]
    sim._record_deaths(party[1:])
    households.finish_year(sim)
    assert goal(sim)['status'] == 'returned'
    assert goal(sim)['lost'] == party[1:].tolist()
    assert goal(sim)['returned'] == [int(party[0])]
    other, people = displaced()
    other._record_deaths(people)
    households.finish_year(other)
    assert goal(other)['status'] == 'ended'
    assert not goal(other)['returned']


def test_goals_resume_exactly_and_enabled_state_cannot_be_missing():
    sim = Simulation(replace(life_config(True), life=replace(life_config(True).life,
        homecoming_enabled=True)))
    sim.run(5)
    restored, _, _ = checkpoint.loads(checkpoint.dumps(sim))
    for _ in range(5):
        assert checkpoint.encode(sim.step()) == checkpoint.encode(restored.step())
    assert checkpoint.encode(sim.life) == checkpoint.encode(restored.life)
    del restored.life['homecoming']
    with pytest.raises(ValueError, match='homecoming'):
        life.validate(restored)


def test_enabling_on_a_branch_starts_now_without_rewriting_old_history():
    sim = Simulation(life_config(False)); sim.run(3)
    active, _, _ = checkpoint.loads(checkpoint.dumps(sim), config_override=replace(
        sim.cfg, life=replace(sim.cfg.life, homecoming_enabled=True)))
    assert active.life['homecoming']['activated_at'] == 3
    assert active.life['homecoming']['goals'] == {}
    assert active.rng.bit_generator.state == sim.rng.bit_generator.state
    off, _, _ = checkpoint.loads(checkpoint.dumps(active), config_override=sim.cfg)
    assert 'homecoming' not in off.life


def test_a_returned_member_keeps_their_outcome_when_the_remaining_party_waits():
    sim, party = displaced()
    sim.year = 2
    households._move(sim, 0, party[:1], 1, 0, 'homecoming', [])
    households.finish_year(sim)
    original = goal(sim)
    original_key = original['id']
    sim.year = 3
    households._move(sim, 0, party[:1], 0, 2, 'hunger', [])
    households.finish_year(sim)
    assert sim.life['homecoming']['goals'][original_key]['returned'] == party[:1].tolist()
    assert len(sim.life['homecoming']['goals']) == 2


def test_return_restriction_cites_each_actual_displacement_episode(monkeypatch):
    sim, party = displaced()
    first_key = goal(sim)['id']
    sim.pop.age[party] = 30
    sim.year = 2
    households._move(sim, 0, party[:1], 1, 0, 'homecoming', [])
    households.finish_year(sim)
    sim.year = 3
    households._move(sim, 0, party[:1], 0, 2, 'hunger', [])
    households.finish_year(sim)
    monkeypatch.setattr(households, '_departure_restriction', lambda sim, origin, agents: {
        'source_key': f'life:3:{origin}:project_started:0', 'reason': 'unfinished_project',
        'remaining_years': 2, 'labor_fraction': .12})
    events = advance_movement(sim, 4)
    refusal = next(e for e in events if e['type'] == 'household_return_blocked' and e['settlement'] == 1)
    assert refusal['detail']['flight_key'] == first_key
