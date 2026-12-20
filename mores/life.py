"""Optional personal lives, durable obligations and institutions; no model calls."""
from copy import deepcopy
import hashlib

import numpy as np

MODEL = 'life-v1'
FEATURES = ('households', 'obligations', 'leadership', 'construction', 'occupation')


def enabled(sim):
    return bool(getattr(getattr(sim.cfg, 'life', None), 'enabled', False))


def roll(sim, *identity):
    raw = ':'.join(map(str, ('life', sim.cfg.run.seed, *identity))).encode()
    return int.from_bytes(hashlib.blake2b(raw, digest_size=8).digest(), 'big') / 2**64


def emit(sim, sid, kind, detail, *, other=None, phase='end'):
    if getattr(sim, 'life', None) is None:
        return None
    if phase not in {'start', 'after_harvest', 'end'}:
        raise ValueError('invalid life event phase')
    if not hasattr(sim.events, 'life'):
        sim.events.life = []
    key = f'life:{sim.year}:{int(sid)}:{kind}:{len(sim.events.life)}'
    value = deepcopy(detail)
    value.update(key=key, model=MODEL)
    sim.events.life.append({'year':int(sim.year), 'settlement':int(sid),
        'other':None if other is None else int(other), 'type':kind, 'phase':phase, 'detail':value})
    return key


def initialize(sim):
    if not enabled(sim):
        return None
    from . import construction, governance, households, obligations
    sim.life = {'model':MODEL, 'year':int(sim.year), 'households':None,
                'obligations':None, 'construction':None, 'governance':None}
    for key, module in [('households', households), ('obligations', obligations),
                        ('construction', construction), ('governance', governance)]:
        sim.life[key] = module.initialize(sim)
    if sim.cfg.life.relationships_enabled:
        from . import relationships
        sim.life['relationships'] = relationships.initialize(sim)
    if sim.cfg.life.knowledge_enabled:
        from . import knowledge
        sim.life['knowledge'] = knowledge.initialize(sim)
    from . import homecoming
    if homecoming.enabled(sim):
        sim.life['homecoming'] = homecoming.initialize(sim)
    return sim.life


def begin_year(sim):
    if getattr(sim, 'life', None) is None:
        return
    from . import construction, governance, obligations
    obligations.refresh(sim)
    sim.life['year'] = int(sim.year)
    if sim.cfg.life.relationships_enabled:
        from .relationships import begin_year
        begin_year(sim)
    from . import knowledge
    knowledge.begin_year(sim)
    governance.begin_year(sim)
    construction.begin_year(sim)


def after_harvest(sim):
    if getattr(sim, 'life', None) is not None:
        from . import households, obligations
        if getattr(sim, 'ecology', None) is None:
            obligations.advance_without_food(sim)
        households.after_harvest(sim)


def after_economy(sim):
    if getattr(sim, 'life', None) is not None:
        from . import governance
        governance.after_economy(sim)


def finish_year(sim):
    if getattr(sim, 'life', None) is None:
        return
    from . import construction, governance, households, obligations
    obligations.refresh(sim)
    construction.refresh(sim)
    households.finish_year(sim)
    governance.finish_year(sim)
    if sim.cfg.life.relationships_enabled:
        from .relationships import advance
        advance(sim)
    from . import knowledge
    knowledge.advance(sim)


def reconcile(sim):
    if not enabled(sim):
        sim.life = None
        return
    if getattr(sim, 'life', None) is None:
        initialize(sim)
        return
    from . import construction, governance, households, obligations
    for key, module in (('households', households), ('obligations', obligations),
                        ('construction', construction), ('governance', governance)):
        if key == 'governance':
            module.reconcile(sim)
        elif not getattr(sim.cfg.life, key + '_enabled'):
            sim.life[key] = None
        elif sim.life[key] is None:
            sim.life[key] = module.initialize(sim)
        else:
            method = getattr(module, 'reconcile', None) or getattr(module, 'refresh')
            method(sim)
    from . import relationships
    relationships.reconcile(sim)
    from . import knowledge
    knowledge.reconcile(sim)
    from . import homecoming
    homecoming.reconcile(sim)


def validate(sim):
    value = getattr(sim, 'life', None)
    if not enabled(sim):
        if value is not None:
            raise ValueError('disabled personal lives have state')
        return
    if not isinstance(value, dict) or value.get('model') != MODEL or type(value.get('year')) is not int or value['year'] != sim.year:
        raise ValueError('invalid personal-life state identity or year')
    if not {'households', 'obligations', 'construction', 'governance'} <= value.keys():
        raise ValueError('personal-life component missing')
    from . import construction, governance, households, obligations
    for module in (households, obligations, construction, governance):
        module.validate(sim)
    from . import relationships
    relationships.validate(sim)
    from . import knowledge
    knowledge.validate(sim)
    from . import homecoming
    homecoming.validate(sim)
    living = sim.pop.living()
    if np.any(~sim.st.alive[sim.pop.settlement[living]]):
        raise ValueError('a living person occupies an abandoned settlement')


def settlement_details(sim, sid):
    if getattr(sim, 'life', None) is None:
        return None
    from . import construction, governance, households, obligations
    result = {'households':households.settlement_details(sim, sid),
            'obligations':obligations.settlement_details(sim, sid),
            'construction':construction.settlement_details(sim, sid),
            'governance':governance.settlement_details(sim, sid)}
    if sim.cfg.life.relationships_enabled:
        from . import relationships
        result['relationships'] = relationships.settlement_details(sim, sid)
    if sim.cfg.life.knowledge_enabled:
        from . import knowledge
        result['knowledge'] = knowledge.settlement_details(sim, sid)
    from . import homecoming
    if homecoming.enabled(sim):
        result['homecoming'] = homecoming.settlement_details(sim, sid)
    return result


def payload(sim):
    if getattr(sim, 'life', None) is None:
        return None
    counts = sim.settlement_counts()
    return {'enabled':True, 'model':MODEL, 'year':int(sim.year),
        'features':{**{key:bool(getattr(sim.cfg.life, key+'_enabled')) for key in FEATURES},
                    **({'relationships':True} if sim.cfg.life.relationships_enabled else {}),
                    **({'knowledge':True} if sim.cfg.life.knowledge_enabled else {}),
                    **({'homecoming':True} if sim.cfg.life.homecoming_enabled and sim.cfg.life.households_enabled else {}),
                    **({'competing_goals':True} if sim.cfg.life.competing_goals_enabled and sim.cfg.life.homecoming_enabled and sim.cfg.life.households_enabled else {})},
        'settlements':[{'id':sid, 'year':int(sim.year), 'population':int(counts[sid]),
                        'alive':bool(sim.st.alive[sid]), **settlement_details(sim, sid)}
                       for sid in range(sim.st.n)]}
