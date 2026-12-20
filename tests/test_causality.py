"""The explanation view must preserve evidence without inventing causal chains."""
from copy import deepcopy

from mores.causality import explain


def event(kind='food_shortage', **values):
    return dict(event_id=12, run_id=3, year=5, type=kind, settlement=2,
                other=None, trigger='ecology', detail={}, **values)


def test_measured_drivers_keep_signed_values_and_never_become_effect_percentages():
    source = event()
    source['detail'] = {'cause_basis': 'recorded_driver_presence', 'before': 1., 'after': .4,
                        'drivers': [{'kind': 'water_balance', 'value': -.3, 'unit': 'index'},
                                    {'kind': 'crop_area', 'value': 25, 'unit': 'world square units'}]}
    original = deepcopy(source)
    result = explain(source, causes=[{'cause': 'water_balance', 'weight': .5}])
    assert [row['value'] for row in result['contributions']] == [-.3, 25]
    assert all('weight' not in row for row in result['contributions'])
    assert result['mechanisms'][0]['after'] == .4
    assert source == original
    assert 'effect sizes' in ' '.join(result['evidence_notes'])


def test_living_ratios_explain_the_denominator_and_actual_threshold():
    source = event('harvest_failure')
    source['detail'] = {'model': 'living-v1', 'before': 1., 'after': .27, 'unit': 'ratio', 'threshold': .55}
    result = explain(source)
    mechanism = result['mechanisms'][0]
    assert mechanism['label'] == 'Harvest / normal potential'
    assert 'cultivated area' in mechanism['description']
    assert '0.55×' in mechanism['description']


def test_cultural_provenance_is_distinct_from_structural_circumstance():
    source = event('trait_majority_gained')
    source.update(trigger='conquest', dimension='ritual', to_value='ancestor')
    result = explain(source, causes=[{'cause': 'migration_wave', 'weight': .7},
                                    {'cause': 'drift', 'weight': .3}])
    assert result['circumstance']['id'] == 'conquest'
    assert result['contributions'][0]['kind'] == 'custom_provenance'
    assert result['contributions'][0]['weight'] == .7
    assert 'acquired' in result['contributions'][0]['explanation']
    assert result['links'] == []


def test_categorical_fallback_and_unknown_evidence_are_honest():
    source = event('settlement_conquered')
    source['trigger'] = 'war_losses'
    result = explain(source, causes=[{'cause': 'war_losses', 'weight': 1.}])
    assert result['contributions'][0]['kind'] == 'recorded_category'
    assert 'weight' not in result['contributions'][0]
    assert result['links'] == []
    missing = explain(event(), causes=[])
    assert not missing['contributions']
    assert any('not recorded' in line for line in missing['evidence_notes'])


def test_legacy_era_category_is_never_presented_as_acquisition_provenance():
    source = event('era_entered')
    source.update(trigger='advancement', detail={'era': 'Metal age'})
    for causes in ([{'cause': 'advancement', 'weight': 1.}],
                   [{'cause': 'neighbour_contact', 'weight': .5},
                    {'cause': 'advancement', 'weight': .5}]):
        result = explain(source, causes=causes)
        assert all(row['kind'] == 'recorded_category' for row in result['contributions'])
        assert all('weight' not in row for row in result['contributions'])
    recorded = explain(source, causes=[{'cause': 'neighbour_contact', 'weight': .7},
                                     {'cause': 'mutation', 'weight': .3}])
    assert all(row['kind'] == 'custom_provenance' for row in recorded['contributions'])
    assert [row['weight'] for row in recorded['contributions']] == [.7, .3]


def test_only_explicit_resolved_earlier_links_can_form_a_chain():
    source = event()
    source['detail'] = {'links': [{'source_key': 'harvest:4', 'relationship': 'contributed_to',
                                 'mechanism': 'Missing harvest reduced food supply.'}]}
    earlier = event('harvest_failure')
    earlier.update(event_id=9, year=4, detail={'key': 'harvest:4'})
    foreign = {**earlier, 'run_id': 99}
    future = {**earlier, 'year': 6}
    unrelated = {**earlier, 'detail': {'key': 'rain:4'}}
    for candidate in (foreign, future, unrelated):
        assert explain(source, linked_events=[candidate])['links'] == []
    result = explain(source, linked_events=[earlier])
    assert len(result['links']) == 1
    assert result['links'][0]['event']['citation'] == {'run_id': 3, 'event_id': 9}
    assert 'Missing harvest' in result['links'][0]['label']


def test_war_explanation_distinguishes_losing_instigator_and_finite_loot_outcome():
    source = event('settlement_conquered')
    source.update(settlement=0, other=1, trigger='conquest', detail={
        'instigator': 0, 'intended_target': 1, 'shortage_contributed': True,
        'base_rate': 0., 'augmented_rate': .1, 'initiation_draw': .05,
        'food_loot': 1.25,
        'drivers': [{'kind': 'food_need', 'label': 'Unmet food requirement', 'value': 20., 'unit': 'person-years'}]})
    result = explain(source)
    assert result['conflict']['instigator'] == result['conflict']['loser'] == 0
    assert result['conflict']['intended_target'] == result['conflict']['winner'] == 1
    decision = next(row for row in result['mechanisms'] if row['label'] == 'War decision and outcome')
    assert 'Settlement 0 started' in decision['description'] and 'Settlement 1 won' in decision['description']
    loot = next(row for row in result['mechanisms'] if row['label'] == 'Stored food taken')
    assert loot['after'] == 1.25 and loot['unit'] == 'person-years'
    assert all('food taken' not in row['label'].lower() for row in result['contributions'])
    assert result['links'] == []  # numeric pressure evidence cannot invent a source record


def test_legacy_conquest_never_substitutes_the_winner_for_unknown_instigator():
    source = event('settlement_conquered')
    source.update(settlement=0, other=1, trigger='conquest')
    result = explain(source)
    assert 'conflict' not in result
    assert any('who began' in note for note in result['evidence_notes'])


def test_story_selection_includes_ecological_turning_points_without_models():
    from mores.autopilot_stories import TURNING_TYPES
    from mores.story_selection import _saga_event_weight
    assert 'food_shortage' in TURNING_TYPES and 'harvest_recovered' in TURNING_TYPES
    assert _saga_event_weight(event()) > _saga_event_weight(event('trait_majority_gained'))
