from copy import deepcopy

from mores import causality, knowledge, life
from mores.life_narrative import KNOWLEDGE_TYPES
from mores.place_names import PlaceNames
from mores.story_selection import LIFE_WEIGHTS, life_turning
from mores.workshop_life import project_life
from .test_knowledge import simulation, incident


def test_named_reader_separates_belief_from_fact_and_keeps_exact_sources(monkeypatch):
    sim=simulation(knowledge_distortion=1.)
    sim.pop.age[:10]=25
    key=incident(sim);sim.year=1;sim.life['year']=1;knowledge.begin_year(sim)
    monkeypatch.setattr(knowledge,'roll',lambda *args:0.)
    knowledge.transmit(sim,1,2,key)
    payload=life.payload(sim);original=deepcopy(payload)
    events=[{**event,'run_id':7,'event_id':i+1} for i,event in enumerate(sim.events.life)]
    names=PlaceNames(7,people={0:'Mira',1:'Tarn',2:'Neris',3:'Tolan'})
    result=project_life(payload,events,names,7,1)
    observer=next(p for p in result['settlements'][0]['knowledge'] if p['person']==2)
    assert observer['label']=='Neris'
    report=observer['connections'][0]
    assert report['status']=='Unverified report'
    assert any('Mira' in text and 'Recorded fact' in text for text in report['notes'])
    assert report['event']['type']=='personal_accusation'
    assert report['related_events']
    assert payload==original
    why=names.project(causality.explain(events[-1]),1)
    assert 'hearsay' in why['summary'] and 'Neris' in why['summary']
    assert any(m['label']=='Personal confidence' and m['unit']=='model index' for m in why['mechanisms'])


def test_only_actual_correction_anchors_a_story():
    assert KNOWLEDGE_TYPES <= LIFE_WEIGHTS.keys()
    for kind in KNOWLEDGE_TYPES:
        assert not life_turning({'type':kind,'detail':{'agents':[1,2],'changed':False}})
    assert life_turning({'type':'knowledge_revealed','detail':{'agents':[1,2],'changed':True}})
