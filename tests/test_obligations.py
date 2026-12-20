"""Grain aid is finite, accountable, and independent of individual leadership."""
from copy import deepcopy
from types import SimpleNamespace

import numpy as np
import pytest

from mores import obligations


def world():
    cfg = SimpleNamespace(run=SimpleNamespace(seed=7),
        life=SimpleNamespace(enabled=True, obligations_enabled=True, construction_enabled=False,
            aid_capacity=.5, aid_distance=16., loan_term=2, debt_grace=1),
        trade=SimpleNamespace(enabled=False))
    sim = SimpleNamespace(cfg=cfg, year=0, st=SimpleNamespace(n=3, alive=np.ones(3,dtype=bool),
        x=np.array([0., 4., 8.]), y=np.zeros(3)), life={}, events=SimpleNamespace(life=[]))
    sim.settlement_counts = lambda: np.array([10,10,10])
    sim.life['obligations'] = obligations.initialize(sim)
    return sim


def emitter(sim, sid, kind, detail, *, phase='after_harvest', other=None):
    key = f'life:{sim.year}:{sid}:{kind}:{len(sim.events.life)}'
    sim.events.life.append({'year': sim.year, 'settlement':sid, 'other':other,
                            'type':kind,'detail':{**detail,'key':key}})
    return key


def test_simultaneous_gifts_keep_donor_need_and_account_for_transport_loss(monkeypatch):
    sim=world(); monkeypatch.setattr(obligations,'_emit',emitter)
    for row in sim.life['obligations']['settlements'].values(): row['aid_kind']='gift'
    sim.year=1
    before=np.array([30.,0.,0.])
    result=obligations.exchange(sim,np.arange(3),before,np.full(3,10.))
    assert result['available'][0]>=10
    assert result['available'][1]>0 and result['available'][2]>0
    assert before.sum()==pytest.approx(result['available'].sum()+result['losses'].sum())
    assert result['exports'].sum()==pytest.approx(result['imports'].sum()+result['losses'].sum())
    np.testing.assert_array_equal(before,[30.,0.,0.])
    assert not sim.life['obligations']['debts']
    assert all(event['type']=='grain_gift' for event in sim.events.life)
    obligations.validate(sim)


def test_loan_repayment_reduces_only_food_delivered_and_shares_capacity(monkeypatch):
    sim=world(); monkeypatch.setattr(obligations,'_emit',emitter)
    sim.life['obligations']['settlements'][0]['aid_kind']='loan'
    sim.year=1
    lent=obligations.exchange(sim,np.arange(3),np.array([30.,0.,10.]),np.full(3,10.))
    debt=sim.life['obligations']['debts'][0]
    assert debt['principal']==pytest.approx(lent['loans_received'][1])
    before=debt['balance']
    sim.year=2
    paid=obligations.exchange(sim,np.arange(3),np.array([10.,30.,10.]),np.full(3,10.))
    assert before-debt['balance']==pytest.approx(paid['repayments_received'][0])
    assert paid['exports'][1]<=10*sim.cfg.life.aid_capacity
    assert debt['creditor']==0 and debt['debtor']==1
    obligations.validate(sim)


def test_default_and_explicit_forgiveness_move_no_food(monkeypatch):
    sim=world(); monkeypatch.setattr(obligations,'_emit',emitter)
    sim.life['obligations']['settlements'][0].update(aid_kind='loan',forgive=True)
    sim.year=1
    obligations.exchange(sim,np.arange(3),np.array([30.,0.,10.]),np.full(3,10.))
    for year in range(2,6):
        sim.year=year
        result=obligations.exchange(sim,np.arange(3),np.full(3,10.),np.full(3,10.))
        assert result['available'].sum()==30
    kinds={e['type'] for e in sim.events.life}
    assert {'debt_overdue','debt_defaulted','debt_forgiven'}<=kinds
    assert sim.life['obligations']['debts'][0]['status']=='forgiven'
    assert sim.life['obligations']['debts'][0]['balance']==0


