"""Life explanations show recorded quantities without assigning causal shares."""
from copy import deepcopy

import pytest

from mores.causality import explain


def event(kind, detail):
    return {'event_id': 12, 'run_id': 3, 'year': 8, 'type': kind,
            'settlement': 2, 'other': 1, 'trigger': 'life',
            'detail': {'model': 'life-v1', **detail}}


def measurements(result):
    return {row['label']: row for row in result['mechanisms'] if 'after' in row}


def test_household_hunger_shows_consumption_and_duration_without_causal_percentages():
    source = event('household_hunger', {'nutrition': .61, 'deficit_years': 3,
                                      'food_per_person': .4})
    original = deepcopy(source)
    result = explain(source)
    rows = measurements(result)
    assert rows['Household nutrition']['after'] == .61
    assert rows['Household nutrition']['unit'] == 'nutrition index'
    assert rows['Longest food deficit']['after'] == 3
    assert rows['Longest food deficit']['unit'] == 'years'
    assert rows['Food consumed per person']['after'] == .4
    assert rows['Food consumed per person']['unit'] == 'person-years per person'
    assert result['contributions'] == [] and result['links'] == []
    assert source == original


@pytest.mark.parametrize('kind,detail,expected', [
    ('grain_repaid', {'sent': 4., 'received': 3.5, 'loss': .5},
     {'Grain dispatched': 4., 'Grain received': 3.5, 'Grain lost in transit': .5}),
    ('debt_defaulted', {'balance': 2.}, {'Outstanding grain claim': 2.}),
    ('debt_forgiven', {'forgiven': 2.}, {'Grain claim forgiven': 2.}),
])
def test_grain_quantities_keep_food_units(kind, detail, expected):
    rows = measurements(explain(event(kind, {**detail, 'unit': 'person-years'})))
    assert {key: row['after'] for key, row in rows.items()} == expected
    assert all(row['unit'] == 'person-years' for row in rows.values())


def test_paid_work_distinguishes_materials_wealth_labor_and_completed_stages():
    result = explain(event('project_progressed', {
        'wealth_spent': 2.5, 'materials_spent': .2, 'labor_people_years': 4.,
        'labor_fraction': .04, 'stages': 1.5, 'total_stages': 4,
        'material_basis': 'harvested woodland biomass'}))
    rows = measurements(result)
    assert rows['Wealth spent']['unit'] == 'wealth units'
    assert rows['Materials spent']['after'] == .2
    assert rows['Materials spent']['unit'] == 'material units'
    assert 'harvested woodland biomass' in rows['Materials spent']['description']
    assert rows['Labor committed']['unit'] == 'person-years of labor'
    assert rows['Production diverted to work']['unit'] == 'production fraction'
    assert rows['Funded stages completed']['after'] == 1.5
    assert rows['Total stages required']['after'] == 4


def test_tribute_shows_actual_amount_and_whole_batch_balances_not_isolated_transfer():
    mechanism = 'Tribute transfers existing wealth from the occupied settlement to its occupier.'
    result = explain(event('tribute_paid', {
        'amount': 3., 'unit': 'wealth units', 'source_before': 20., 'source_after': 19.,
        'source_incoming': 2., 'source_outgoing': 3.,
        'recipient_before': 40., 'recipient_after': 42.,
        'recipient_incoming': 3., 'recipient_outgoing': 1.,
        'balance_basis': 'simultaneous annual tribute batch', 'mechanism': mechanism}))
    rows = measurements(result)
    assert rows['Tribute paid']['after'] == 3.
    assert rows['Occupied settlement wealth']['before'] == 20.
    assert rows['Occupied settlement wealth']['after'] == 19.
    assert rows['Occupier wealth']['after'] == 42.
    assert 'simultaneous annual tribute batch' in rows['Occupied settlement wealth']['description']
    assert rows['Occupied settlement incoming tribute']['after'] == 2.
    assert rows['Occupier outgoing tribute']['after'] == 1.
    assert mechanism in [row['description'] for row in result['mechanisms']]


def test_mechanism_without_before_after_survives_and_actual_people_are_not_standing_ranks():
    source = event('debt_forgiven', {'mechanism': 'No food moved when this claim was forgiven.'})
    people = [{'id': 9, 'label': 'Mira', 'role': 'Recorded participant'}]
    result = explain(source, people=people)
    assert any(row['description'] == source['detail']['mechanism'] for row in result['mechanisms'])
    assert any('recorded participants' in note for note in result['evidence_notes'])
    assert not any('held standing' in note for note in result['evidence_notes'])
    old = {**source, 'type': 'trait_majority_gained', 'trigger': 'drift', 'detail': {}}
    assert any('held standing' in note for note in explain(old, people=people)['evidence_notes'])


def test_only_finite_known_quantities_get_schema_units_and_zero_is_preserved():
    result = explain(event('grain_repaid', {'sent': 0., 'received': float('nan'),
        'loss': float('inf'), 'balance': True, 'unit': 'person-years', 'future_metric': 99}))
    assert {key: row['after'] for key, row in measurements(result).items()} == {'Grain dispatched': 0.}
    for unit in (None, 'future-units'):
        result = explain(event('grain_repaid', {'sent': 4., 'received': 3., 'unit': unit}))
        assert measurements(result) == {}
    future = explain(event('future_life_event', {'nutrition': .4, 'sent': 4.,
        'unit': 'future-units', 'mechanism': 'Recorded future mechanism.'}))
    assert measurements(future) == {}
    assert any(row['description'] == 'Recorded future mechanism.' for row in future['mechanisms'])


def test_life_measurements_do_not_resolve_future_foreign_or_ambiguous_causes():
    source = event('grain_repaid', {'sent': 2., 'received': 2., 'loss': 0.,
        'unit': 'person-years', 'links': [{'source_key': 'loan:1', 'relationship': 'contributed_to'}]})
    earlier = {**event('grain_loan', {'key': 'loan:1'}), 'event_id': 5, 'year': 3}
    for candidates in ([{**earlier, 'year': 9}], [{**earlier, 'run_id': 4}],
                       [earlier, {**earlier, 'event_id': 6}]):
        assert explain(source, linked_events=candidates)['links'] == []
    linked = explain(source, linked_events=[earlier])['links']
    assert linked[0]['event']['citation'] == {'run_id': 3, 'event_id': 5}
