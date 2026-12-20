from copy import deepcopy

from mores import life
from mores.autopilot_stories import _select, _candidate
from mores.place_names import PlaceNames
from mores.workshop_life import project_life
from .test_homecoming_goals import displaced, advance_movement, goal


def history():
    sim, party = displaced()
    events = list(sim.events.life)
    events += advance_movement(sim, 2, home_support=.2)
    events += advance_movement(sim, 3)
    records = [{**event, 'event_id': i+1, 'run_id': 7, 'trigger': 'life',
                'participants': [], 'principals': [], 'causes': {}}
               for i, event in enumerate(events)]
    return sim, party, records


def test_named_reader_keeps_the_goal_and_its_choices_in_order():
    sim, party, events = history()
    names = PlaceNames(7, people={int(party[0]): 'Mira'})
    payload = life.payload(sim); before = deepcopy(payload)
    projected = project_life(payload, events, names, 7, 3)
    item = projected['settlements'][0]['homecoming'][0]
    assert 'Mira' in item['label']
    assert item['status'] == 'Members returned home'
    assert [step['choice'] for step in item['connections']] == ['wait', 'return']
    assert all(step['event']['citation']['run_id'] == 7 for step in item['connections'])
    assert payload == before
    later = project_life(payload, events, names, 7, 10)
    assert later['settlements'][0]['homecoming'][0]['year'] == 3


def test_story_follows_the_exact_goal_and_retains_the_quiet_wait():
    sim, _, events = history()
    unrelated = {**events[0], 'event_id': 100, 'year': 2,
        'type': 'settlement_conquered', 'detail': {'killed': 500}}
    selected, _, _ = _select(7, [*events, unrelated], 5, 50, None)
    candidate = selected[0]
    assert candidate['homecoming']['id'] == goal(sim)['id']
    assert candidate['homecoming']['status'] == 'returned'
    assert 'homecoming_decision' in [event['type'] for event in candidate['events']]
    assert any(event['detail'].get('choice') == 'wait' for event in candidate['events'])
    assert 100 not in candidate['film_handoff']['event_ids']
    assert candidate['readiness'] == 'ready_for_preparation'


def test_an_unfinished_goal_is_never_reported_as_a_return():
    sim, _ = displaced()
    events = list(sim.events.life) + advance_movement(sim, 2, home_support=.2)
    records = [{**event, 'event_id': i+1, 'run_id': 7, 'trigger': 'life',
                'participants': [], 'principals': [], 'causes': {}} for i,event in enumerate(events)]
    candidate = _candidate(7, records, records)
    assert candidate['homecoming']['status'] == 'active'
    assert candidate['readiness'] == 'insufficient_evidence'


def test_a_long_wait_does_not_crowd_the_intention_out_of_its_story():
    _, _, events = history()
    wait = next(event for event in events if event['detail'].get('choice') == 'wait')
    # Synthetic repeated census decisions exercise the bounded editor, not the sim.
    repeated = []
    for year in range(3, 25):
        item = deepcopy(wait)
        item.update(year=year, event_id=100+year)
        item['detail']['key'] = f'life:{year}:1:homecoming_decision:0'
        repeated.append(item)
    for event in events:
        if event['year'] == 3:
            event['year'] = 25
            event['event_id'] += 200
    selected, _, _ = _select(7, [*events, *repeated], 1, 50, None)
    arc = selected[0]
    assert 'homecoming_started' in [event['type'] for event in arc['events']]
    assert sum(event['detail'].get('choice') == 'wait' for event in arc['events']) == 1
    assert next(event for event in arc['events'] if event['detail'].get('choice') == 'wait')['role'] == 'decision'