def test_dead_remote_and_self_parties_cannot_receive_aid(monkeypatch):
    sim=world(); monkeypatch.setattr(obligations,'_emit',emitter)
    sim.st.alive[1]=False; sim.st.x[2]=100.
    sim.year=1
    result=obligations.exchange(sim,np.arange(3),np.array([30.,0.,0.]),np.full(3,10.))
    assert not result['exports'].any()
    assert not result['imports'].any()


def test_malformed_debt_is_rejected(monkeypatch):
    sim=world(); monkeypatch.setattr(obligations,'_emit',emitter)
    sim.life['obligations']['settlements'][0]['aid_kind']='loan'; sim.year=1
    obligations.exchange(sim,np.arange(3),np.array([30.,0.,10.]),np.full(3,10.))
    sim.life['obligations']['debts'][0]['balance']=float('nan')
    with pytest.raises(ValueError): obligations.validate(sim)


def test_abandoned_creditor_cannot_make_forgiveness_choice(monkeypatch):
    sim=world(); monkeypatch.setattr(obligations,'_emit',emitter)
    sim.life['obligations']['settlements'][0].update(aid_kind='loan',forgive=True)
    sim.year=1
    obligations.exchange(sim,np.arange(3),np.array([30.,0.,10.]),np.full(3,10.))
    debt=sim.life['obligations']['debts'][0]
    sim.st.alive[0]=False
    for year in range(2,8):
        sim.year=year
        obligations.exchange(sim,np.arange(3),np.full(3,10.),np.full(3,10.))
    assert debt['status']=='defaulted' and debt['balance']>0
    assert not any(e['type']=='debt_forgiven' for e in sim.events.life)


@pytest.mark.parametrize('field,value', [('source_key','life:1:0:grain_loan:0'),
    ('event_key','life:99:1:grain_loan:0'),('principal',0.),('due',1)])
def test_claim_checkpoint_rejects_false_sources_and_impossible_amounts(monkeypatch,field,value):
    sim=world(); monkeypatch.setattr(obligations,'_emit',emitter)
    sim.life['obligations']['settlements'][0]['aid_kind']='loan'; sim.year=1
    obligations.exchange(sim,np.arange(3),np.array([30.,0.,10.]),np.full(3,10.))
    sim.life['obligations']['debts'][0][field]=value
    with pytest.raises(ValueError): obligations.validate(sim)


def test_repayments_and_new_gifts_share_both_route_and_donor_capacity(monkeypatch):
    sim=world(); monkeypatch.setattr(obligations,'_emit',emitter)
    sim.life['obligations']['settlements'][0]['aid_kind']='loan'; sim.year=1
    obligations.exchange(sim,np.arange(3),np.array([30.,0.,10.]),np.full(3,10.))
    sim.life['obligations']['settlements'][1]['aid_kind']='gift'; sim.year=2
    before=np.array([0.,30.,0.])
    result=obligations.exchange(sim,np.arange(3),before,np.full(3,10.))
    assert result['repayments_sent'][1]>0 and result['gifts_sent'][1]>0
    assert result['exports'][1]<=5.+1e-10
    assert sum(t['sent'] for t in result['transfers'] if {t['source'],t['target']}=={0,1})<=4.+1e-10
    assert before.sum()==pytest.approx(result['available'].sum()+result['losses'].sum())
    obligations.validate(sim)


def test_deadlines_continue_without_observed_food_and_never_invent_payments(monkeypatch):
    sim=world();monkeypatch.setattr(obligations,'_emit',emitter)
    sim.life['obligations']['settlements'][0].update(aid_kind='loan',forgive=True)
    sim.year=1
    obligations.exchange(sim,np.arange(3),np.array([30.,0.,10.]),np.full(3,10.))
    debt=sim.life['obligations']['debts'][0];principal=debt['principal']
    sim.ecology=None
    for year in range(2,8):
        sim.year=year;obligations.advance_without_food(sim)
        count=len(sim.events.life);obligations.advance_without_food(sim)
        assert len(sim.events.life)==count
    assert debt['status']=='defaulted' and debt['balance']==principal
    assert debt['paid']==debt['forgiven']==0.
    assert {'debt_overdue','debt_defaulted'}<={event['type'] for event in sim.events.life}
    assert all(row['imports']==row['exports']==0 for row in sim.life['obligations']['settlements'].values())
    obligations.validate(sim)
