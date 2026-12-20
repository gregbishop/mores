"""Independent saved-life evidence checks reject broken resource/source claims."""
from copy import deepcopy

import pytest

from scripts.verify_life_evidence import annual_ledger, construction_ledger, event_evidence, verify_story
from scripts.verify_societies_evidence import EvidenceError


def food_rows():
    before={'settlements':[{'id':0,'food_reserves':20.},{'id':1,'food_reserves':0.}]}
    common={'food_produced':0.,'food_imports':0.,'food_exports':0.,'food_spoiled':0.,
            'food_consumed':5.,'festival_food_spent':0.,'storage_capacity':20.}
    after={'year':1,'settlements':[
        dict(common,id=0,food_reserves=10.,food_sent=4.,food_received=0.,
             aid_exports=4.,aid_imports=0.,aid_transport_loss=0.,festival_food_spent=1.),
        dict(common,id=1,food_reserves=0.,food_sent=0.,food_received=3.,
             aid_exports=0.,aid_imports=3.,aid_transport_loss=1.,food_consumed=3.)]}
    return before,after


def test_aid_loss_and_festival_are_accounted_once():
    before,after=food_rows(); annual_ledger(before,after)
    after['settlements'][1]['aid_transport_loss']=0.
    with pytest.raises(EvidenceError):annual_ledger(before,after)


def test_construction_stocks_cannot_appear_without_receipts_or_paid_procurement():
    before={'settlements':{0:{'materials':2.}}}
    after={'settlements':{0:{'materials':2.5,'materials_received':1.,'materials_purchased':0.,
        'materials_spent':.5,'wealth_spent':1.,'labor_penalty':.12}}}
    construction_ledger(before,after)
    after['settlements'][0]['materials']=4.
    with pytest.raises(EvidenceError):construction_ledger(before,after)


def event(ident,kind,detail,year=1):
    return {'run_id':4,'event_id':ident,'year':year,'type':kind,'settlement':0,'other':1,
            'detail':dict(key=f'life:{year}:0:{kind}:{ident}',**detail)}


def test_tribute_uses_full_simultaneous_batch_balance_not_outgoing_only():
    detail={'amount':4.,'balance_basis':'simultaneous annual tribute batch'}
    for role in ('source','recipient'):
        detail.update({role+'_before':100.,role+'_after':100.,role+'_incoming':4.,role+'_outgoing':4.})
    events=[event(1,'tribute_paid',detail),dict(event(2,'tribute_paid',detail),settlement=1,other=0)]
    assert event_evidence(events,4)['tribute_paid']==8.
    events[0]['detail']['source_after']=96.
    with pytest.raises(EvidenceError):event_evidence(events,4)


@pytest.mark.parametrize('damage',['cross_run','future_source','duplicate_source'])
def test_exact_source_evidence_rejects_wrong_scope_order_or_duplicate(damage):
    origin=event(1,'project_started',{})
    consequence=event(2,'project_stalled',{'links':[{'source_key':origin['detail']['key'],'relationship':'contributed_to'}]})
    events=[origin,consequence]
    if damage=='cross_run':origin['run_id']=5
    if damage=='future_source':origin['event_id']=3
    if damage=='duplicate_source':events.append(deepcopy(origin))
    with pytest.raises(EvidenceError):event_evidence(events,4)


def test_named_story_cannot_change_source_identity_or_leave_person_placeholders():
    from mores.place_names import PlaceNames
    source=event(1,'leader_chosen',{'person':8})
    names=PlaceNames(7)
    public={**source,'citation':{'run_id':4,'event_id':1},
            'detail':names.project(source['detail'],1),'text':'A named resident was chosen.'}
    report={'candidates':[{'title':'A difficult succession','events':[public]}]}
    verify_story(report,[source],names,4)
    public['text']='Person 8 was chosen.'
    with pytest.raises(EvidenceError):verify_story(report,[source],names,4)


def test_real_annual_replay_proves_saved_censuses_narrator_and_resource_balances():
    from dataclasses import replace
    from mores import community,ecology,life
    from mores.engine import Simulation
    from mores.narrative import NarrativeTracker
    from mores.workshop_ecology import EVENT_COLUMNS
    from scripts.verify_life_evidence import replay
    from .conftest import tiny_config
    cfg=tiny_config(3,4)
    cfg=replace(cfg,life=replace(cfg.life,enabled=True),community=replace(cfg.community,enabled=True),
        ecology=replace(cfg.ecology,enabled=True,society_enabled=True,grid_side=8),
        terrain=replace(cfg.terrain,generator='elevation'))
    sim=Simulation(cfg);narrator=NarrativeTracker(cfg)
    recorded=narrator.initial(sim)
    censuses={0:life.payload(sim)};landscapes={0:ecology.payload(sim)};communities={0:community.payload(sim)}
    for _ in range(12):recorded.extend(narrator.observe(sim,sim.step()))
    censuses[12]=life.payload(sim);landscapes[12]=ecology.payload(sim);communities[12]=community.payload(sim)
    events=[dict({key:list(e.participants) if key=='participants' else getattr(e,key)
                   for key in EVENT_COLUMNS if key!='event_id'},event_id=i+1,run_id=4) for i,e in enumerate(recorded)]
    # PostgreSQL's real column uses float32; text reads give its short decimal.
    import numpy as np
    for item in events:
        if item['magnitude'] is not None:
            item['magnitude']=float(str(np.float32(item['magnitude'])))
    event_evidence(events,4)
    assert replay(sim,narrator,censuses,landscapes,communities,events,guard=lambda:None)==12
    censuses[12]['settlements'][0]['population']+=1
    with pytest.raises(EvidenceError):replay(sim,narrator,censuses,landscapes,communities,events,guard=lambda:None)


def test_real_normalization_does_not_hide_changed_magnitude_or_json_facts():
    import numpy as np
    from mores.narrative import NarrativeEvent
    from scripts.verify_life_evidence import canonical_narrative
    source=NarrativeEvent(year=1,type='harvest_failure',trigger='ecology',settlement=0,
        magnitude=0.5357978712258903,detail={'before':1.,'after':0.4642021287741097})
    from dataclasses import replace
    stored=replace(source,magnitude=0.5357979)
    assert canonical_narrative(source)==canonical_narrative(stored)
    changed=replace(stored,magnitude=float(np.nextafter(np.float32(stored.magnitude),np.float32(1.))))
    assert canonical_narrative(source)!=canonical_narrative(changed)
    changed=replace(stored,detail={**stored.detail,'after':stored.detail['after']+1e-12})
    assert canonical_narrative(source)!=canonical_narrative(changed)
