"""Built water and storage services affect finite food even without policy agents."""
from dataclasses import replace
import numpy as np
import pytest

from mores import checkpoint, ecology, subsistence, life
from mores.engine import Simulation, YearEvents
from .test_life_checkpoint import life_config


def pair(monkeypatch,kind):
    cfg=life_config(True)
    cfg=replace(cfg,ecology=replace(cfg.ecology,society_enabled=False),
        community=replace(cfg.community,enabled=False),life=replace(cfg.life,obligations_enabled=False))
    first=Simulation(cfg);other,_,_=checkpoint.loads(checkpoint.dumps(first))
    for sim in (first,other):
        sim.year=1;sim.events=YearEvents(year=1)
    row=other.life['construction']['settlements'][0]['structures'][kind]
    row.update(condition=1.,capacity=1000.,completed=0,event_key='life:0:0:project_completed:0')
    monkeypatch.setattr(ecology,'_seasons',lambda sim,state:(np.full((state.width*state.height,4),.55),np.full((state.width*state.height,4),.2)))
    monkeypatch.setattr(subsistence,'freshwater',lambda sim,state:state.land_fraction.copy())
    return first,other


def test_built_irrigation_draws_finite_water_and_increases_actual_harvest_without_policies(monkeypatch):
    plain,built=pair(monkeypatch,'irrigation')
    ecology.advance(plain);ecology.advance(built)
    assert sum(row['project_irrigation_water'] for row in plain.ecology.settlements.values())==0
    drawn=sum(row['project_irrigation_water'] for row in built.ecology.settlements.values())
    assert 0<drawn<=built.cfg.world.width*built.cfg.world.height*.4
    assert built.ecology.settlements[0]['harvest']>plain.ecology.settlements[0]['harvest']


def test_granary_preserves_real_food_with_bounded_capacity_and_spoilage(monkeypatch):
    plain,built=pair(monkeypatch,'granary')
    for sim in (plain,built):sim.ecology.settlements[0]['food_reserves']=100.
    ecology.advance(plain);ecology.advance(built)
    old,new=plain.ecology.settlements[0],built.ecology.settlements[0]
    assert new['food_reserves']>old['food_reserves']
    assert new['food_spoiled']<old['food_spoiled']
    assert new['storage_capacity']<=new['food_population']*(built.cfg.ecology.storage_years+.5)
    for row in (old,new):
        assert 100.+row['food_produced']==pytest.approx(row['food_reserves']+row['food_consumed']+row['food_spoiled'])
