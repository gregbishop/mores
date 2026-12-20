"""Mid-year abandonment must not turn cached routes into a silent return."""
from dataclasses import replace

import numpy as np
import pytest

from mores.engine import Simulation
from .conftest import tiny_config
from .test_food_conflict import Draws


@pytest.mark.parametrize('ecology', [False, True])
def test_migration_excludes_neighbors_abandoned_since_geometry_was_built(ecology):
    cfg = tiny_config(3, 4)
    cfg = replace(cfg, migration=replace(cfg.migration, rate=1., range=15.),
                  ecology=replace(cfg.ecology, enabled=ecology, grid_side=8))
    sim = Simulation(cfg)
    sim.st.x[:4], sim.st.y[:4] = [0., 5., 10., 30.], [0., 0., 0., 30.]
    sim._refresh_geometry()
    sim.pop.alive[:sim.pop.n] &= np.isin(sim.pop.settlement[:sim.pop.n], [0, 2])
    sim._cull_empty_settlements()
    assert 1 in sim._migrate_to[0][0, :sim._migrate_to[1][0]]  # stale cache still contains the abandoned site
    sim.rng = Draws(.1)
    sim._migrate()
    assert np.all(sim.st.alive[sim.pop.settlement[sim.pop.living()]])
    assert set(np.concatenate([batch.destination for batch in sim.events.moved])) <= {0, 2}
    assert not sim.st.alive[1]
    assert sim.rng.calls == [50, 50]  # same one eligibility and one destination draw per mover


def test_no_living_neighbor_means_no_movement_or_destination_draw():
    cfg = tiny_config(3)
    sim = Simulation(replace(cfg, migration=replace(cfg.migration, rate=1., range=100.)))
    sim._refresh_geometry()
    sim.pop.alive[:sim.pop.n] &= sim.pop.settlement[:sim.pop.n] == 0
    sim._cull_empty_settlements()
    sim.rng = Draws(.1)
    sim._migrate()
    assert sim.events.moved == []
    assert np.all(sim.pop.settlement[sim.pop.living()] == 0)
    assert sim.rng.calls == [25]
