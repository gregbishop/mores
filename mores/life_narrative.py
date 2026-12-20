"""Readable factual sentences for personal lives; names are projected by readers."""

RELATIONSHIP_TYPES = frozenset({'relationship_observed', 'friendship_formed', 'friendship_faded',
    'rivalry_started', 'rivalry_ended', 'partnership_formed', 'partnership_ended',
    'personal_memory', 'personal_aid', 'loyalty_choice'})

KNOWLEDGE_TYPES = frozenset({'private_knowledge', 'rumor_heard', 'personal_accusation', 'knowledge_revealed'})
HOMECOMING_TYPES = frozenset({'homecoming_started', 'homecoming_decision', 'homecoming_ended'})

LIFE_TYPES = RELATIONSHIP_TYPES | KNOWLEDGE_TYPES | HOMECOMING_TYPES | frozenset({
    'household_hunger', 'household_recovered', 'starvation_deaths', 'household_fled',
    'household_moved', 'household_returned', 'household_separated', 'household_reunited',
    'household_return_blocked', 'grain_gift', 'grain_loan', 'grain_repaid', 'debt_overdue',
    'debt_defaulted', 'debt_forgiven', 'project_started', 'project_progressed',
    'project_stalled', 'project_completed', 'structure_decayed', 'access_restricted',
    'access_restored', 'leader_chosen', 'leader_succeeded', 'leadership_vacant',
    'succession_disputed', 'succession_settled', 'occupation_started', 'occupation_observed',
    'occupation_ended', 'tribute_paid', 'occupation_resistance',
})


def identified(detail, field='agents'):
    """Only explicitly identified people; counts and household IDs are not people."""
    values = detail.get(field, [])
    if not isinstance(values, (list, tuple)):
        return []
    return list(dict.fromkeys(person for person in values if type(person) is int and person >= 0))


def participants(detail):
    people = {person for field in ('agents', 'people', 'adults', 'affected', 'moved')
              for person in identified(detail, field)}
    people.update(detail[field] for field in ('person', 'other_person', 'decision_maker', 'predecessor', 'challenger')
                  if type(detail.get(field)) is int and detail[field] >= 0)
    return people


