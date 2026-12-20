"""Reader names preserve historical identity while internal keys remain stable."""
from copy import deepcopy
import json
from pathlib import Path

from mores import place_names


def test_trade_prose_uses_recorded_names_and_keeps_identifiers_unchanged():
    names = place_names.PlaceNames(42, {2: [(0, 'Ashcombe')], 5: [(0, 'Merewick')]}, {2: 0, 5: 0})
    event = {'year': 49, 'settlement': 5, 'other': 2,
             'text': 'Year 49: Food was traded between settlement 5 and settlement 2.',
             'detail': {'key': 'subsistence:49:5:food_trade:2'}}
    original = deepcopy(event)
    result = names.project(event, 49)
    assert result['text'] == 'Year 49: Food was traded between Merewick and Ashcombe.'
    assert result['settlement_name'] == 'Merewick' and result['other_name'] == 'Ashcombe'
    assert result['settlement'] == 5 and result['detail'] == event['detail']
    assert event == original


def test_names_change_at_the_recorded_year_without_leaking_future_renames():
    names = place_names.PlaceNames(42, {2: [(0, 'Ashcombe'), (30, 'New Ashcombe')]}, {2: 0, 8: 40})
    assert names.name(2, 29) == 'Ashcombe'
    assert names.name(2, 30) == 'New Ashcombe'
    assert '8' not in names.index(39)
    assert names.index(30)['2'] == 'New Ashcombe'
    assert names.text('Year 20: Settlement 2 held. Year 35: Settlement 2 changed.', 500) == 'Year 20: Ashcombe held. Year 35: New Ashcombe changed.'


def test_fallbacks_are_stable_unique_proper_names_and_match_the_shared_fixture():
    fixture = json.loads((Path(__file__).parent / 'fixtures/place-names.json').read_text())
    for row in fixture:
        assert place_names.fallback(row['seed'], row['id']) == row['name']
    names = [place_names.fallback(123, sid) for sid in range(5000)]
    assert len(set(names)) == len(names)
    assert all(name.isalpha() and name[0].isupper() for name in names)


def test_existing_names_are_not_interpreted_as_markup_or_number_placeholders():
    names = place_names.PlaceNames(42, {2: [(0, 'Ash & <Mere>')]}, {2: 0})
    assert names.text('Settlement 2 survives.', 1) == 'Ash & <Mere> survives.'
    assert names.project({'places': [{'id': 2, 'label': 'Settlement 2'}]}, 1)['places'][0]['name'] == 'Ash & <Mere>'


def test_nested_memory_and_site_references_get_names_without_changing_claim_status():
    names = place_names.PlaceNames(42, {2: [(0, 'Ashcombe')], 5: [(0, 'Merewick')]}, {2: 0, 5: 0})
    result = names.project({'holder': 2, 'target': 5, 'claim': {'epistemic_status': 'belief',
        'text': 'Settlement 5 wronged us.'}, 'sites': [{'id': 2, 'current_settlement': 5,
                                                     'former_settlement': 2}]}, 50)
    assert result['holder_name'] == 'Ashcombe' and result['target_name'] == 'Merewick'
    assert result['claim']['text'] == 'Merewick wronged us.'
    assert result['claim']['epistemic_status'] == 'belief'
    assert result['sites'][0]['former_settlement_name'] == 'Ashcombe'


def test_saved_story_names_survive_repeated_reader_projection():
    names = place_names.PlaceNames(42, {2: [(0, 'Gate 9')], 5: [(0, 'Merewick')]}, {2: 0, 5: 0})
    source = {'year': 50, 'candidates': [{'year_from': 10, 'settlements': [2, 5],
        'reasons': ['Recorded places connect the events: 2, 5.']}]}
    named = place_names.project_report(source, names)
    assert named['candidates'][0]['reasons'] == ['Recorded places connect the events: Gate 9, Merewick.']
    assert place_names.project_report(json.loads(json.dumps(named)), names) == named


def test_unkept_snapshot_keeps_observed_names_and_abandoned_ids_without_backdating(tmp_path):
    from mores.worldui import Workshop,_config_text
    from .conftest import tiny_config
    cfg=tiny_config(3); directory=tmp_path/'worlds/workshop-runs/named-world';directory.mkdir(parents=True)
    (directory/'status.json').write_text(json.dumps({'id':'named-world','status':'complete','year':9,'target_year':9}))
    (directory/'config.toml').write_text(_config_text(cfg))
    (directory/'snapshot.json').write_text(json.dumps({'year':9,'names':{'0':'Old Quay','1':'Ash Ruins'},
        'settlements':[{'id':0,'founded':0,'name':'Old Quay'}]}))
    names=place_names.for_job(Workshop(tmp_path,cfg),'named-world')
    assert names.name(0,9)=='Old Quay' and names.index(9)['1']=='Ash Ruins'
    assert names.name(0,8)==place_names.fallback(cfg.run.seed,0)
