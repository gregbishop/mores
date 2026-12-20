"""Pure story-event weights and bounded selection, shared without model imports."""

from __future__ import annotations

from .life_narrative import LIFE_TYPES, RELATIONSHIP_TYPES, KNOWLEDGE_TYPES, HOMECOMING_TYPES, identified, participants

LIFE_WEIGHTS = {
    'homecoming_started': 10., 'homecoming_decision': 130., 'homecoming_ended': 140.,
    'private_knowledge':0., 'rumor_heard':10., 'personal_accusation':25., 'knowledge_revealed':135.,
    'household_hunger': 115., 'household_recovered': 95., 'starvation_deaths': 160.,
    'household_fled': 150., 'household_moved': 10., 'household_returned': 140.,
    'household_separated': 100., 'household_reunited': 130., 'household_return_blocked': 145.,
    'grain_gift': 60., 'grain_loan': 70., 'grain_repaid': 35., 'debt_overdue': 65.,
    'debt_defaulted': 120., 'debt_forgiven': 100., 'project_started': 5.,
    'project_progressed': 5., 'project_stalled': 40., 'project_completed': 60.,
    'structure_decayed': 35., 'access_restricted': 100., 'access_restored': 75.,
    'leader_chosen': 10., 'leader_succeeded': 100., 'leadership_vacant': 70.,
    'succession_disputed': 130., 'succession_settled': 100., 'occupation_started': 120.,
    'occupation_observed': 10., 'occupation_ended': 130., 'tribute_paid': 5.,
    'occupation_resistance': 135.,
    'relationship_observed': 0., 'friendship_formed': 15., 'friendship_faded': 15.,
    'rivalry_started': 30., 'rivalry_ended': 20., 'partnership_formed': 50.,
    'partnership_ended': 115., 'personal_memory': 15., 'personal_aid': 35., 'loyalty_choice': 140.,
}
ROUTINE_LIFE_TYPES = frozenset({'household_moved', 'project_started', 'project_progressed',
    'project_stalled', 'project_completed', 'structure_decayed', 'leader_chosen',
    'occupation_observed', 'tribute_paid', 'grain_gift', 'grain_loan', 'grain_repaid'}) | (RELATIONSHIP_TYPES - {'loyalty_choice', 'partnership_ended'}) | (KNOWLEDGE_TYPES - {'knowledge_revealed'})
LIFE_PRESSURE_TYPES = frozenset({'household_hunger', 'starvation_deaths', 'household_fled',
    'household_separated', 'household_return_blocked', 'debt_overdue', 'debt_defaulted',
    'access_restricted', 'leadership_vacant', 'succession_disputed', 'occupation_started',
    'occupation_resistance', 'knowledge_revealed', 'leader_succeeded', 'loyalty_choice', 'partnership_ended'})
_LIFE_CONTEXT_ONLY = frozenset({'household_moved', 'project_started', 'project_progressed',
                               'leader_chosen', 'occupation_observed', 'tribute_paid'}) | (RELATIONSHIP_TYPES - {'loyalty_choice', 'partnership_ended'}) | (KNOWLEDGE_TYPES - {'knowledge_revealed'})


def life_turning(event):
    """Actual changes can anchor an arc; repeated administrative facts cannot."""
    kind, detail = event['type'], event.get('detail') or {}
    if kind in HOMECOMING_TYPES:
        return bool(identified(detail)) and (kind == 'homecoming_ended'
            or kind == 'homecoming_decision' and (detail.get('changed') is True
                or (detail.get('tradeoff') or {}).get('changed') is True))
    if kind not in LIFE_TYPES or kind in _LIFE_CONTEXT_ONLY:
        return False
    agents = identified(detail)
    if kind == 'knowledge_revealed':
        return bool(agents) and detail.get('changed') is True
    if kind == 'loyalty_choice':
        return bool(agents) and (detail.get('changed') is True or (detail.get('knowledge') or {}).get('changed') is True)
    if kind == 'partnership_ended':
        return len(set(agents)) == 2 and detail.get('reason') in {'death', 'broken trust'}
    if kind == 'household_hunger':
        return bool(agents) and detail.get('deficit_years', 0) >= 2 and detail.get('nutrition', 1.) < .85
    if kind == 'starvation_deaths':
        return bool(agents)
    if kind == 'household_fled':
        return bool(agents) and detail.get('reason') in {'hunger', 'occupation'}
    if kind == 'household_return_blocked':
        return bool(agents and identified(detail, 'adults')) and 0 < detail.get('blocked_until', 0) - event['year'] <= 2
    if kind.startswith('household_'):
        return bool(agents)
    if kind.startswith('grain_'):
        return detail.get('received', 0.) > 0.
    if kind in {'debt_overdue', 'debt_defaulted', 'debt_forgiven'}:
        return detail.get('forgiven' if kind == 'debt_forgiven' else 'balance', 0.) > 0.
    if kind == 'structure_decayed':
        return detail.get('before', 0.) > detail.get('after', 0.)
    if kind == 'occupation_resistance':
        return bool(identified(detail, 'people')) and detail.get('before', 0) > detail.get('after', 0)
    if kind in {'leader_succeeded', 'leadership_vacant', 'succession_disputed', 'succession_settled'}:
        return bool(participants(detail))
    return True


