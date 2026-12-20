from mores.config import load
from mores.engine import Simulation
from mores.state import snapshot, frame


def test_cyberpunk_world_runs_through_generic_cultural_surfaces():
    cfg=load('config/cyberpunk.toml')
    assert cfg.trade.enabled and cfg.disease.enabled
    assert cfg.traits.fingerprint()!=load('config/mores.toml').traits.fingerprint()
    sim=Simulation(cfg);sim.run(100)
    data=snapshot(sim)
    assert data['settlements'] and sim.year==100
    assert any(s['trades']>0 for s in data['settlements'])
    assert all(s['health'] is not None and s['era'] is not None for s in data['settlements'])
    assert frame(sim)['routes']
