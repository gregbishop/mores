"""Factual explanations of recorded events, with no model calls or inferred links."""
from __future__ import annotations

from copy import deepcopy
from math import isfinite

from .life_narrative import LIFE_TYPES
from .narrative import TAG_CAUSE, narrate

PROVENANCE_TYPES = frozenset({'trait_majority_gained', 'culture_diverged',
                              'culture_converged', 'era_entered', 'era_lost'})
PROVENANCE_CHANNELS = frozenset(TAG_CAUSE.values())
REFERENCE_RELATIONSHIPS = frozenset({'interprets', 'transmitted_from', 'commemorates', 'site_history'})
RATIOS = {
    'harvest': ('Harvest / normal potential', 'Harvested food divided by the cultivated area’s normal harvest potential'),
    'food': ('Food / annual requirement', 'Food available after spoilage, including reserves, divided by the year-start population’s annual food requirement'),
    'livestock': ('Herd / target herd', 'Remaining livestock biomass divided by the target herd for the year-start population'),
    'woodland': ('Woodland / initial woodland', 'Local woodland cover divided by its initial reference cover'),
    'wildlife': ('Wildlife / initial wildlife', 'Local wildlife abundance divided by its initial reference abundance'),
}


def label(value):
    return str(value or 'Unrecorded').replace('_', ' ').capitalize()


def public_event(event):
    return {**{key: event.get(key) for key in ('event_id', 'year', 'type', 'settlement', 'other')},
            'text': narrate(event),
            'citation': {'run_id': event['run_id'], 'event_id': event['event_id']}}


def _finite(value):
    return type(value) in (int, float) and isfinite(value)


