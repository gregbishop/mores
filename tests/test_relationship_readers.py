"""Named personal evidence is exact, temporal and distinct from invented motive."""
from copy import deepcopy

from mores import causality, life, relationships
from mores.life_narrative import sentence, RELATIONSHIP_TYPES
from mores.narrative import NarrativeEvent
from mores.place_names import PlaceNames
from mores.story_selection import LIFE_WEIGHTS, life_turning
from mores.workshop_life import project_life
from .test_relationships import world


def event(type_, **detail):
    return dict(run_id=7, event_id=9, year=0, type=type_, trigger='life', settlement=0, other=None,
                detail={'model':'life-v1', 'relationship_model':'relationships-v1', 'person':0,
                        'other_person':1, 'agents':[0,1], **detail})


def test_all_relationship_kinds_have_story_weights_but_only_consequences_anchor():
    assert RELATIONSHIP_TYPES <= LIFE_WEIGHTS.keys()
    for kind in RELATIONSHIP_TYPES - {'loyalty_choice','partnership_ended'}:
        assert not life_turning(event(kind))
    assert not life_turning(event('loyalty_choice', changed=False))
    assert life_turning(event('loyalty_choice', changed=True))
    assert not life_turning(event('partnership_ended', reason='changed eligibility'))
    assert life_turning(event('partnership_ended', reason='death'))


def test_personal_loss_and_changed_loyalty_can_supply_an_actual_character_arc(monkeypatch):
    from .test_life_stories import life_event
    from .test_autopilot_stories import report
    loss=life_event(1,1,'partnership_ended',agents=[42,43],person=42,other_person=43,reason='death',relationship_model='relationships-v1')
    choice=life_event(2,2,'loyalty_choice',agents=[42,44],person=42,other_person=44,changed=True,
                      decision='occupation',ordinary='neutral',chosen='resist',relationship_model='relationships-v1')
    result=report(monkeypatch,[loss,choice])
    assert result['candidates'][0]['readiness']=='ready_for_preparation'
    assert 42 in result['candidates'][0]['people']


def test_memory_why_exposes_feelings_as_indices_and_names_without_causal_percentages():
    raw = event('personal_memory', kind='conquest_association',
                before={'trust':0., 'affection':0., 'grievance':0.},
                after={'trust':-.35, 'affection':0., 'grievance':.35},
                basis='Recorded personal blame; command responsibility is unproven.')
    before = deepcopy(raw)
    names = PlaceNames(7, people={0:'Mira', 1:'Tarn'})
    result = names.project(causality.explain(raw), 0)
    assert 'Mira' in result['summary'] and 'Tarn' in result['summary']
    assert 'does not establish who ordered' in result['summary']
    assert result['contributions'] == []
    feelings = result['mechanisms']
    assert {row['unit'] for row in feelings} == {'model index'}
    assert next(row for row in feelings if row['label']=='Trust')['after'] == -.35
    assert raw == before


def test_relationship_census_links_only_unique_same_run_sources_and_filters_future_memories():
    sim = world(); relationships.contact(sim,0,1)
    source = sim.events.life[-1]['detail']['key']
    relationships.remember(sim,0,1,'help',source,trust=.24)
    payload = life.payload(sim); original = deepcopy(payload)
    records = [{**raw, 'run_id':7, 'event_id':i+1} for i,raw in enumerate(sim.events.life)]
    names = PlaceNames(7, people={0:'Mira',1:'Tarn'})
    output = project_life(payload, records, names, 7, 0)
    person = next(row for row in output['settlements'][0]['relationships'] if row['person']==0)
    assert person['label']=='Mira'
    connection = person['connections'][0]
    assert connection['label']=='Tarn' and connection['facts'][0]['value']==.24
    memory = connection['memories'][0]
    assert memory['event']['citation']['run_id']==7 and memory['related_events']
    duplicate = [*records, {**records[-1], 'event_id':999}]
    ambiguous = project_life(payload, duplicate, names, 7, 0)
    m = ambiguous['settlements'][0]['relationships'][0]['connections'][0]['memories'][0]
    assert records[-1]['event_id'] not in [e['event_id'] for e in [m['event'], *m['related_events']] if e]
    assert payload == original


def test_story_title_names_a_later_founded_focus_at_its_first_actual_event():
    from mores import autopilot_stories
    from .test_life_stories import life_event
    earlier=life_event(1,10,'household_fled',0,1,agents=[42],reason='hunger')
    later=life_event(2,20,'household_returned',2,1,agents=[42])
    last=life_event(3,21,'household_hunger',2,None,agents=[42],deficit_years=2,nutrition=.4)
    loss=life_event(4,21,'partnership_ended',2,None,agents=[42,43],reason='death')
    names=PlaceNames(7,{0:[(0,'Wetbank')],1:[(0,'Red Fen')],2:[(15,'New Quay'),(22,'Later Quay')]},founded={0:0,1:0,2:15})
    values=[earlier,later,last,loss]
    candidate=autopilot_stories._candidate(7,values,values)
    assert candidate['title'].startswith('Settlement 2:') and candidate['title_year']==20
    projected=names.project(candidate,10)
    assert projected['title'].startswith('New Quay:')
    assert projected['settlement_names']==['Wetbank','Red Fen','New Quay']
    assert projected['year_from']==10 and projected['year_to']==21
