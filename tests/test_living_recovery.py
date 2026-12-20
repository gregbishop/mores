"""A recovery resolves an episode; ongoing damage cannot cause its recovery."""
from copy import deepcopy
from dataclasses import replace

import pytest

from mores import ecology
from mores.engine import Simulation, YearEvents
from .conftest import tiny_config


@pytest.mark.parametrize('kind,episode', [('harvest_recovered', 'harvest_failure'),
                                         ('food_recovered', 'food_shortage')])
def test_recovery_links_its_crisis_without_crediting_ongoing_crop_damage(kind, episode):
    cfg = tiny_config(3)
    cfg = replace(cfg, ecology=replace(cfg.ecology, enabled=True, society_enabled=True,
                                      biodiversity_enabled=True, grid_side=8))
    sim = Simulation(cfg)
    sim.year = 2
    sim.events = YearEvents(year=2)
    state = sim.ecology
    state.episodes[0] = {'harvest_failure': 'ecology:1:0:harvest_failure',
                         'food_shortage': 'ecology:1:0:food_shortage'}
    state.biodiversity['episodes'][0] = {'pests': 'biota:1:0:pest_outbreak'}
    before = deepcopy(state.settlements[0])
    before.update(harvest_adequacy=.3, food_support=.5)
    after = deepcopy(before)
    after.update(crop_area=1., harvest=24., harvest_adequacy=.9 if kind == 'harvest_recovered' else .4,
                 food_support=1.2, food_unmet=3., crop_loss=4., pest_loss=4.)
    state.settlements[0] = after
    ecology._events(sim, state, 0, before, after, .5)
    event = next(e for e in sim.events.ecology if e['type'] == kind)
    assert [(link['relationship'], link['source_key']) for link in event['detail']['links']] == [
        ('recovered_from', f'ecology:1:0:{episode}')]
