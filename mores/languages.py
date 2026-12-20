"""Language family descriptions derived only from recorded voice profiles.

Sound-inventory overlap is a transparent proxy, not measured comprehension.
Profiles are recorded per settlement, so drift is dated to founding rather than
inventing intermediate sound changes or rewriting canonical historical events.
"""
from collections import defaultdict

FEATURES=('consonants','vowels','syllable_shapes','avoided_sounds')


def compare(parent, child):
    changes={};scores=[]
    for feature in FEATURES:
        a,b=parent.get(feature),child.get(feature)
        if not isinstance(a,list) or not isinstance(b,list): continue
        a,b=set(map(str,a)),set(map(str,b))
        if a or b: scores.append(len(a&b)/len(a|b))
        if a!=b: changes[feature]={'lost':sorted(a-b),'gained':sorted(b-a)}
    return {'similarity':round(sum(scores)/len(scores),4) if scores else None,'changes':changes}


def families(voices, threshold=0.5):
    by_id={v['settlement']:v for v in voices};groups=defaultdict(list);edges=[]
    for sid,v in sorted(by_id.items()):
        groups[v['family']].append(sid)
        parent=by_id.get(v['parent'])
        if parent:
            change=compare(parent['phonology'],v['phonology'])
            root=by_id.get(v['family'])
            inherited=compare(root['phonology'],v['phonology']) if root else {'similarity':None}
            edges.append({'settlement':sid,'parent':v['parent'],'year':v['founded'],
                          **change,'root_similarity':inherited['similarity'],
                          'deviations':v.get('deviations')})
    events = []
    for edge in edges:
        root = by_id.get(by_id[edge['settlement']]['family'])
        parent = by_id.get(edge['parent'])
        previous = compare(root['phonology'], parent['phonology'])['similarity'] if root and parent else None
        current = edge['root_similarity']
        if previous is not None and current is not None and previous >= threshold > current:
            events.append({'type':'speech_diverged','year':edge['year'],'settlement':edge['settlement'],
                           'family':root['settlement'],'from_overlap':previous,'to_overlap':current,'threshold':threshold})
    return {'events':events,'threshold':threshold,'method':'mean Jaccard overlap of recorded sound inventories; a similarity proxy, not measured intelligibility',
            'families':[{'root':r,'members':ids} for r,ids in sorted(groups.items())], 'edges':edges}


def read(conn,run_id):
    from .continuation import prepare_reads
    prepare_reads(conn,run_id)
    rows=conn.execute('''select v.settlement_id,v.parent_id,v.lineage_id,v.phonology,v.deviations,s.founded
        from voice_profile v join settlement s on s.run_id=v.run_id and s.id=v.settlement_id
        where v.run_id=%s order by v.settlement_id''',(run_id,)).fetchall()
    recorded = conn.execute("select config from public.run where id=%s", (run_id,)).fetchone()
    threshold = (recorded[0] if recorded else {}).get("flavor.language_similarity_threshold", 0.5)
    return families([dict(zip(('settlement','parent','family','phonology','deviations','founded'),r)) for r in rows], threshold)


def markdown(data,ref):
    lines=['# Language families','',data['method']+'.','',
           'Only recorded profiles are included. Parent-to-daughter changes are placed at the daughter’s founding; the record contains no yearly speech samples.','']
    for family in data['families']:
        lines += [f"## Family of settlement {family['root']}",'',', '.join(ref(s) for s in family['members']),'']
    for edge in data['edges']:
        similarity=edge['similarity']
        lines += [f"- Year {edge['year']}: {ref(edge['parent'])} → {ref(edge['settlement'])}; parent overlap " +
                  ('unknown' if similarity is None else f'{similarity:.0%}') +
                  '; founding-family overlap ' + ('unknown' if edge['root_similarity'] is None else f"{edge['root_similarity']:.0%}")+'.']
        for feature,change in edge['changes'].items():
            lines.append(f"  - {feature.replace('_',' ')}: lost {', '.join(change['lost']) or 'none'}; gained {', '.join(change['gained']) or 'none'}.")
    if data.get('events'):
        lines += ['', '## Speech divergence markers', '', f"A descendant crosses below {data['threshold']:.0%} overlap with the founding family. This is a derived reading aid, not a canonical event or proof that speakers cannot understand each other.", '']
        for event in data['events']:
            lines.append(f"- Year {event['year']}: {ref(event['settlement'])} crossed from {event['from_overlap']:.0%} to {event['to_overlap']:.0%} overlap with {ref(event['family'])}.")
    if not data['families']: lines.append('No voice profiles have been recorded for this run.')
    return '\n'.join(lines)+'\n'
