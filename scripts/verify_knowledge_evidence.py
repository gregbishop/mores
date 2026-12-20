"""Independent checks for the knowledge journal and decision comparisons."""
from collections import Counter
import math


def verify(events):
    keyed={e['detail']['key']:e for e in events if e.get('detail',{}).get('key')}
    result=Counter()
    for event in events:
        d=event.get('detail',{})
        if d.get('knowledge_model')=='knowledge-v1':
            result[event['type']]+=1
            fact=keyed[d['source_key']];source=fact['detail']
            assert fact['type'] in {'personal_aid','household_return_blocked'}
            actual=source['person'] if fact['type']=='personal_aid' else source['decision_maker']
            witnesses={actual,source['other_person']} if fact['type']=='personal_aid' else {actual,*source['agents']}
            assert d['kind']==fact['type'] and fact['year']<=event['year']
            if event['type']=='private_knowledge':
                assert d['person'] in witnesses and d['subject']==actual and d['hops']==0
            else:
                parent=keyed[d['links'][0]['source_key']]
                assert parent['detail']['person']==d['sender']
                assert parent['detail']['source_key']==d['source_key']
                assert parent['year']<event['year'] and parent['event_id']<event['event_id']
                assert d['recorded_subject']==actual and d['misidentified']==(d['subject']!=actual)
                if event['type']=='knowledge_revealed':
                    assert d['sender'] in witnesses and parent['type']=='private_knowledge'
                    assert d['subject']==actual and d['basis']=='testimony'
                    assert d['changed']==(d['previous_subject']!=actual)
                else:
                    assert d['basis']=='hearsay'
                    assert d['hops']==parent['detail']['hops']+1
                    assert math.isclose(d['confidence'],parent['detail']['confidence']*.75)
                    if not d['distorted_here']:assert d['subject']==parent['detail']['subject']
            for link in d['links']:
                assert keyed[link['source_key']]['event_id']<event['event_id']
        for ballot in d.get('relationship_ballots',[]):
            if 'knowledge' not in ballot:continue
            info=ballot['knowledge'];options=ballot['options']
            for option in options:
                assert math.isclose(option['without_knowledge'],option['base']+option['personal'])
                assert math.isclose(option['total'],option['without_knowledge']+option['knowledge_adjustment'])
                for source in option['knowledge_sources']:
                    origin=keyed[source['source_key']]
                    assert origin['detail']['person']==ballot['person']
                    assert origin['detail']['subject']==option['person']
                    assert origin['event_id']<event['event_id']
            assert info['ordinary']==max(options,key=lambda o:(o['without_knowledge'],-o['person']))['person']
            assert info['chosen']==max(options,key=lambda o:(o['total'],-o['person']))['person']
            assert info['changed']==(info['ordinary']!=info['chosen'])
        if event['type']=='loyalty_choice' and 'knowledge' in d:
            info=d['knowledge']
            ordinary='resist' if d['draw']<info['without_resistance'] else 'collaborate' if d['draw']>info['without_collaboration'] else 'neutral'
            assert info['ordinary']==ordinary
            assert info['changed']==(ordinary!=d['chosen'])
    return dict(result)