def life_weight(event):
    kind, detail = event['type'], event.get('detail') or {}
    if not life_turning(event) and kind not in _LIFE_CONTEXT_ONLY:
        return 0.
    # Editorial selection scores, never a causal effect estimate. Actual named
    # death IDs take precedence over potentially conflicting aggregate fields.
    bodies = len(identified(detail)) if kind == 'starvation_deaths' else 0
    return LIFE_WEIGHTS[kind] + bodies * 10.


def _story_event_weight(e: dict) -> float:
    """how much a recorded event matters to a story section: bodies,
    tribute and established practices, with conquest and liberation always
    counting as heavy."""
    if e['type'] in LIFE_TYPES:
        return life_weight(e)
    d = e.get("detail") or {}
    heavy = sum(
        float(d[k]) for k in ("killed", "tribute", "peak_practitioners")
        if isinstance(d.get(k), (int, float))
    )
    if e["type"] in ("settlement_conquered", "settlement_freed"):
        heavy += 50.0
    if e['type'] in {'food_shortage', 'food_recovered', 'harvest_failure', 'harvest_recovered',
                     'livestock_loss', 'woodland_depletion', 'wildlife_depletion'}:
        heavy += 35.0
    return heavy


def _saga_event_weight(e: dict) -> float:
    """what matters to a war drama: blood and oaths, never headcounts of
    custom-holders. the story weight let a custom practiced by 14,366
    people outweigh a massacre of 34 by 400x, and the saga's first draft
    dutifully dramatized fashion trends."""
    if e['type'] in LIFE_TYPES:
        return life_weight(e)
    d = e.get("detail") or {}
    killed = float(d.get("killed") or 0)
    tribute = float(d.get("tribute") or 0)
    base = {
        "settlement_conquered": 200.0,
        "settlement_freed": 180.0,
        "alliance_broken": 160.0,
        "marriage_alliance": 120.0,
        "civil_war": 140.0,
        "settlement_seceded": 90.0,
        "settlement_founded": 60.0,
        "settlement_abandoned": 80.0,
        "food_shortage": 110.0,
        "food_recovered": 85.0,
        "harvest_failure": 100.0,
        "harvest_recovered": 80.0,
        "livestock_loss": 75.0,
        "livestock_recovered": 55.0,
        "woodland_depletion": 60.0,
        "woodland_recovered": 45.0,
        "wildlife_depletion": 60.0,
        "wildlife_recovered": 45.0,
        "pest_outbreak": 70.0,
        "pests_receded": 45.0,
        "crop_disease_outbreak": 75.0,
        "crop_disease_receded": 50.0,
        "food_trade": 35.0,
        "irrigation_started": 55.0,
        "irrigation_ended": 35.0,
        "rationing_started": 65.0,
        "rationing_ended": 55.0,
        "crops_adapted": 45.0,
        "habitat_protected": 45.0,
        "protection_ended": 35.0,
    }.get(e["type"], 0.0)
    color = 0.001 * float(d.get("peak_practitioners") or 0)
    return base + killed * 10.0 + tribute + color


def select_story_events(
    events: list[dict], cap: int, weight=None
) -> list[dict]:
    """the heaviest `cap` events of a span, chronology restored; 0 = uncapped.

    a 5000-year war-heavy world put 1,766 events into one section's window,
    and the uncapped fact sheet became a prompt so large that gemma's prompt
    processing outlived the provider timeout — twice. the pivotal event is
    by definition the heaviest, so a section's anchor always survives."""
    weight = weight or _story_event_weight
    if cap <= 0 or len(events) <= cap:
        return events
    keep = sorted(events, key=weight, reverse=True)[:cap]
    kept = {id(e) for e in keep}
    survivors = [e for e in events if id(e) in kept]
    return sorted(survivors, key=lambda e: e["year"])
