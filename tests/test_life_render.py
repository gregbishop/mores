"""Saved census prose keeps dates, actual people and exact source references."""
from copy import deepcopy
from pathlib import Path

from mores import render
from mores.place_names import PlaceNames


def census():
    return {'id':0, 'population':12, 'alive':True,
        'households':{'population':12,'hungry':4,'displaced':2,'nutrition':.8,
            'groups':[{'id':8,'members':[42,43],'nutrition':.4,'deficit_years':5,
                'displaced':2,'locations':[0],'home':1,'hunger_key':'life:9:0:household_hunger:1',
                'flight_keys':{},'blocked_returns':{},'last_move_key':None}]},
        'governance':{'leader':42,'since':8,'event_key':'life:8:0:leader_chosen:0','dispute':None,
            'occupation':{'occupier':1,'since':None,'observed_year':7,
                'event_key':'life:7:0:occupation_observed:0','tribute':2.,
                'tribute_event_key':None,'resisters':[42],'collaborators':[43]}},
        'obligations':{'debts':[{'id':3,'status':'overdue','balance':4.,'debtor':0,
            'creditor':1,'event_key':'life:9:0:debt_overdue:0'}]},
        'construction':{'project':{'label':'Granary','status':'active','stages':2.,
            'total_stages':6,'event_key':'life:10:0:project_progressed:0'},'structures':[]}}


def test_latest_census_section_names_people_and_places_and_links_exact_events():
    value = census(); before = deepcopy(value)
    names = PlaceNames(7,{0:[(0,'Wetbank')],1:[(0,'Red Fen')]},people={42:'Mira'})
    sources = {'life:8:0:leader_chosen:0':(51,8,0,17),
               'life:9:0:household_hunger:1':(52,9,0,17)}
    text = '\n'.join(render._life_section(value,10,names,render.RenderTarget(Path('/private/tmp/unused-life-render'),17),sources))
    assert 'Census year 10' in text
    assert 'Leader: Mira' in text and 'since year 8' in text
    assert '4 hungry' in text and '2 displaced' in text
    assert '4 person-years' in text and 'Red Fen' in text
    assert 'Granary' in text and '2 of 6' in text
    assert 'first observed in year 7' in text
    assert 'settlement-0#^event-51' in text and 'run 17, event 51' in text
    assert 'source unavailable' in text
    assert 'household 8' not in text and 'led by' not in text
    assert value == before


def test_disabled_or_absent_components_do_not_invent_current_lives():
    names=PlaceNames(7)
    target=render.RenderTarget(Path('/private/tmp/unused-life-render'),17)
    assert render._life_section(None,10,names,target,{}) == []
    value={'id':0,'population':0,'alive':False,'households':None,'governance':None,
           'obligations':None,'construction':None}
    text='\n'.join(render._life_section(value,10,names,target,{}))
    assert '0 residents' in text and 'Leader:' not in text
    assert 'No recorded' not in text  # absence is not a fabricated observation