def _life_mechanisms(event):
    """Known life-v1 measurements, never percentages of responsibility.

    Explicit currency units must match their recorded schema. Unknown future
    fields are left uninterpreted rather than assigned today's meaning.
    """
    detail, kind = event.get('detail') or {}, event['type']
    rows = []

    def quantity(key, title, unit, description='Recorded at this event.'):
        if _finite(detail.get(key)):
            rows.append({'label': title, 'after': detail[key], 'unit': unit,
                         'description': description})

    if detail.get('mechanism') and not ('before' in detail or 'after' in detail):
        rows.append({'label': 'Recorded mechanism', 'description': detail['mechanism']})
    if kind not in LIFE_TYPES:
        return rows
    if (detail.get('tradeoff') or {}).get('model') == 'competing-goals-v1':
        from .competing_goals import describe
        data = detail['tradeoff']
        rows += [{'label': 'Household tradeoff', 'description': line}
                 for line in describe(data, party_size=len(detail.get('agents', [])))]
        rows.append({'label': 'Priority comparison', 'description':
            f"Without these priorities: {data['without_competing']}; actual choice: {data['chosen']}. {data['comparison_basis']}"})
        rows.append({'label': 'Children considered', 'after': data['children'], 'unit': 'people',
                     'description': 'The food priority accounts for the fraction of children. Weights are preferences, not measured motives.'})
        for goal, weight in data['weights'].items():
            rows.append({'label': f'{goal.capitalize()} priority', 'after': weight, 'unit': 'preference weight'})
        for contact in data['contacts'][:8]:
            rows.append({'label': 'Connection considered', 'description':
                f"Person {contact['person']} has a {contact['basis']} connection to Person {contact['other_person']} in Settlement {contact['settlement']}."})
    if detail.get('knowledge_model') == 'knowledge-v1':
        quantity('confidence','Personal confidence','model index','Strength of this person’s belief, not probability that the allegation is true.')
        quantity('hops','Transmission hops','people')
        rows.append({'label':'Knowledge status','description':detail.get('epistemic_status','Recorded personal knowledge')})
        if detail.get('misidentified') is True:
            rows.append({'label':'Mistaken identity','description':'The report names someone other than the actor in the canonical record.'})
    if 'knowledge_ballots_changed' in detail:
        quantity('knowledge_ballots_changed','Votes changed by personal reports','votes')
        rows.append({'label':'Information changed the winner','description':
            'Yes, compared with the same ballots without belief influence.' if detail.get('knowledge_changed_result') else
            'No; the comparison keeps personal ties and the same base preferences.'})
    if isinstance(detail.get('knowledge'),dict):
        info=detail['knowledge']
        rows.append({'label':'Choice without personal reports','description':str(info.get('ordinary','unrecorded'))})
    if detail.get('relationship_model') == 'relationships-v1':
        if kind == 'personal_memory':
            for field in ('trust', 'affection', 'grievance'):
                before, after = detail.get('before', {}), detail.get('after', {})
                if isinstance(before, dict) and isinstance(after, dict) and _finite(before.get(field)) and _finite(after.get(field)):
                    rows.append({'label': label(field), 'before': before[field], 'after': after[field],
                                 'unit': 'model index', 'description': detail.get('basis', 'Recorded personal response.')})
        if kind == 'personal_aid' and detail.get('unit') == 'person-years':
            quantity('amount', 'Food given from own ration', 'person-years')
        for key, title in (('personal_score', 'Personal preference'), ('public_duty', 'Public obligation'),
                           ('threshold', 'Decision threshold')):
            quantity(key, title, 'preference score')
        if kind == 'loyalty_choice':
            rows.append({'label': 'Effect on the choice', 'description':
                         'Personal ties changed the recorded result.' if detail.get('changed') is True else
                         'Personal ties were considered; the ordinary result remained.'})
            if isinstance(detail.get('ordinary'), str) and isinstance(detail.get('chosen'), str):
                rows.append({'label': 'Recorded comparison', 'description':
                             f"Ordinary choice: {detail['ordinary']}. Actual choice: {detail['chosen']}."})
    if kind in {'leader_chosen', 'leader_succeeded'} and 'relationship_ballots' in detail:
        quantity('relationship_ballots_changed', 'Votes changed by personal ties', 'votes')
        rows.append({'label': 'Election result', 'description':
                     'Personal ties changed the winner.' if detail.get('relationship_changed_result') is True else
                     'Personal ties did not change the winner.'})
    if kind.startswith('household_'):
        quantity('nutrition', 'Household nutrition', 'nutrition index',
                 'Mean recorded nutrition of the household members in this event.')
        quantity('deficit_years', 'Longest food deficit', 'years',
                 'Longest consecutive food deficit among these household members.')
        quantity('food_per_person', 'Food consumed per person', 'person-years per person',
                 'Mean annual food consumed per person; one person-year meets one person’s annual food need.')
    if kind.startswith(('grain_', 'debt_')) and detail.get('unit') == 'person-years':
        for key, title in (('sent', 'Grain dispatched'), ('received', 'Grain received'),
                           ('loss', 'Grain lost in transit'), ('balance', 'Outstanding grain claim'),
                           ('forgiven', 'Grain claim forgiven')):
            quantity(key, title, 'person-years')
    if kind.startswith('project_'):
        for key, title, unit in (
            ('wealth_spent', 'Wealth spent', 'wealth units'),
            ('wealth_required', 'Wealth required', 'wealth units'),
            ('materials_spent', 'Materials spent', 'material units'),
            ('materials_required', 'Materials required', 'material units'),
            ('labor_people_years', 'Labor committed', 'person-years of labor'),
            ('labor_fraction', 'Production diverted to work', 'production fraction'),
            ('stages', 'Funded stages completed', 'stages'),
            ('total_stages', 'Total stages required', 'stages'),
            ('stages_required', 'Total stages required', 'stages'),
            ('service_population', 'Planned service capacity', 'people-equivalent'),
        ):
            basis = detail.get('material_basis') if key.startswith('materials_') else None
            quantity(key, title, unit, f'Recorded material basis: {basis}.' if basis else 'Recorded at this event.')
    if kind == 'household_return_blocked':
        quantity('labor_fraction', 'Existing funded labor commitment', 'production fraction',
                 'The host project’s recorded commitment; the refusal adds no extra labor.')
        quantity('remaining_years', 'Homecoming delay', 'years')
    if kind == 'tribute_paid' and detail.get('unit') == 'wealth units':
        quantity('amount', 'Tribute paid', 'wealth units')
        # Before/after totals can include other simultaneous tribute transfers.
        # Never present their difference as this single payment.
        basis = detail.get('balance_basis')
        description = (f'Recorded balance basis: {basis}. These balances cover the full batch, including other incoming and outgoing tribute.'
                       if basis == 'simultaneous annual tribute batch' else
                       'Recorded wealth balances; the scope of the balance update was not specified.')
        for prefix, title in (('source', 'Occupied settlement'), ('recipient', 'Occupier')):
            balance = {position: detail[f'{prefix}_{position}'] for position in ('before', 'after')
                       if _finite(detail.get(f'{prefix}_{position}'))}
            if balance:
                rows.append({'label': title + ' wealth', **balance, 'unit': 'wealth units',
                             'description': description})
            for direction in ('incoming', 'outgoing'):
                quantity(f'{prefix}_{direction}', f'{title} {direction} tribute', 'wealth units', description)
    return rows


