from mores.languages import compare, families


def voice(sid, parent, root, sounds):
    return {'settlement':sid,'parent':parent,'family':root,'founded':sid*10,
            'phonology':{'consonants':sounds,'vowels':['a'],'syllable_shapes':['CV']}}


def test_drift_is_symmetric_bounded_and_reports_actual_sound_changes():
    a,b=voice(0,None,0,['k','t']),voice(1,0,0,['s','t'])
    ab=compare(a['phonology'],b['phonology']);ba=compare(b['phonology'],a['phonology'])
    assert 0<ab['similarity']<1
    assert ab['similarity']==ba['similarity']
    assert ab['changes']['consonants']=={'lost':['k'],'gained':['s']}
    assert compare(a['phonology'],a['phonology'])['similarity']==1
    assert compare({},a['phonology'])['similarity'] is None


def test_family_comes_from_ancestry_not_accidentally_similar_sounds():
    data=families([voice(0,None,0,['k']),voice(1,0,0,['s']),voice(2,None,2,['k'])])
    assert [f['root'] for f in data['families']]==[0,2]
    assert data['families'][0]['members']==[0,1]
    assert data['edges'][0]['year']==10
    assert data['edges'][0]['parent']==0


def test_cumulative_sound_drift_records_a_threshold_crossing_without_mutating_history():
    root=voice(0,None,0,['k','t','p'])
    parent=voice(1,0,0,['k','t','s'])
    child=voice(2,1,0,['z','s','m'])
    data=families([root,parent,child],threshold=0.8)
    assert data['events']==[{'type':'speech_diverged','year':20,'settlement':2,'family':0,'from_overlap':0.8333,'to_overlap':0.6667,'threshold':0.8}]