def sentence(event):
    d=event.detail or {}; kind=event.type
    year=f'Year {event.year}:'
    place=lambda sid: f'settlement {sid}' if sid is not None else 'an unrecorded place'
    person=lambda ident: f'Person {ident}' if ident is not None else 'an unnamed resident'
    home=place(event.settlement); other=place(event.other)
    actor, peer = person(d.get('person')), person(d.get('other_person'))
    if kind in KNOWLEDGE_TYPES:
        action='gave private ration assistance' if d.get('kind')=='personal_aid' else 'delayed a household’s homecoming'
        if kind=='private_knowledge':
            return f'{year} {actor} knew from direct participation that {peer} {action}; this knowledge was initially private.'
        if kind=='knowledge_revealed':
            prior=person(d.get('previous_subject'))
            verb=f'corrected an earlier report naming {prior}' if d.get('changed') else 'confirmed an earlier report'
            return f'{year} Testimony from witness {person(d.get("sender"))} {verb}: {actor} learned that {peer} {action}.'
        claimed='heard an accusation' if kind=='personal_accusation' else 'heard a report'
        return f'{year} {actor} {claimed} from {person(d.get("sender"))} that {peer} {action}. This was hearsay, not established fact.'
    if kind == 'relationship_observed': return f'{year} {actor} and {peer} met in {home}.'
    if kind == 'friendship_formed': return f'{year} {actor} began to regard {peer} as a friend.'
    if kind == 'friendship_faded': return f'{year} {actor} no longer regarded {peer} as a close friend.'
    if kind == 'rivalry_started': return f'{year} {actor} developed a grievance against {peer}.'
    if kind == 'rivalry_ended': return f'{year} {actor}’s grievance against {peer} eased.'
    if kind == 'partnership_formed': return f'{year} {actor} and {peer} became partners in {home}.'
    if kind == 'partnership_ended':
        reason = {'death': 'after a partner died', 'broken trust': 'after trust broke down',
                  'changed eligibility': 'after their eligibility changed'}.get(d.get('reason'), 'under the recorded partnership rules')
        return f'{year} The partnership between {actor} and {peer} ended {reason}.'
    if kind == 'personal_memory':
        if d.get('kind') == 'conquest_association':
            return f'{year} {actor} associated {peer} with a recorded conquest; this personal blame does not establish who ordered the attack.'
        description = {'help': f'help received from {peer}', 'harm': f'a homecoming delayed by {peer}',
                       'protection': f'protection received from {peer}', 'loss': f'the loss of partner {peer}'}.get(d.get('kind'), f'a recorded interaction with {peer}')
        return f'{year} {actor} remembered {description}.'
    if kind == 'personal_aid':
        return f"{year} {actor} gave {peer} {float(d.get('amount', 0)):g} person-years of food from their own ration in {home}."
    if kind == 'loyalty_choice':
        if d.get('decision') == 'refuge':
            return f"{year} A household including {actor} chose refuge in {place(d.get('destination'))} over {place(d.get('ordinary_destination'))} because of personal ties."
        if d.get('decision') == 'homecoming':
            action = 'permitted' if d.get('chosen') == 'release' else 'delayed'
            return f'{year} {actor} {action} a homecoming for {peer} after weighing a personal tie against unfinished funded public work in {home}.'
        action = {'resist': 'resist', 'collaborate': 'collaborate with', 'neutral': 'remain neutral toward'}.get(d.get('chosen'), 'respond to')
        if (d.get('knowledge') or {}).get('changed') is True:
            return f'{year} Personal reports about {peer} changed {actor}’s decision to {action} the occupation of {home}, compared with the same choice without those reports.'
        return f'{year} Personal ties to {peer} changed {actor}’s decision to {action} the occupation of {home}.'
    agents = identified(d) or identified(d, 'people')
    family=f"A household including {person(agents[0])}" if agents else 'A recorded household'
    if kind == 'homecoming_started':
        competing = ' while also seeking adequate food and nearby family or trusted people' if d.get('competing') else ''
        return f'{year} {family} adopted the goal of returning to {place(d.get("home"))}{competing} after recorded displacement.'
    if kind == 'homecoming_decision':
        from .homecoming import REASONS
        from .competing_goals import preference_effects
        action = {'wait': 'kept waiting to return', 'return': 'chose to return', 'settle': 'chose to settle in its safe host'}[d['choice']]
        cost = ' ' + ' '.join(d['tradeoff']['costs']) if d.get('tradeoff') else ''
        explanation = ''
        if d.get('tradeoff') and (effects := preference_effects(d['tradeoff'], party_size=len(agents))):
            notes = effects['notes'] if effects['children_changed'] else effects['notes'][:1]
            explanation = ' ' + ' '.join([effects['food_summary'], *notes])
        return f'{year} {family} {action}. {REASONS[d["reason"]]}{explanation}{cost}'
    if kind == 'homecoming_ended':
        return (f'{year} The homecoming goal for {family[0].lower()+family[1:]} closed: '
                f'{len(d.get("returned", []))} {"member" if len(d.get("returned", [])) == 1 else "members"} returned, '
                f'{len(d.get("settled", []))} settled elsewhere and {len(d.get("lost", []))} died without resolving their goal.')
    if kind=='household_hunger': return f'{year} {family} in {home} entered sustained hunger.'
    if kind=='household_recovered': return f'{year} {family} in {home} recovered from sustained hunger.'
    if kind=='starvation_deaths':
        count=len(agents)
        names = ', '.join(person(pid) for pid in agents[:3])
        identified_people = f' ({names}' + (f' and {count-3} other identified people)' if count > 3 else ')') if agents else ''
        return f"{year} Sustained food deprivation caused {count} {'death' if count==1 else 'deaths'} in {home}{identified_people}."
    if kind in {'household_fled','household_moved','household_returned'}:
        action={'household_fled':'fled','household_moved':'moved','household_returned':'returned'}[kind]
        reason=f" because of {d['reason']}" if kind=='household_fled' and d.get('reason') else ''
        return f'{year} {family} {action} from {home} to {other}{reason}.'
    if kind=='household_separated':
        places = ', '.join(place(sid) for sid in d.get('locations', []) if type(sid) is int)
        return f'{year} Members of {family.lower() if not agents else family[0].lower()+family[1:]} were separated across {places or home}.'
    if kind=='household_reunited': return f'{year} Previously separated members of {family[0].lower()+family[1:]} reunited in {home}.'
    if kind=='household_return_blocked':
        adults = len(identified(d, 'adults'))
        limit = f" at most until year {d['blocked_until']}" if type(d.get('blocked_until')) is int else ' for a bounded term'
        return f"{year} {family} had its homecoming from {home} to {place(d.get('home',event.other))} delayed{limit}; the host retained {adults} adult {'worker' if adults==1 else 'workers'} while its unfinished public work remained funded."
    if kind=='grain_gift': return f"{year} {other.capitalize()} gave {home} {float(d.get('received',0)):g} person-years of grain as aid."
    if kind=='grain_loan': return f"{year} {home.capitalize()} borrowed {float(d.get('received',0)):g} person-years of grain from {other}, creating a repayment obligation."
    if kind=='grain_repaid': return f"{year} {other.capitalize()} delivered {float(d.get('received',0)):g} person-years of grain to {home} in repayment."
    if kind in {'debt_overdue','debt_defaulted','debt_forgiven'}:
        debtor=place(d.get('debtor',event.settlement));creditor=place(d.get('creditor',event.other))
        if kind=='debt_forgiven': return f"{year} {creditor.capitalize()} forgave {float(d.get('forgiven',0)):g} person-years of an outstanding grain claim against {debtor}; no food moved."
        action='became overdue' if kind=='debt_overdue' else 'went into default'
        return f'{year} A grain obligation owed by {debtor} to {creditor} {action}.'
    building={'granary':'granary','irrigation':'irrigation works','road':'road','defenses':'defenses'}.get(d.get('kind'), 'public work')
    if kind.startswith('project_'):
        action={'project_started':'began building','project_progressed':'paid for another stage of',
                'project_stalled':'could not fund further work on','project_completed':'completed'}.get(kind,'worked on')
        return f'{year} {home.capitalize()} {action} its {building}.'
    if kind=='structure_decayed': return f'{year} Unfunded upkeep reduced the condition of the {building} in {home}.'
    if kind in {'access_restricted','access_restored'}:
        action='withheld' if kind=='access_restricted' else 'restored'
        return f'{year} {home.capitalize()} {action} its road benefits for {other} after a recorded grain dispute.'
    if kind=='leader_chosen': return f"{year} Living residents chose {person(d.get('person'))} to lead {home}."
    if kind=='leader_succeeded':
        predecessor = person(d.get('predecessor'))
        cause = f' after {predecessor} died' if d.get('reason') == 'death' else f' after {predecessor} left' if d.get('reason') == 'departure' else ''
        return f"{year} {person(d.get('person'))} succeeded {predecessor} as leader of {home}{cause}; the community's obligations remained."
    if kind=='leadership_vacant': return f'{year} {home.capitalize()} had no eligible resident to fill its vacant leadership.'
    if kind=='succession_disputed': return f"{year} {person(d.get('challenger'))} disputed {person(d.get('person'))}'s succession in {home} after a close ballot."
    if kind=='succession_settled': return f'{year} The recorded succession dispute in {home} ended.'
    if kind=='occupation_started': return f'{year} {home.capitalize()} entered continuing occupation by {other} after conquest.'
    if kind=='occupation_observed': return f'{year} {home.capitalize()} was observed under {other}; the beginning of that occupation was not recorded by this model.'
    if kind=='occupation_ended': return f'{year} {other.capitalize()} no longer held {home} under the recorded occupation term.'
    if kind=='tribute_paid': return f"{year} Occupied {home} paid {float(d.get('amount',0)):g} wealth units in tribute to {other}."
    if kind=='occupation_resistance':
        change = f" from year {d['before']} to {d['after']}" if type(d.get('before')) is int and type(d.get('after')) is int else ''
        return f'{year} Residents of {home} resisted {other}, shortening the recorded occupation term{change}.'
    return f"{year} {kind.replace('_',' ').capitalize()} was recorded in {home}."
