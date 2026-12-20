"""The saved personal-life record describes actual actors, costs and limits."""
from copy import deepcopy

import pytest

from mores.life_narrative import sentence
from mores.narrative import NarrativeEvent
from mores.place_names import PlaceNames


def fact(type_, **detail):
    return NarrativeEvent(year=12, type=type_, trigger='life', settlement=0, other=1, detail=detail)


def test_household_prose_names_actual_members_without_assigning_a_head_or_biological_family():
    event = fact('household_fled', agents=[42, 43], household=9, reason='hunger')
    names = PlaceNames(7, {0: [(0, 'Wetbank')], 1: [(0, 'Red Fen')]}, people={42: 'Mira', 43: 'Tarn'})
    before = deepcopy(event.detail)
    text = names.text(sentence(event), event.year)
    assert 'including Mira' in text
    assert 'Wetbank' in text and 'Red Fen' in text
    assert 'hunger' in text
    assert 'Person 42' not in text and 'household 9' not in text
    assert not any(word in text.lower() for word in ('mother', 'father', 'head of', 'married'))
    assert event.detail == before


def test_starvation_sentence_counts_identified_people_instead_of_a_conflicting_scalar():
    text = sentence(fact('starvation_deaths', agents=[42, 43], killed=500, deaths=900))
    assert '2 deaths' in text and '500' not in text and '900' not in text
    assert 'Person 42' in text and 'Person 43' in text


def test_blocked_return_states_the_actual_finite_limit_without_claiming_future_work_was_done():
    event = fact('household_return_blocked', agents=[42, 43], adults=[42], home=1,
                 blocked_until=14, remaining_years=2, labor_fraction=.12)
    before = deepcopy(event)
    names = PlaceNames(7, {0: [(0, 'Wetbank')], 1: [(0, 'Red Fen')]}, people={42: 'Mira'})
    text = names.text(sentence(event), event.year)
    assert 'A household including Mira had its homecoming from Wetbank to Red Fen delayed at most until year 14' in text
    assert '1 adult' in text
    assert 'completed' not in text and 'worked for two years' not in text
    assert event == before


def test_succession_records_a_departure_without_inventing_death_or_heredity():
    text = sentence(fact('leader_succeeded', person=43, predecessor=42, reason='departure', obligations=[3]))
    assert 'Person 42 left' in text and 'Person 43' in text
    assert 'died' not in text and 'child' not in text
    assert 'obligations' in text


@pytest.mark.parametrize('kind,detail,fragment', [
    ('household_hunger', {'agents':[42], 'nutrition':.7, 'deficit_years':2}, 'hunger'),
    ('household_recovered', {'agents':[42]}, 'recovered'),
    ('household_moved', {'agents':[42]}, 'moved'),
    ('household_returned', {'agents':[42]}, 'returned'),
    ('household_separated', {'agents':[42,43], 'locations':[0,1]}, 'separated'),
    ('household_reunited', {'agents':[42,43]}, 'reunited'),
    ('grain_gift', {'source':1,'target':0,'received':2.,'sent':2.1,'loss':.1}, '2 person-years'),
    ('grain_loan', {'source':1,'target':0,'received':2.}, 'repayment'),
    ('grain_repaid', {'source':1,'target':0,'received':1.}, 'repayment'),
    ('debt_overdue', {'debtor':0,'creditor':1,'balance':2.}, 'overdue'),
    ('debt_defaulted', {'debtor':0,'creditor':1,'balance':2.}, 'default'),
    ('debt_forgiven', {'debtor':0,'creditor':1,'forgiven':2.}, 'no food moved'),
    ('project_started', {'kind':'granary'}, 'began'),
    ('project_progressed', {'kind':'road','stages':2.,'total_stages':6}, 'stage'),
    ('project_stalled', {'kind':'irrigation'}, 'could not fund'),
    ('project_completed', {'kind':'defenses'}, 'completed'),
    ('structure_decayed', {'kind':'granary','before':.8,'after':.75}, 'condition'),
    ('access_restricted', {'kind':'road'}, 'withheld'),
    ('access_restored', {'kind':'road'}, 'restored'),
    ('leader_chosen', {'person':42,'eligible':25}, 'chose Person 42'),
    ('leadership_vacant', {'predecessor':42}, 'no eligible'),
    ('succession_disputed', {'person':42,'challenger':43}, 'Person 43 disputed'),
    ('succession_settled', {'person':42,'challenger':43}, 'ended'),
    ('occupation_started', {'occupier':1,'since':12}, 'after conquest'),
    ('occupation_observed', {'occupier':1,'since':None}, 'not recorded'),
    ('occupation_ended', {'occupier':1}, 'no longer'),
    ('tribute_paid', {'amount':1.5}, '1.5 wealth'),
    ('occupation_resistance', {'people':[42],'before':30,'after':29}, '30 to 29'),
])
def test_each_emitted_life_kind_has_specific_factual_prose(kind, detail, fragment):
    assert fragment in sentence(fact(kind, **detail))


def test_person_naming_is_deterministic_and_keeps_source_ids_unchanged():
    names = PlaceNames(7, people={42: 'Mira', 43: 'Person 43'})
    value = {'year':12, 'person':42, 'predecessor':43,
             'text':'Year 12: Person 42 succeeded Person 43 in settlement 0.',
             'detail':{'key':'life:12:0:leader_succeeded:0','agents':[42,43]}}
    original = deepcopy(value)
    first = names.project(value, 12)
    assert first == names.project(value, 12)
    assert first['person_name'] == 'Mira'
    assert first['predecessor_name'] != 'Person 43'
    assert first['detail']['key'] == original['detail']['key']
    assert first['detail']['agents'] == [42,43] and value == original
