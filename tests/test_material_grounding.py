import json

from mores.flavor import FlavorPass, FlavorStore
from .conftest import tiny_config
from .test_flavor import (
    conn, pytestmark, bare_run, put_settlement, fake_voice, MaterialProvider,
)


def census(conn, run, year, settlement, value):
    conn.execute("insert into culture_census values (%s,%s,%s,'building_material',%s,20)",
                 (run, year, settlement, value))


def test_profiles_use_only_living_settlements_and_censuses_at_the_portrait_year(conn):
    run = bare_run(conn)
    put_settlement(conn, run, 0)
    put_settlement(conn, run, 1, parent=0, founded=200)
    put_settlement(conn, run, 2, parent=0, founded=200)
    put_settlement(conn, run, 3, parent=0, extinct=70)
    census(conn, run, 50, 0, 'mudbrick')
    census(conn, run, 110, 0, 'glass')
    census(conn, run, 200, 1, 'glass')
    census(conn, run, 200, 2, 'glass')
    census(conn, run, 60, 3, 'turf')
    conn.commit()
    ground = FlavorStore(conn).lineage_grounding(run, [0, 1, 2, 3], 100)
    assert ground['building_material'] == 'mudbrick'
    assert ground['_settlements'] == [0]
    assert ground['_year'] == 100


def test_material_prompt_preserves_craft_tier_and_ancestry_without_guessing_from_a_name(conn):
    run = bare_run(conn)
    put_settlement(conn, run, 0)
    conn.execute("update run set config=%s where id=%s", (json.dumps({
        'advancement.eras': [
            {'name': 'first age', 'style': 'sun-dried earth walls'},
            {'name': 'kiln age', 'style': 'kiln-fired brick and bronze tools'},
        ],
    }), run))
    for variant, label, parent, tier in [(0, 'mudbrick', None, 0), (1, 'Opaque-name', 0, 1)]:
        conn.execute("""insert into trait_variant
            (run_id,dimension,variant_id,label,parent_id,born_year,is_seed,tier)
            values(%s,'building_material',%s,%s,%s,0,%s,%s)""",
            (run, variant, label, parent, parent is None, tier))
    census(conn, run, 50, 0, 'building_material#1')
    conn.commit()
    provider = MaterialProvider()
    FlavorPass(tiny_config(5, 6, 7), FlavorStore(conn), provider).generate_material_profiles(
        run, {0: fake_voice(0, 0)}, 100, roots_only=True)
    prompt = provider.calls[0]['prompt']
    assert 'mudbrick' in prompt
    assert 'kiln-fired brick' in prompt
    detail = conn.execute("select detail from flavor_text where run_id=%s and kind='material_profile'", (run,)).fetchone()[0]
    assert detail['portrait_year'] == 100
    assert detail['interpretation'] is True
    assert detail['grounding']['_craft']['building_material']['tier'] == 1


def test_advanced_building_does_not_introduce_advanced_tooling_into_the_shared_age(conn):
    run = bare_run(conn)
    put_settlement(conn, run, 0)
    conn.execute('update run set config=%s where id=%s', (json.dumps({'advancement.eras': [
        {'name': 'first age', 'style': 'stone and shell tools'},
        {'name': 'kiln age', 'style': 'fired brick and bronze tools'},
    ]}), run))
    for dimension, label, tier in [('building_material', 'mudbrick', 1), ('toolcraft', 'shell', 0)]:
        conn.execute('''insert into trait_variant
            (run_id,dimension,variant_id,label,born_year,is_seed,tier)
            values(%s,%s,0,%s,0,true,%s)''', (run, dimension, label, tier))
        conn.execute('insert into culture_census values(%s,50,0,%s,%s,20)', (run, dimension, label))
    conn.commit()
    ground = FlavorStore(conn).material_grounding(run, [0], 100)
    assert ground['_shared_age']['style'] == 'stone and shell tools'
    assert ground['_craft']['building_material']['age_context']['name'] == 'kiln age'
    assert 'bronze tools' not in json.dumps(ground)


def test_material_review_retains_generation_provenance_and_rejects_a_stale_review(conn):
    import hashlib
    import pytest
    run = bare_run(conn)
    put_settlement(conn, run, 0)
    original = {'feel': 'A named stranger', 'dress': 'woven cloth', 'portrait_year': 100}
    store = FlavorStore(conn)
    store.save_text(run, 'material_profile', 'material:0', original['feel'], original, 0, 'fake', 'original-prompt')
    sha = hashlib.sha256(json.dumps(original, sort_keys=True).encode()).hexdigest()
    review = {'reason': 'Remove an invented character name', 'profiles': {
        'material:0': {'expected_sha': sha, 'updates': {'feel': 'An unnamed person in a clay room'}}}}
    assert store.review_materials(run, review) == 1
    text, detail, prompt = conn.execute('select text,detail,prompt_sha from flavor_text where run_id=%s', (run,)).fetchone()
    assert text == detail['feel'] == 'An unnamed person in a clay room'
    assert detail['review']['original_fields'] == {'feel': 'A named stranger'}
    assert prompt == 'original-prompt'
    with pytest.raises(ValueError, match='changed'):
        store.review_materials(run, review)
