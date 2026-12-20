"""Personal stories require real pressure, people and recorded consequences."""
from copy import deepcopy

from mores import autopilot_stories as stories
from mores.story_selection import _saga_event_weight
from .test_autopilot_stories import event, report


def life_event(ident, year, type_, settlement=0, other=None, **detail):
    value = event(ident, year, type_, settlement, other,
                  key=f'life:{year}:{settlement}:{type_}:0', model='life-v1')
    value['detail'].update(detail)
    value['trigger'] = 'life'
    return value


def test_actual_household_people_connect_flight_refusal_and_homecoming(monkeypatch):
    hunger = life_event(1, 1, 'household_hunger', agents=[42,43], nutrition=.4, deficit_years=5)
    flight = life_event(2, 2, 'household_fled', 0, 1, agents=[42,43], reason='hunger', links=[
        {'source_key':hunger['detail']['key'],'relationship':'contributed_to','mechanism':'Actual hunger caused flight.'}])
    blocked = life_event(3, 10, 'household_return_blocked', 1, 0, agents=[42,43], adults=[42],
        blocked_until=12, remaining_years=2, labor_fraction=.12,
        links=[{'source_key':flight['detail']['key'],'relationship':'contributed_to','mechanism':'This actual displaced household sought return.'}])
    returned = life_event(4, 12, 'household_returned', 1, 0, agents=[42,43], links=[
        {'source_key':blocked['detail']['key'],'relationship':'contributed_to','mechanism':'The bounded restriction ended.'}])
    values = [hunger,flight,blocked,returned]
    original = deepcopy(values)
    candidate = report(monkeypatch, values)['candidates'][0]
    assert candidate['readiness'] == 'ready_for_preparation'
    assert candidate['people'] == [42,43]
    assert len(candidate['causal_links']) == 3
    assert any(link['people'] == [42,43] for link in candidate['connections'])
    assert all(item['detail']['agents'] == [42,43] for item in candidate['events'])
    assert values == original


def test_routine_progress_tribute_and_initial_leadership_do_not_create_a_ready_drama(monkeypatch):
    values = [life_event(1,1,'project_started',kind='granary'),
        life_event(2,2,'project_progressed',kind='granary',stages=2.,total_stages=6,labor_people_years=3.),
        life_event(3,3,'tribute_paid',amount=100000.),
        life_event(4,4,'leader_chosen',person=42,eligible=25)]
    candidate = report(monkeypatch, values)['candidates']
    assert not candidate or all(item['readiness'] == 'insufficient_evidence' for item in candidate)
    assert _saga_event_weight(life_event(8,8,'household_fled',agents=[42],reason='hunger')) > _saga_event_weight(values[2])


def test_household_number_and_sampled_principal_do_not_invent_a_person_connection():
    value = life_event(1, 1, 'household_fled', household=900, agents=[42,43], reason='hunger')
    value['principals'] = [{'agent':999,'settlement':0,'rank':1,'standing':1.,'age':40}]
    assert stories._people(value) == {42,43}


def test_centuries_old_household_source_is_explicit_background_with_its_own_citation():
    source = life_event(1,1,'household_fled',0,1,agents=[42,43],reason='hunger')
    blocked = life_event(2,100,'household_return_blocked',1,0,agents=[42,43],adults=[42],
        blocked_until=102, remaining_years=2, labor_fraction=.12,
        links=[{'source_key':source['detail']['key'],'relationship':'contributed_to','mechanism':'This recorded flight established the displaced household.'}])
    returned = life_event(3,102,'household_returned',1,0,agents=[42,43])
    candidate = stories._candidate(17,[blocked,returned],[source,blocked,returned])
    background = candidate['causal_sources'][0]
    assert background['event']['citation'] == {'run_id':17,'event_id':1}
    assert background['source_outside_window'] is True
    assert candidate['year_from'] == 100 and candidate['film_handoff']['event_ids'] == [2,3]
    assert 'unbroken' not in candidate['summary']


def test_starvation_weight_counts_actual_identified_dead_people():
    actual = life_event(1,1,'starvation_deaths',agents=[42,43],killed=200000)
    equivalent = life_event(2,1,'starvation_deaths',agents=[42,43],killed=2)
    assert stories._weight(actual) == stories._weight(equivalent)