def explain(event, *, causes=(), linked_events=(), people=(), places=()):
    """Evidence categories deliberately do not share a numerical interpretation.

    A causal edge requires an exact recorded source key within this run. Matching
    years, settlements, or participants alone never create one.
    """
    detail = event.get('detail') or {}
    life = event.get('trigger') == 'life' or detail.get('model') == 'life-v1'
    result = {'event': public_event(event), 'summary': narrate(event),
              'circumstance': {'id': event.get('trigger'), 'label': label(event.get('trigger'))},
              'contributions': [], 'mechanisms': [], 'links': [], 'references': [], 'accounts': [],
              'people': list(people), 'places': list(places), 'evidence_notes': []}
    drivers = detail.get('drivers') or []
    if drivers:
        for driver in drivers:
            result['contributions'].append({
                **{key: driver[key] for key in ('value', 'unit', 'explanation') if key in driver},
                'label': driver.get('label') or label(driver.get('kind')),
                'kind': 'recorded_driver'})
        result['evidence_notes'].append('These are recorded model inputs in their original units, not measured causal effect sizes. Driver inventory shares are not shown as percentages.')
    elif causes:
        # Older era records can carry only the structural advancement fallback.
        # The event type does not turn that category into an acquisition count.
        provenance = (event['type'] in PROVENANCE_TYPES
                      and all(cause['cause'] in PROVENANCE_CHANNELS for cause in causes))
        for cause in causes:
            row = {'label': label(cause['cause']),
                   'kind': 'custom_provenance' if provenance else 'recorded_category',
                   'explanation': ('Share of recorded custom transmission: how people acquired customs; this is not a share of responsibility for the event.'
                                   if provenance else 'A recorded event category; no numerical causal effect was measured.')}
            if provenance:
                row['weight'] = cause['weight']
            result['contributions'].append(row)
    else:
        result['evidence_notes'].append('Detailed causes were not recorded for this event.')
    if ('before' in detail or 'after' in detail) and detail.get('relationship_model') != 'relationships-v1':
        metric = RATIOS.get(event['type'].split('_')[0]) if detail.get('model') == 'living-v1' else None
        description = detail.get('mechanism') or (metric[1] + '.' if metric else 'The simulation recorded this threshold crossing.')
        if metric and 'threshold' in detail:
            description += f" Recorded threshold: {detail['threshold']:g}×."
        result['mechanisms'].append({'label': detail.get('metric') or (metric[0] if metric else label(event['type'])),
            'description': description,
            **{key: detail[key] for key in ('before', 'after', 'unit') if key in detail}})
    if life:
        result['mechanisms'].extend(_life_mechanisms(event))
    # Preserve discrete facts that are useful even for old worlds without ecology.
    for key, unit in (('killed', 'people'), ('tribute', 'wealth units'),
                      ('holders', 'people'), ('population', 'people'), ('years_held', 'years')):
        if key in detail:
            result['mechanisms'].append({'label': label(key), 'after': detail[key],
                                         'unit': unit, 'description': 'Recorded at this event.'})
    if event['type'] == 'settlement_conquered':
        if all(type(detail.get(key)) is int and detail[key] >= 0 for key in ('instigator', 'intended_target')):
            result['conflict'] = {key: detail[key] for key in
                ('instigator', 'intended_target', 'shortage_contributed', 'memory_contributed',
                 'shortage_pressure', 'memory_pressure', 'without_food_rate', 'without_memory_rate',
                 'base_rate', 'augmented_rate', 'initiation_draw') if key in detail}
            result['conflict'].update(winner=event['other'], loser=event['settlement'])
            result['mechanisms'].append({'label': 'War decision and outcome',
                'description': (f"Settlement {detail['instigator']} started the attack on settlement "
                    f"{detail['intended_target']}. Settlement {event['other']} won and conquered "
                    f"settlement {event['settlement']}.")})
            if 'without_food_rate' in detail and 'without_memory_rate' in detail:
                result['evidence_notes'].append('Each removal comparison keeps the same initiation draw and reconsiders both possible instigators. Pressure changes the decision to fight, not who wins.')
                for field, threshold, description in (
                    ('shortage_contributed', 'without_food_rate', 'unmet-food pressure'),
                    ('memory_contributed', 'without_memory_rate', 'remembered-grievance pressure'),
                ):
                    result['mechanisms'].append({'label': 'Initiation probability without ' + description,
                        'after': detail[threshold], 'unit': 'annual probability',
                        'description': 'The greater remaining initiation probability across both directions, compared with the same recorded draw.'})
                    if detail.get(field) is True:
                        result['evidence_notes'].append(f'Removing {description} would prevent this same draw from starting the war.')
                    elif detail.get(field) is False:
                        result['evidence_notes'].append(f'{description.capitalize()} was not necessary to start this war on the recorded draw; another direction or the remaining pressures would still initiate it.')
                if detail.get('memory_contributed'):
                    result['evidence_notes'].append('The remembered grievance is an attributed belief; its influence does not establish that the account is historically true.')
            elif detail.get('shortage_contributed'):
                result['evidence_notes'].append('The same recorded draw would not have started this war at the base rate; added food pressure crossed it. This does not imply that the attacker would win.')
            elif detail.get('shortage_contributed') is False:
                result['evidence_notes'].append('The recorded initiation draw already passed the base war rate; food pressure is not credited with starting this war.')
            else:
                result['evidence_notes'].append('The comparison between the initiation draw and the base war rate was not recorded.')
        else:
            result['evidence_notes'].append('The record identifies the conquest outcome, but does not identify who began the war.')
        if 'food_loot' in detail:
            result['mechanisms'].append({'label': 'Stored food taken', 'after': detail['food_loot'],
                'unit': 'person-years', 'description': 'Food transferred from the defeated settlement’s reserves after the battle, limited by the winner’s storage space.'})
    by_key = {}
    for linked in linked_events:
        if (linked.get('run_id') == event['run_id']
                and (linked['year'], linked['event_id']) < (event['year'], event['event_id'])):
            key = (linked.get('detail') or {}).get('key')
            if key:
                by_key.setdefault(key, []).append(linked)
    for link in detail.get('links') or []:
        matches = by_key.get(link.get('source_key'), [])
        if len(matches) != 1 or link.get('relationship') not in {'contributed_to', 'recovered_from'}:
            result['evidence_notes'].append('A recorded source reference could not be resolved uniquely within this history.')
            continue
        result['links'].append({'relationship': link['relationship'],
            'label': label(link.get('mechanism') or link['relationship']),
            'event': public_event(matches[0])})
    for reference in detail.get('references') or []:
        matches = by_key.get(reference.get('source_key'), [])
        if len(matches) != 1 or reference.get('relationship') not in REFERENCE_RELATIONSHIPS:
            result['evidence_notes'].append('An account or historical reference could not be resolved uniquely to an earlier event in this history.')
            continue
        result['references'].append({'relationship': reference['relationship'],
            'label': reference.get('mechanism') or label(reference['relationship']),
            'event': public_event(matches[0])})
    if result['references']:
        result['evidence_notes'].append('Account and historical references identify what was interpreted, transmitted or commemorated. They are separate from causal links.')
    claim = detail.get('claim')
    if isinstance(claim, dict) and claim.get('epistemic_status') == 'belief':
        source = next((reference.get('source_key') for reference in detail.get('references', [])
                       if reference.get('relationship') == 'interprets'), None)
        matches = by_key.get(source, [])
        factual = public_event(matches[0]) if len(matches) == 1 else None
        result['accounts'].append({'id': detail.get('account_id'), 'holder': event.get('settlement'),
            'recorded_year': event['year'], 'source_key': source, 'claim': deepcopy(claim),
            'fact': deepcopy(detail.get('fact')), 'source_event': factual, 'account_event': public_event(event)})
        result['evidence_notes'].append('This is a recorded community belief. Its wording and claimed losses may differ from the factual source; an individual participant is not its assumed author.')
        if factual is None:
            result['evidence_notes'].append('The factual source for this account is unavailable; the embedded account is not a substitute for a verified source event.')
    if not result['links']:
        result['evidence_notes'].append('No explicit link to an earlier event was recorded; nearby events are not treated as causes.')
    if not people:
        result['evidence_notes'].append('No individual participants were recorded for this event.')
    elif life:
        result['evidence_notes'].append('People listed are recorded participants in this event; their presence does not assign responsibility.')
    else:
        result['evidence_notes'].append('People listed held standing in participating settlements; their presence does not assign responsibility.')
    return result
