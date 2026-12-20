from dataclasses import replace
import numpy as np

from mores.config import TradeCfg, WorldCfg
from mores.engine import Simulation
from mores.terrain import ElevationField
from mores.trade import route, weighted_choices
from .conftest import tiny_config


def field_with_pass():
    heights=np.zeros((3,5)); heights[:,2]=1; heights[0,2]=0
    return ElevationField(WorldCfg(width=5,height=3), heights, np.zeros((3,5)), -1,
                          np.zeros((3,5),bool),np.full((3,5),5,np.uint8),np.zeros((3,5),np.int32),[])


def test_routes_take_a_mountain_pass_instead_of_crossing_the_ridge():
    found=route(field_with_pass(),(0.5,1.5),(4.5,1.5),TradeCfg(enabled=True,range=20,slope_cost=20))
    assert found is not None
    assert found['cost'] < 8
    assert any(y==0.5 for x,y in found['points'])
    assert found['points'][0]==[0.5,1.5]
    assert found['points'][-1]==[4.5,1.5]


def test_inaccessible_routes_do_not_become_contacts():
    assert route(field_with_pass(),(0.5,1.5),(4.5,1.5),TradeCfg(enabled=True,range=2)) is None


def test_contact_selection_prefers_a_cheaper_reachable_route():
    assert weighted_choices(np.array([0.0,0.79,0.81,0.99]),np.array([[2.0,8.0]]*4)).tolist()==[0,0,1,1]


def test_disabling_routes_preserves_the_previous_random_stream_and_world():
    cfg=tiny_config(4,4,4)
    a,b=Simulation(cfg),Simulation(replace(cfg,trade=TradeCfg(enabled=False,slope_cost=90)))
    a.run(70);b.run(70)
    assert np.array_equal(a.pop.traits,b.pop.traits)
    assert a.rng.bit_generator.state==b.rng.bit_generator.state


def test_enabled_routes_reach_the_stream_as_world_coordinates():
    from mores.state import frame
    cfg=tiny_config(4,4,4)
    sim=Simulation(replace(cfg,trade=TradeCfg(enabled=True,range=40)))
    sim.run(5)
    payload=frame(sim,sim.events)
    assert payload['routes']
    assert all(r['a'] != r['b'] and r['cost']>0 and len(r['points'])>=2 for r in payload['routes'])


def test_river_transport_can_cost_less_than_the_straight_line_distance():
    from mores.terrain import _RIVER
    field=field_with_pass();field.elevation[:]=0;field.kinds[:]=_RIVER
    found=route(field,(0.5,1.5),(4.5,1.5),TradeCfg(enabled=True,range=20,river_cost=0.5))
    assert found['cost']==2.0


def test_route_attraction_guides_founders_without_extra_random_draws():
    cfg = tiny_config(3, 3)
    cfg = replace(cfg,
        population=replace(cfg.population, initial_settlements=1),
        settlements=replace(cfg.settlements, carrying_capacity=20, founding_threshold=1,
                            founding_rate=1, max_settlements=2))
    worlds = []
    for attraction in (0, 1):
        sim = Simulation(replace(cfg, trade=TradeCfg(enabled=True, settlement_attraction=attraction)))
        sim.st.x[0] = sim.st.y[0] = 16
        sim.field.moisture[:] = 0.5
        sim.field.sea[:] = False
        sim.field.kinds[:] = 5
        sim._trade_routes = [{'a': 0, 'b': 1, 'points': [[0, 16], [32, 16]], 'cost': 32}]
        sim._found()
        assert sim.st.n == 2
        worlds.append(sim)
    assert abs(worlds[1].st.y[1] - 16) < abs(worlds[0].st.y[1] - 16)
    assert worlds[0].rng.bit_generator.state == worlds[1].rng.bit_generator.state
