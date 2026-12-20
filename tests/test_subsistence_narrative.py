"""New food/biota explanations keep their exact source order and details."""
import pytest

from mores.engine import Simulation
from mores.narrative import NarrativeTracker, narrate
from .test_subsistence_checkpoint import enhanced_config


def condition(kind, key, year, links=(), other=None):
    return {'year': year, 'type': kind, 'settlement': 0, 'other': other,
            'detail': {'key': key, 'before': .1, 'after': .6,
                       'drivers': [{'kind': 'pressure', 'label': 'Recorded pressure', 'value': .6, 'unit': 'index'}],
                       'links': [{'source_key': source, 'relationship': 'contributed_to', 'mechanism': 'Recorded mechanism'}
                                 for source in links]}}


def test_current_year_sources_precede_outcomes_in_narrative_history():
    sim = Simulation(enhanced_config())
    events = sim.step()
    events.biota = [condition('pest_outbreak', 'biota:1:0:pest_outbreak', sim.year)]
    events.subsistence = [condition('food_trade', 'subsistence:1:0:food_trade:1', sim.year, other=1)]
    events.ecology = [condition('harvest_failure', 'ecology:1:0:harvest_failure', sim.year, ['biota:1:0:pest_outbreak']),
                      condition('food_shortage', 'ecology:1:0:food_shortage', sim.year, ['ecology:1:0:harvest_failure'])]
    events.conquests = [{'year': sim.year, 'winner': 1, 'loser': 0, 'killed': 0, 'tribute': 0.,
                         'detail': {'key': 'war:1:0:1', 'instigator': 0, 'intended_target': 1,
                                    'links': [{'source_key': 'ecology:1:0:food_shortage', 'relationship': 'contributed_to',
                                               'mechanism': 'Same draw crossed added food pressure.'}]}}]
    recorded = NarrativeTracker(sim.cfg).observe(sim, events)
    positions = {e.detail['key']: i for i, e in enumerate(recorded) if 'key' in e.detail}
    assert positions['biota:1:0:pest_outbreak'] < positions['ecology:1:0:harvest_failure']
    assert positions['ecology:1:0:harvest_failure'] < positions['ecology:1:0:food_shortage'] < positions['war:1:0:1']
    trade = next(e for e in recorded if e.type == 'food_trade')
    assert trade.participants == (0, 1) and trade.trigger == 'subsistence'
    assert trade.detail['cause_basis'] == 'recorded_driver_presence'
    assert trade.principals and {p['settlement'] for p in trade.principals} == {0, 1}


@pytest.mark.parametrize('kind', ['food_trade', 'irrigation_started', 'irrigation_ended',
    'rationing_started', 'rationing_ended', 'crops_adapted', 'habitat_protected', 'protection_ended',
    'pest_outbreak', 'pests_receded', 'crop_disease_outbreak', 'crop_disease_receded'])
def test_new_events_have_factual_sentences(kind):
    line = narrate({'year': 2, 'type': kind, 'settlement': 0, 'other': 1})
    assert kind not in line and 'Year 2:' in line and 'settlement 0' in line.lower()
