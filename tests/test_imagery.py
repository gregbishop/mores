import pytest
from mores.imagery import workflow, to_prompt, verify_asset, ImageError


def test_editable_workflow_is_the_source_of_the_executed_prompt():
    graph=workflow('woven blue sleeves',7,'line-0-dress','sd_xl_base_1.0.safetensors')
    positive=next(n for n in graph['nodes'] if n.get('title')=='Culture description')
    positive['widgets_values'][0]='woven red sleeves'
    prompt=to_prompt(graph)
    assert prompt[str(positive['id'])]['inputs']['text']=='woven red sleeves'
    sampler=next(v for v in prompt.values() if v['class_type']=='KSampler')
    assert sampler['inputs']['seed']==7 and sampler['inputs']['steps']==24


def test_a_cached_asset_must_exist_and_match_its_manifest(tmp_path):
    import hashlib
    p=tmp_path/'dress.png';p.write_bytes(b'png-fixture')
    record={'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
    assert verify_asset(record)==p
    p.write_bytes(b'changed')
    with pytest.raises(ImageError,match='changed'): verify_asset(record)
    p.unlink()
    with pytest.raises(ImageError,match='missing'): verify_asset(record)
