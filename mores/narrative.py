"""narratable events: discrete things that happened, with a cause.

the rest of the history layer records state changes. this records EVENTS — a
thing, a time, the parties, and why. every row is meant to reconstruct into a
sentence, and `narrate()` does exactly that, deterministically and offline. no
model is involved here; the flavour hook in flavor.py is a separate, later
concern.

on causes: the trigger is a small closed vocabulary, and the parties live in
their own fields rather than inside the trigger string, so "everything
settlement 3 caused" stays a query rather than a text search. where the sim
genuinely does not know why something happened, the cause is DRIFT, and that is
an honest answer rather than a missing one — most of what happens in an
axelrod world has no proximate cause beyond people copying their neighbours.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from copy import deepcopy

import numpy as np

# ---- causes -------------------------------------------------------------

CONQUEST = "conquest"
SUBJUGATION = "subjugation"
MIGRATION_WAVE = "migration_wave"
FOUNDER_EFFECT = "founder_effect"
MUTATION = "mutation"
LINEAGE_SPLIT = "lineage_split"
ATTRITION = "attrition"
WAR_LOSSES = "war_losses"
WORLD_START = "world_start"
DRIFT = "drift"
MARRIAGE = "marriage"
DISCONTENT = "discontent"
WEATHER = "weather"
ADVANCEMENT = "advancement"
ECOLOGY = "ecology"
SUBSISTENCE = "subsistence"
BIOTA = "biota"
COMMUNITY = "community"
LIFE = "life"

# ---- event types --------------------------------------------------------

SETTLEMENT_FOUNDED = "settlement_founded"
SETTLEMENT_CONQUERED = "settlement_conquered"
SETTLEMENT_FREED = "settlement_freed"
SETTLEMENT_ABANDONED = "settlement_abandoned"
TRAIT_MAJORITY_GAINED = "trait_majority_gained"
TRAIT_MAJORITY_LOST = "trait_majority_lost"
TRAIT_EXTINCT = "trait_extinct"
TRAIT_REINVENTED = "trait_reinvented"
CULTURE_DIVERGED = "culture_diverged"
CULTURE_CONVERGED = "culture_converged"
MUTATION_SURVIVED = "mutation_survived"
MARRIAGE_ALLIANCE = "marriage_alliance"
ALLIANCE_BROKEN = "alliance_broken"
SETTLEMENT_SECEDED = "settlement_seceded"
CIVIL_WAR = "civil_war"
DROUGHT = "drought"
DROUGHT_BROKE = "drought_broke"
FLOOD = "flood"
ERA_ENTERED = "era_entered"
ERA_LOST = "era_lost"

ECOLOGY_OUTCOMES = {
    "food_trade": "Stored food was traded",
    "irrigation_started": "Irrigation work began",
    "irrigation_ended": "Irrigation work ended",
    "rationing_started": "Food rationing began",
    "rationing_ended": "Food rationing ended",
    "crops_adapted": "The cultivated crop mix changed",
    "habitat_protected": "Habitat protection began",
    "protection_ended": "Habitat protection ended",
    "pest_outbreak": "Crop pests crossed the outbreak threshold",
    "pests_receded": "Crop pests receded below the recovery threshold",
    "crop_disease_outbreak": "Crop disease crossed the outbreak threshold",
    "crop_disease_receded": "Crop disease receded below the recovery threshold",
    "harvest_failure": "The crop harvest fell below its failure threshold",
    "harvest_recovered": "The crop harvest recovered",
    "food_shortage": "Food fell below annual needs",
    "food_recovered": "Food recovered above the shortage threshold",
    "livestock_loss": "Livestock declined below the herd threshold",
    "livestock_recovered": "Livestock recovered above the herd threshold",
    "woodland_depletion": "Woodland declined below its depletion threshold",
    "woodland_recovered": "Woodland recovered above its depletion threshold",
    "wildlife_depletion": "Wildlife declined below its depletion threshold",
    "wildlife_recovered": "Wildlife recovered above its depletion threshold",
}


NEIGHBOUR_CONTACT = "neighbour_contact"

# how a provenance tag maps onto a narratable cause
from .engine import (  # noqa: E402  (constants only, no cycle at runtime)
    ACQUIRED_FOREIGN,
    ACQUIRED_FOUNDING,
    ACQUIRED_INHERITED,
    ACQUIRED_LOCAL,
    ACQUIRED_MIGRATION,
    ACQUIRED_MUTATION,
    ACQUIRED_SUBJUGATION,
)

TAG_CAUSE = {
    ACQUIRED_SUBJUGATION: CONQUEST,
    ACQUIRED_MIGRATION: MIGRATION_WAVE,
    ACQUIRED_FOUNDING: FOUNDER_EFFECT,
    ACQUIRED_FOREIGN: NEIGHBOUR_CONTACT,
    ACQUIRED_MUTATION: MUTATION,
    ACQUIRED_LOCAL: DRIFT,
    ACQUIRED_INHERITED: DRIFT,
}


@dataclass
class NarrativeEvent:
    year: int
    type: str
    trigger: str = DRIFT
    settlement: int | None = None
    other: int | None = None
    dimension: str | None = None
    from_value: str | None = None
    to_value: str | None = None
    participants: tuple[int, ...] = ()
    magnitude: float | None = None
    detail: dict = field(default_factory=dict)
    # A distribution over recorded causes. Cultural events use transmission
    # provenance; ecological events label their driver-presence basis in detail.
    # Neither changes the separately recorded structural trigger.
    causes: dict[str, float] = field(default_factory=dict)
    # highest-standing people present, per involved settlement:
    # [{"settlement": s, "agent": a, "rank": 1, "standing": x, "age": n}, ...]
    principals: list[dict] = field(default_factory=list)

    def dominant_cause(self) -> str:
        if not self.causes:
            return self.trigger
        return max(self.causes.items(), key=lambda kv: kv[1])[0]

    def ranked_causes(self) -> list[tuple[str, float]]:
        return sorted(self.causes.items(), key=lambda kv: -kv[1])


@dataclass
class _PendingMutation:
    check_year: int
    born_year: int
    settlement: int
    dimension: int
    value: int
    novel_in_settlement: bool
    novel_in_world: bool


class NarrativeTracker:
    """watches the world year by year and emits narratable events.

    holds the previous year's derived state — majority shares, pairwise
    similarity, which values exist anywhere — so a *crossing* can be detected
    rather than just a level.
    """

    def __init__(self, cfg) -> None:
        self.cfg = cfg
        self.n = cfg.narrative
        self.names = list(cfg.traits.names)
        self.dims = len(self.names)
        self.capacity = cfg.settlements.max_settlements

        # with open-ended novelty the value space grows without bound, so the
        # per-year histograms are COMPACTED to the variants someone still holds
        # and the persistent state is keyed by real variant id instead of by a
        # position in a fixed-width array.
        self._majority: set[tuple[int, int, int]] = set()   # (dim, settlement, variant)
        self._present: set[tuple[int, int]] = set()         # (dim, variant)
        self._similarity = np.full((self.capacity, self.capacity), np.nan)

        self._absent_since: dict[tuple[int, int], int] = {}
        self._pending: list[_PendingMutation] = []
        self._recent_conquest: dict[int, tuple[int, int]] = {}   # subject -> (year, winner)
        self._recent_wave: dict[int, tuple[int, int, int]] = {}  # dest -> (year, origin, count)
        self._arrivals: dict[tuple[int, int], list[tuple[int, int]]] = {}
        self._recent_mutation: dict[tuple[int, int, int], int] = {}
        self._seen_settlements: set[int] = set()
        self._dominant: np.ndarray | None = None

    # -- helpers -------------------------------------------------------

    def _value_name(self, sim, dimension: int, value: int) -> str:
        return sim.variants.label(dimension, int(value))

    def _era_name(self, tier: int) -> str:
        return self.cfg.advancement.era_name(tier)

    def _frame(self, sim):
        """this year's world, compacted to the variants that still exist.

        returns alive ids per dimension, dense counts, dense provenance counts,
        and the settlement populations. dense indices are positions in
        alive[d]; searchsorted maps a real id to its index and alive[d][i] maps
        back, because alive[d] is sorted and contains every value in play.
        """
        living = sim.pop.living()
        size = sim.st.n
        tags = len(TAG_CAUSE)
        if living.size == 0:
            empty = [np.zeros(0, dtype=np.int64) for _ in range(self.dims)]
            return empty, np.zeros((self.dims, size, 1), np.int32), \
                np.zeros((self.dims, size, 1, tags), np.int32), np.zeros(size, np.int64)

        home = sim.pop.settlement[living].astype(np.int64)
        traits = sim.pop.traits[living]
        acquired = sim.pop.acquired[living].astype(np.int64)
        population = np.bincount(home, minlength=size)

        alive = [np.unique(traits[:, d]) for d in range(self.dims)]
        width = max(1, max(a.size for a in alive))
        counts = np.zeros((self.dims, size, width), dtype=np.int32)
        provenance = np.zeros((self.dims, size, width, tags), dtype=np.int32)

        for d in range(self.dims):
            if alive[d].size == 0:
                continue
            dense = np.searchsorted(alive[d], traits[:, d])
            key = home * width + dense
            counts[d, :, : alive[d].size] = np.bincount(
                key, minlength=size * width
            ).reshape(size, width)[:, : alive[d].size]
            key = (home * width + dense) * tags + acquired[:, d]
            provenance[d] = np.bincount(
                key, minlength=size * width * tags
            ).reshape(size, width, tags)
        return alive, counts, provenance, population

    def _weigh(self, provenance, settlement: int, dimension: int, value: int) -> dict[str, float]:
        """the share of this value's holders that got it by each channel.

        this is a real decomposition, not an estimate: every agent carries a tag
        recording how its current value arrived, and inheritance carries the
        parent's tag forward, so a custom brought in by migration two lifetimes
        ago is still credited to migration rather than dissolving into 'drift'.
        """
        by_tag = provenance[dimension, settlement, value]
        total = int(by_tag.sum())
        if total == 0:
            return {DRIFT: 1.0}
        weights: dict[str, float] = {}
        for tag, count in enumerate(by_tag.tolist()):
            if count:
                cause = TAG_CAUSE.get(tag, DRIFT)
                weights[cause] = weights.get(cause, 0.0) + count / total
        return {k: round(v, 4) for k, v in weights.items()}

    def _settlement_weights(
        self, provenance, settlement: int, dominant, variants
    ) -> dict[str, float]:
        """the channel mix across a whole settlement's dominant culture."""
        combined: dict[str, float] = {}
        for d in range(self.dims):
            if variants[d].size == 0:
                continue
            dense = int(np.searchsorted(variants[d], int(dominant[d, settlement])))
            for cause, weight in self._weigh(provenance, settlement, d, dense).items():
                combined[cause] = combined.get(cause, 0.0) + weight / self.dims
        return {k: round(v, 4) for k, v in combined.items()}

    def _principals(self, sim, settlements) -> list[dict]:
        """the highest-standing people in each involved settlement, right now.

        recorded at the moment the event fires because it is not recoverable
        afterwards — agents die, and standing moves with population and wealth.
        """
        wanted = self.n.principals_per_settlement
        if wanted <= 0:
            return []
        living = sim.pop.living()
        if living.size == 0:
            return []
        standing = sim.agent_standing(living)
        homes = sim.pop.settlement[living]
        out = []
        for settlement in dict.fromkeys(s for s in settlements if s is not None):
            members = np.flatnonzero(homes == settlement)
            if members.size == 0:
                continue
            take = min(wanted, members.size)
            local = standing[members]
            top = members[np.argsort(-local, kind="stable")[:take]]
            for rank, agent in enumerate(top.tolist(), start=1):
                out.append(
                    {
                        "settlement": int(settlement),
                        "agent": int(living[agent]),
                        "rank": rank,
                        "standing": round(float(standing[agent]), 4),
                        "age": int(sim.pop.age[living[agent]]),
                    }
                )
        return out

    def initial(self, sim) -> list[NarrativeEvent]:
        """the settlements the world starts with are founded too, by nobody."""
        self._year = sim.year
        events = [
            NarrativeEvent(
                year=sim.year,
                type=SETTLEMENT_FOUNDED,
                trigger=WORLD_START,
                settlement=int(s),
                participants=(int(s),),
                magnitude=float(sim.settlement_counts()[s]),
                detail={"party": int(sim.settlement_counts()[s]), "world_start": True},
            )
            for s in sim.st.living().tolist()
        ]
        # these go out on the same terms as every other event: a distribution
        # over causes, and the people who were there
        if getattr(sim, 'community', None) is not None or getattr(sim, 'life', None) is not None:
            for event in events:
                event.detail['key'] = f'founding:{sim.year}:{event.settlement}'
        self._condition_events(sim, sim.events, events)
        self._community_events(sim.events, events, 'end')
        if getattr(sim, 'community', None) is not None or getattr(sim, 'life', None) is not None:
            events[:] = source_order(events)
        self._enrich(sim, events)
        return events

    def life_activation(self, sim, events):
        """New observations at a saved branch boundary, without new foundings."""
        out = []
        for phase in ('start', 'after_harvest', 'end'):
            self._community_events(events, out, phase)
        out = source_order(out)
        self._enrich(sim, out)
        return out

    # -- the yearly pass -----------------------------------------------

    def observe(self, sim, events) -> list[NarrativeEvent]:
        year = sim.year
        self._year = year  # set first: the helpers below stamp events with it
        out: list[NarrativeEvent] = []

        variants, counts, provenance, population = self._frame(sim)
        alive = population > 0
        # dense argmax -> real variant id
        dominant = np.zeros((self.dims, sim.st.n), dtype=np.int64)
        for d in range(self.dims):
            if variants[d].size:
                dominant[d] = variants[d][counts[d].argmax(axis=1)]

        self._note_migration_waves(events, population)
        self._settlement_events(sim, events, dominant, out)
        # dominant is needed by the attributor, so publish it before use
        self._dominant = dominant
        self._majority_crossings(sim, variants, counts, population, alive, out, provenance)
        self._extinctions(sim, variants, counts, out)
        self._divergence(sim, dominant, alive, out, provenance, variants)
        self._mutations(sim, events, variants, counts, out)

        self._community_events(events, out, 'end')
        if getattr(sim, 'community', None) is not None or getattr(sim, 'life', None) is not None:
            out[:] = source_order(out)
        self._enrich(sim, out)
        self._expire(year)
        return out

    def _enrich(self, sim, events) -> None:
        """fill in what every event needs regardless of type.

        an event with no computed distribution has a single unambiguous cause —
        a founding is a founding — so its distribution is that cause at 1.0.
        """
        for event in events:
            # `trigger` and `causes` answer DIFFERENT questions and neither
            # replaces the other:
            #   trigger — the structural circumstance the sim can point at
            #             ("this pair are kin", "this settlement was conquered")
            #   causes  — where the holders of the value actually got it
            # an early version let the weighted distribution overwrite trigger,
            # which silently destroyed categorical facts: lineage_split is not
            # a transmission channel and can never win a share-of-holders vote,
            # so every daughter-parts-from-parent event lost its label.
            if not event.causes and event.trigger not in {ECOLOGY, SUBSISTENCE, BIOTA, COMMUNITY, LIFE}:
                event.causes = {event.trigger: 1.0}
            event.principals = self._principals(
                sim, [event.settlement, event.other, *event.participants]
            )
            if event.trigger == LIFE:
                actual = [event.detail.get(key) for key in ('person', 'predecessor', 'challenger')]
                actual += event.detail.get('people', [])
                actual += event.detail.get('agents', [])
                actual = list(dict.fromkeys(p for p in actual if type(p) is int and 0 <= p < sim.pop.n))[:16]
                if actual:
                    known = {row['agent']:row for row in event.principals}
                    ranks = {}; event.principals = []
                    for person in actual:
                        sid = int(sim.pop.settlement[person]); ranks[sid] = ranks.get(sid, 0) + 1
                        event.principals.append({'agent':person, 'settlement':sid, 'rank':ranks[sid],
                            'standing':known.get(person, {}).get('standing', 0.), 'age':int(sim.pop.age[person])})

    # -- settlement-level ----------------------------------------------

    def _condition_events(self, sim, events, out):
        self._community_events(events, out, 'start')
        year = sim.year
        for episode in events.routes + events.disease:
            settlement, other = episode["settlement"], episode.get("other")
            out.append(NarrativeEvent(
                year=year, type=episode["type"],
                trigger="trade" if episode in events.routes else "disease",
                settlement=settlement, other=other,
                participants=tuple(s for s in (settlement, other) if s is not None),
                magnitude=float(episode.get("deaths", episode.get("cases", 1))),
                detail={k:v for k,v in episode.items() if k not in {"type", "year", "settlement", "other"}},
            ))
        condition_events = [(episode, trigger) for name, trigger in
                            (("biota", BIOTA), ("subsistence", SUBSISTENCE), ("ecology", ECOLOGY))
                            for episode in getattr(events, name, [])]
        for episode, trigger in condition_events:
            detail = deepcopy(episode["detail"])
            # Driver values have distinct units. These weights describe only
            # the recorded driver inventory, never comparative effect sizes.
            kinds = dict.fromkeys(driver["kind"] for driver in detail.get("drivers", []))
            causes = {kind: 1.0 / len(kinds) for kind in kinds}
            detail["cause_basis"] = "recorded_driver_presence" if kinds else "unrecorded"
            settlement, other = episode["settlement"], episode.get("other")
            out.append(NarrativeEvent(
                year=episode["year"], type=episode["type"], trigger=trigger,
                settlement=settlement, other=other,
                participants=tuple(s for s in (settlement, other) if s is not None),
                magnitude=abs(float(detail["after"]) - float(detail["before"])),
                detail=detail, causes=causes,
            ))
        self._community_events(events, out, 'after_harvest')

    def _community_events(self, events, out, phase):
        for event in [*getattr(events, 'community', []), *getattr(events, 'life', [])]:
            if event.get('phase', 'end') != phase:
                continue
            detail = deepcopy(event['detail'])
            kinds = dict.fromkeys(driver['kind'] for driver in detail.get('drivers', []))
            detail['cause_basis'] = 'recorded_driver_presence' if kinds else 'unrecorded'
            sid, other = event['settlement'], event.get('other')
            trigger = LIFE if detail.get('model') == 'life-v1' else COMMUNITY
            before, after = detail.get('before', 0.), detail.get('after', 1.)
            # Feelings and relationship statuses are structured observations,
            # not scalar changes. Preserve the existing numeric event measure.
            magnitude = (abs(float(after) - float(before))
                         if type(before) in (int, float) and type(after) in (int, float) else 1.)
            out.append(NarrativeEvent(year=event['year'], type=event['type'], trigger=trigger,
                settlement=sid, other=other, participants=tuple(s for s in (sid, other) if s is not None),
                magnitude=magnitude,
                detail=detail, causes={kind: 1. / len(kinds) for kind in kinds}))


    def _settlement_events(self, sim, events, dominant, out) -> None:
        year = sim.year
        conditions_first = (getattr(self.cfg.ecology, 'society_enabled', False)
                            or getattr(self.cfg.ecology, 'biodiversity_enabled', False)
                            or getattr(sim, 'community', None) is not None)
        if conditions_first:
            self._condition_events(sim, events, out)

        for founding in events.foundings:
            child, parent = founding["settlement"], founding["parent"]
            out.append(
                NarrativeEvent(
                    year=year,
                    type=SETTLEMENT_FOUNDED,
                    trigger=FOUNDER_EFFECT,
                    settlement=child,
                    other=parent,
                    participants=(parent, child),
                    magnitude=float(founding["party"]),
                    detail={"party": founding["party"], **deepcopy(founding.get("detail", {}))},
                )
            )

        for conquest in events.conquests:
            winner, loser = conquest["winner"], conquest["loser"]
            self._recent_conquest[loser] = (year, winner)
            detail = {"killed": conquest["killed"], "tribute": conquest["tribute"],
                      **deepcopy(conquest.get('detail', {}))}
            kinds = dict.fromkeys(driver['kind'] for driver in detail.get('drivers', []))
            causes = {kind: 1. / len(kinds) for kind in kinds}
            if kinds:
                detail['cause_basis'] = 'recorded_driver_presence'
            out.append(
                NarrativeEvent(
                    year=year,
                    type=SETTLEMENT_CONQUERED,
                    trigger=CONQUEST,
                    settlement=loser,
                    other=winner,
                    participants=(winner, loser),
                    magnitude=float(conquest["killed"]),
                    detail=detail, causes=causes,
                )
            )

        for extinction in events.extinctions:
            settlement = extinction["settlement"]
            trigger, detail = ATTRITION, {}
            recent = self._recent_conquest.get(settlement)
            if recent and year - recent[0] <= self.n.recent_cause_years:
                trigger = WAR_LOSSES
                detail = {"conquered_by": recent[1], "conquered_in": recent[0]}
            detail.update(deepcopy(extinction.get("detail", {})))
            out.append(
                NarrativeEvent(
                    year=year,
                    type=SETTLEMENT_ABANDONED,
                    trigger=trigger,
                    settlement=settlement,
                    other=detail.get("conquered_by"),
                    participants=tuple(x for x in (settlement, detail.get("conquered_by")) if x is not None),
                    detail=detail,
                )
            )

        if not conditions_first:
            self._condition_events(sim, events, out)

        for change in events.eras:
            # an era is entered or lost by the settlement it happens to; the
            # ladder names are presentation data, clamped at the top rung so
            # tiers past the config's imagination still read as its last age.
            # the gating craft's provenance tags become the cause
            # distribution — how the age was actually held: invented here,
            # learned from neighbours, or imposed by a conqueror.
            tags = change.get("tags") or {}
            total = sum(tags.values())
            causes: dict[str, float] = {}
            for tag, count in tags.items():
                cause = TAG_CAUSE.get(int(tag), DRIFT)
                causes[cause] = causes.get(cause, 0.0) + count / total
            out.append(
                NarrativeEvent(
                    year=year,
                    type=ERA_ENTERED if change["to"] > change["from"] else ERA_LOST,
                    trigger=ADVANCEMENT,
                    settlement=change["settlement"],
                    participants=(change["settlement"],),
                    dimension=change.get("dimension"),
                    magnitude=float(change["to"] - change["from"]),
                    causes=causes,
                    detail={
                        "from_tier": change["from"],
                        "to_tier": change["to"],
                        "era": self._era_name(change["to"]),
                        "previous_era": self._era_name(change["from"]),
                    },
                )
            )

        for episode in events.weather:
            settlement = episode.get("settlement")
            detail = {
                k: v for k, v in episode.items() if k not in ("type", "year", "settlement")
            }
            if episode["type"] == "flood":
                out.append(
                    NarrativeEvent(
                        year=year,
                        type=FLOOD,
                        trigger=WEATHER,
                        settlement=episode["settlement"],
                        participants=(episode["settlement"],),
                        magnitude=float(episode["killed"]),
                        detail=detail,
                    )
                )
            else:
                out.append(
                    NarrativeEvent(
                        year=year,
                        type=DROUGHT if episode["type"] == "drought" else DROUGHT_BROKE,
                        trigger=WEATHER,
                        settlement=settlement,
                        participants=(settlement,) if settlement is not None else (),
                        magnitude=float(episode.get("years", 0) or abs(episode["index"])),
                        detail=detail,
                    )
                )

        for alliance in events.alliances:
            a, b = alliance["a"], alliance["b"]
            out.append(
                NarrativeEvent(
                    year=year,
                    type=MARRIAGE_ALLIANCE,
                    trigger=MARRIAGE,
                    settlement=a,
                    other=b,
                    participants=(a, b),
                    magnitude=float(alliance["until"] - year),
                    detail={
                        "spouses": alliance["spouses"],
                        "moved": alliance["moved"],
                        "until": alliance["until"],
                    },
                )
            )

        # how a pact ends decides what the sentence says: a conquest is a
        # betrayal of the record, a lapse is the married generation dying out
        end_triggers = {"conquest": CONQUEST, "abandonment": ATTRITION, "lapsed": DRIFT}
        for end in events.alliance_ends:
            a, b = end["a"], end["b"]
            out.append(
                NarrativeEvent(
                    year=year,
                    type=ALLIANCE_BROKEN,
                    trigger=end_triggers.get(end["reason"], DRIFT),
                    settlement=a,
                    other=b,
                    participants=(a, b),
                    magnitude=float(end["years_held"]),
                    detail={"reason": end["reason"], "years_held": end["years_held"]},
                )
            )

        for secession in events.secessions:
            child, origin = secession["settlement"], secession["origin"]
            out.append(
                NarrativeEvent(
                    year=year,
                    type=CIVIL_WAR if secession["civil_war"] else SETTLEMENT_SECEDED,
                    trigger=DISCONTENT,
                    settlement=child,
                    other=origin,
                    participants=(origin, child),
                    magnitude=float(secession["party"]),
                    detail={
                        "party": secession["party"],
                        "killed": secession["killed"],
                        "civil_war": secession["civil_war"],
                    },
                )
            )

        # the yoke lifting is its own beat, and it is how a subject leaves the
        # recent-conquest table rather than ageing out of it silently
        for settlement, (conquered_year, winner) in list(self._recent_conquest.items()):
            if settlement >= sim.st.n or not sim.st.alive[settlement]:
                continue
            if sim.st.conqueror[settlement] < 0 and year > conquered_year:
                out.append(
                    NarrativeEvent(
                        year=year,
                        type=SETTLEMENT_FREED,
                        trigger=SUBJUGATION,
                        settlement=settlement,
                        other=winner,
                        participants=(winner, settlement),
                        magnitude=float(year - conquered_year),
                        detail={"years_held": year - conquered_year, "held_by": winner},
                    )
                )
                del self._recent_conquest[settlement]

    # -- traits crossing a majority ------------------------------------

    def _majority_crossings(
        self, sim, variants, counts, population, alive, out, provenance
    ) -> None:
        share = counts / np.maximum(population, 1)[None, :, None]
        now: set[tuple[int, int, int]] = set()
        for d in range(self.dims):
            if variants[d].size == 0:
                continue
            hits = np.argwhere(
                (share[d, :, : variants[d].size] >= self.n.majority_threshold)
                & alive[:, None]
            )
            for settlement, dense in hits.tolist():
                now.add((d, settlement, int(variants[d][dense])))

        for key in now - self._majority:
            d, settlement, variant = key
            dense = int(np.searchsorted(variants[d], variant))
            previous = self._previous_majority_value(d, settlement)
            trigger, detail, other = self._why(sim, settlement, d, variant)
            out.append(
                NarrativeEvent(
                    year=sim.year,
                    type=TRAIT_MAJORITY_GAINED,
                    trigger=trigger,
                    settlement=settlement,
                    other=other,
                    dimension=self.names[d],
                    from_value=(
                        self._value_name(sim, d, previous) if previous is not None else None
                    ),
                    to_value=self._value_name(sim, d, variant),
                    participants=tuple(x for x in (settlement, other) if x is not None),
                    magnitude=float(share[d, settlement, dense]),
                    detail={
                        **detail,
                        "holders": int(counts[d, settlement, dense]),
                        "population": int(population[settlement]),
                    },
                    causes=self._weigh(provenance, settlement, d, dense),
                )
            )

        for key in self._majority - now:
            d, settlement, variant = key
            if settlement >= population.size or population[settlement] == 0:
                continue
            dense = int(np.searchsorted(variants[d], variant))
            held = (
                int(counts[d, settlement, dense])
                if dense < variants[d].size and variants[d][dense] == variant
                else 0
            )
            out.append(
                NarrativeEvent(
                    year=sim.year,
                    type=TRAIT_MAJORITY_LOST,
                    trigger=DRIFT,
                    settlement=settlement,
                    dimension=self.names[d],
                    from_value=self._value_name(sim, d, variant),
                    participants=(settlement,),
                    magnitude=float(held / max(int(population[settlement]), 1)),
                    detail={"holders": held, "population": int(population[settlement])},
                )
            )
        self._majority = now

    def _previous_majority_value(self, d: int, s: int) -> int | None:
        for dim, settlement, variant in self._majority:
            if dim == d and settlement == s:
                return variant
        return None

    def _why(self, sim, settlement: int, dimension: int, value: int):
        """attribute a majority shift to a cause the simulation actually knows."""
        year = sim.year
        dominant = self._dominant

        lord = int(sim.st.conqueror[settlement])
        if lord >= 0 and dominant is not None and int(dominant[dimension, lord]) == value:
            return CONQUEST, {"conqueror": lord}, lord

        recent = self._recent_conquest.get(settlement)
        if recent and year - recent[0] <= self.n.recent_cause_years:
            winner = recent[1]
            if dominant is not None and winner < dominant.shape[1] and int(dominant[dimension, winner]) == value:
                return CONQUEST, {"conqueror": winner, "conquered_in": recent[0]}, winner

        wave = self._recent_wave.get(settlement)
        if wave and year - wave[0] <= self.n.wave_cause_years:
            origin = wave[1]
            if dominant is not None and origin < dominant.shape[1] and int(dominant[dimension, origin]) == value:
                return MIGRATION_WAVE, {"from_settlement": origin, "movers": wave[2]}, origin

        parent = int(sim.st.parent[settlement])
        founded = int(sim.st.founded[settlement])
        if parent >= 0 and year - founded <= self.n.recent_cause_years:
            if dominant is not None and int(dominant[dimension, parent]) == value:
                return FOUNDER_EFFECT, {"parent": parent, "founded": founded}, parent

        born = self._recent_mutation.get((settlement, dimension, value))
        if born is not None and year - born <= self.n.recent_cause_years:
            return MUTATION, {"mutated_in": born}, None

        return DRIFT, {}, None

    # -- a value leaving or re-entering the world ----------------------

    def _extinctions(self, sim, variants, counts, out) -> None:
        """a variant leaving the world.

        with OPEN novelty this is permanent — ids are never reissued — so the
        confirmation window exists only to avoid reporting a variant that was
        briefly unheld. with a CLOSED set it also guards against a re-roll
        collision looking like a return.

        most minted variants die with a single holder who never taught anyone.
        reporting each of those would bury the log in non-events, so extinction
        is only narratable for a variant that ESTABLISHED — one that at some
        point had `extinction_min_establishment` people practising it.
        """
        year = self._year
        confirm = self.n.extinction_confirm_years
        floor = self.n.extinction_min_establishment

        now = {(d, int(v)) for d in range(self.dims) for v in variants[d].tolist()}

        # start the clock on anything that vanished this year
        for key in self._present - now:
            self._absent_since.setdefault(key, year)

        # then advance every clock already running. `_present` only ever holds
        # LAST year's variants, so iterating it alone sees an absence exactly
        # once and the confirmation window never elapses.
        for key, since in list(self._absent_since.items()):
            if key in now:
                del self._absent_since[key]
                if sim.open_novelty or year - since <= confirm:
                    # open novelty never reissues an id, so a variant that came
                    # back was never really gone
                    continue
                pool = variants[key[0]]
                dense = int(np.searchsorted(pool, key[1]))
                holders = (
                    counts[key[0], :, dense]
                    if dense < pool.size and pool[dense] == key[1]
                    else np.zeros(1, dtype=np.int32)
                )
                where = int(holders.argmax()) if holders.sum() else None
                out.append(
                    NarrativeEvent(
                        year=year,
                        type=TRAIT_REINVENTED,
                        trigger=MUTATION,
                        settlement=where,
                        dimension=self.names[key[0]],
                        to_value=self._value_name(sim, *key),
                        magnitude=float(year - since),
                        participants=(where,) if where is not None else (),
                        detail={
                            "holders": int(holders.sum()),
                            "gone_since": since,
                            "years_gone": year - since,
                            "continuous_with_the_lost_practice": False,
                        },
                    )
                )
                continue

            if year - since == confirm and sim.variants.peak(key[0], key[1]) >= floor:
                out.append(
                    NarrativeEvent(
                        year=since,
                        type=TRAIT_EXTINCT,
                        trigger=DRIFT,
                        dimension=self.names[key[0]],
                        from_value=self._value_name(sim, *key),
                        magnitude=float(sim.variants.peak(*key)),
                        detail={
                            "confirmed_in": year,
                            "absent_years": confirm,
                            "peak_practitioners": sim.variants.peak(*key),
                            "permanent": bool(sim.open_novelty),
                        },
                    )
                )
                if sim.open_novelty:
                    # gone for good; stop carrying it
                    del self._absent_since[key]

        self._present = now

    # -- pairs drifting apart or together ------------------------------

    def _grow_similarity(self, need: int) -> None:
        """settlement ids grow without bound now that slots are minted on
        demand; the pairwise state pads with nan to match."""
        have = self._similarity.shape[0]
        if need <= have:
            return
        size = have
        while size < need:
            size *= 2
        grown = np.full((size, size), np.nan)
        grown[:have, :have] = self._similarity
        self._similarity = grown

    def _divergence(self, sim, dominant, alive, out, provenance, variants) -> None:
        live = np.flatnonzero(alive)
        if live.size < 2:
            return
        self._grow_similarity(sim.st.n)
        vectors = dominant[:, live]                       # (dims, live)
        agree = np.zeros((live.size, live.size), dtype=np.int16)
        for d in range(self.dims):
            agree += (vectors[d][:, None] == vectors[d][None, :]).astype(np.int16)
        similarity = agree.astype(np.float32) / self.dims

        # only pairs that could plausibly know each other, plus kin at any range
        x, y = sim.st.x[live], sim.st.y[live]
        distance = np.hypot(x[:, None] - x[None, :], y[:, None] - y[None, :])
        tracked = distance <= self.cfg.world.interaction_radius
        parents = sim.st.parent[live]
        for i in range(live.size):
            parent = int(parents[i])
            if parent < 0:
                continue
            match = np.flatnonzero(live == parent)
            if match.size:
                tracked[i, match[0]] = True
                tracked[match[0], i] = True

        iu = np.triu_indices(live.size, k=1)
        for i, j in zip(iu[0][tracked[iu]].tolist(), iu[1][tracked[iu]].tolist()):
            a, b = int(live[i]), int(live[j])
            now = float(similarity[i, j])
            before = self._similarity[a, b]
            self._similarity[a, b] = now
            self._similarity[b, a] = now
            if np.isnan(before):
                continue
            kin = int(sim.st.parent[a]) == b or int(sim.st.parent[b]) == a
            diverging = before >= self.n.divergence_threshold > now
            converging = before < self.n.convergence_threshold <= now
            if not (diverging or converging):
                continue

            cause, extra = self._pair_cause(sim, a, b, diverging)
            if diverging and kin:
                cause, extra = LINEAGE_SPLIT, {"parent": b if int(sim.st.parent[a]) == b else a}
            out.append(
                NarrativeEvent(
                    year=sim.year,
                    type=CULTURE_DIVERGED if diverging else CULTURE_CONVERGED,
                    trigger=cause,
                    settlement=a,
                    other=b,
                    participants=(a, b),
                    magnitude=now,
                    detail={
                        "shared_customs": int(round(now * self.dims)),
                        "of": self.dims,
                        "was": round(float(before), 3),
                        "kin": kin,
                        **extra,
                    },
                    # what has been shaping the culture that moved
                    causes=self._settlement_weights(provenance, a, dominant, variants),
                )
            )

    def _pair_cause(self, sim, a: int, b: int, diverging: bool) -> tuple[str, dict]:
        """why did these two grow apart, or grow alike?

        direction matters. people moving from b into a make a and b MORE alike,
        so a wave between the pair can explain convergence and never explains
        divergence — for that, the wave has to have come from somewhere else.
        the first version ignored this and cheerfully reported that two
        settlements drifted apart because of migration between them.
        """
        if int(sim.st.conqueror[a]) == b:
            return CONQUEST, {"conqueror": b}
        if int(sim.st.conqueror[b]) == a:
            return CONQUEST, {"conqueror": a}

        for settlement, other in ((a, b), (b, a)):
            wave = self._recent_wave.get(settlement)
            if not wave or sim.year - wave[0] > self.n.wave_cause_years:
                continue
            origin, movers = wave[1], wave[2]
            detail = {"from_settlement": origin, "movers": movers, "into": settlement}
            if diverging:
                if origin not in (a, b):
                    # a THIRD culture arriving pulls this pair apart
                    return MIGRATION_WAVE, detail
            elif origin == other:
                return MIGRATION_WAVE, detail  # they mixed, so they converged

        if diverging:
            # a RECENT conquest by a third party plausibly pulled one of them
            # away. standing subjugation does not qualify: most settlements are
            # under someone's boot most of the time, so "is subjugated" is
            # background, not a cause — using it attributed half of all
            # divergence to conquest, which is attribution theatre.
            for settlement in (a, b):
                recent = self._recent_conquest.get(settlement)
                if recent and sim.year - recent[0] <= self.n.recent_cause_years:
                    return CONQUEST, {"conqueror": recent[1], "conquered": settlement}

        return DRIFT, {}

    # -- mutations that stuck ------------------------------------------

    def _note_migration_waves(self, events, population) -> None:
        """a wave is SUSTAINED inflow, not one year's arrivals.

        migration in this model is a trickle — a few thousandths of a
        population per year, spread over neighbours — so no single year ever
        looks like a wave. requiring a threshold within one year found none at
        all; requiring it within one year and no minimum count found "waves" of
        two people. accumulating arrivals from one origin over a window finds
        the thing the word actually means.
        """
        year = self._year
        window = self.n.wave_window_years

        for batch in events.moved:
            if batch.destination.size == 0:
                continue
            pairs, tally = np.unique(
                np.stack([batch.origin, batch.destination]), axis=1, return_counts=True
            )
            for k in range(pairs.shape[1]):
                origin, destination = int(pairs[0, k]), int(pairs[1, k])
                self._arrivals.setdefault((destination, origin), []).append(
                    (year, int(tally[k]))
                )

        for key, arrivals in list(self._arrivals.items()):
            kept = [(y, c) for y, c in arrivals if year - y < window]
            if not kept:
                del self._arrivals[key]
                continue
            self._arrivals[key] = kept
            destination, origin = key
            movers = sum(c for _, c in kept)
            pop = int(population[destination]) if destination < population.size else 0
            if (
                pop
                and movers >= self.n.migration_wave_minimum
                and movers / pop >= self.n.migration_wave_share
            ):
                self._recent_wave[destination] = (year, origin, movers)

    def _mutations(self, sim, events, variants, counts, out) -> None:
        year = sim.year
        for batch in events.mutated:
            for settlement, dimension, value in zip(
                batch.settlement.tolist(), batch.dimension.tolist(), batch.new_value.tolist()
            ):
                self._recent_mutation[(settlement, dimension, value)] = year
                dense = int(np.searchsorted(variants[dimension], value))
                if dense >= variants[dimension].size or variants[dimension][dense] != value:
                    in_settlement = in_world = 0
                else:
                    in_settlement = int(counts[dimension, settlement, dense])
                    in_world = int(counts[dimension, :, dense].sum())
                self._pending.append(
                    _PendingMutation(
                        check_year=year
                        + self.n.generation_years * self.n.mutation_survival_generations,
                        born_year=year,
                        settlement=settlement,
                        dimension=dimension,
                        value=value,
                        novel_in_settlement=in_settlement <= 1,
                        novel_in_world=in_world <= 1,
                    )
                )

        if not self._pending:
            return
        still_pending = []
        for pending in self._pending:
            if pending.check_year > year:
                still_pending.append(pending)
                continue
            pool = variants[pending.dimension]
            dense = int(np.searchsorted(pool, pending.value))
            holders = (
                int(counts[pending.dimension, pending.settlement, dense])
                if dense < pool.size and pool[dense] == pending.value
                else 0
            )
            if holders > 0:
                out.append(
                    NarrativeEvent(
                        year=year,
                        type=MUTATION_SURVIVED,
                        trigger=MUTATION,
                        settlement=pending.settlement,
                        dimension=self.names[pending.dimension],
                        to_value=self._value_name(sim, pending.dimension, pending.value),
                        participants=(pending.settlement,),
                        magnitude=float(self.n.mutation_survival_generations),
                        detail={
                            "arose_in": pending.born_year,
                            "generations": self.n.mutation_survival_generations,
                            "years": year - pending.born_year,
                            "holders": holders,
                            "novel_in_settlement": pending.novel_in_settlement,
                            "novel_in_world": pending.novel_in_world,
                        },
                    )
                )
        self._pending = still_pending

    # -- housekeeping ---------------------------------------------------

    _year = 0

    def _expire(self, year: int) -> None:
        horizon = self.n.recent_cause_years
        self._recent_wave = {
            k: v for k, v in self._recent_wave.items()
            if year - v[0] <= max(horizon, self.n.wave_cause_years)
        }
        self._recent_mutation = {
            k: v for k, v in self._recent_mutation.items() if year - v <= horizon
        }


# ---- turning a row back into a sentence ---------------------------------


def _place(settlement) -> str:
    return f"settlement {settlement}"


def _because(trigger: str, other, detail: dict) -> str:
    if trigger == CONQUEST:
        who = detail.get("conqueror", other)
        return f" following its conquest by {_place(who)}" if who is not None else " following conquest"
    if trigger == MIGRATION_WAVE:
        movers = detail.get("movers")
        origin = detail.get("from_settlement", other)
        if origin is not None:
            return f" after an influx of {movers} people from {_place(origin)}" if movers else \
                   f" after an influx from {_place(origin)}"
        return " after a wave of migration"
    if trigger == FOUNDER_EFFECT:
        parent = detail.get("parent", other)
        return f" — the custom it was founded with, from {_place(parent)}" if parent is not None else \
               " — the custom it was founded with"
    if trigger == MUTATION:
        arose = detail.get("mutated_in")
        return f" — a mutation that arose there in year {arose}" if arose else " through mutation"
    if trigger == LINEAGE_SPLIT:
        return " — a daughter settlement parting from its founding line"
    if trigger == SUBJUGATION:
        return ""
    if trigger == WAR_LOSSES:
        by = detail.get("conquered_by")
        return f", never recovering from its conquest by {_place(by)}" if by is not None else \
               ", never recovering from war"
    if trigger == ATTRITION:
        return ", dwindling away"
    if trigger == DRIFT:
        return ""
    return ""


CHANNEL_PHRASE = {
    CONQUEST: "the hand of its conqueror",
    MIGRATION_WAVE: "incomers settling among them",
    NEIGHBOUR_CONTACT: "traffic with its neighbours",
    FOUNDER_EFFECT: "the customs its founders carried out",
    MUTATION: "invention on the spot",
    DRIFT: "ordinary local habit",
}


def attribution(event: NarrativeEvent, floor: float = 0.06) -> str:
    """the clause that carries the PROPORTIONS.

    the whole reason causes are weighted is that migration's influence is
    diffuse: it never wins outright, so a renderer that names one winner erases
    it. drift is treated as the background rather than a finding — it is nearly
    always the largest share, and saying so every time buries the interesting
    part.
    """
    ranked = [
        (cause, weight)
        for cause, weight in event.ranked_causes()
        if cause != DRIFT and weight >= floor
    ]
    if not ranked:
        return " through ordinary local habit, with no outside hand in it"

    def phrase(cause, weight):
        return f"{CHANNEL_PHRASE.get(cause, cause)} ({weight * 100:.0f}%)"

    lead = phrase(*ranked[0])
    if len(ranked) == 1:
        return f" — carried chiefly by {lead}"
    second = phrase(*ranked[1])
    # the narrative contrast: "not by conquest but by decades of quiet traffic"
    if ranked[0][1] >= ranked[1][1] * 1.6:
        return f" — carried chiefly by {lead}, not {second}"
    return f" — carried by {lead} and {second} together"


def source_order(events):
    """Stable dependency order for new sources, without changing old runs."""
    by_key = {event.detail.get('key'): index for index, event in enumerate(events) if event.detail.get('key')}
    if len(by_key) != sum(bool(event.detail.get('key')) for event in events):
        raise ValueError('duplicate canonical event source key')
    pending, emitted, result = list(enumerate(events)), set(), []
    while pending:
        progressed = False
        for item in pending[:]:
            index, event = item
            sources = {link.get('source_key') for name in ('links', 'references') for link in event.detail.get(name, [])}
            if any(key in by_key and by_key[key] not in emitted for key in sources):
                continue
            result.append(event)
            emitted.add(index)
            pending.remove(item)
            progressed = True
        if not progressed:
            raise ValueError('cyclic canonical event source links')
    return result


def narrate(event: NarrativeEvent | dict) -> str:
    """one row, one sentence. deterministic, offline, no model involved."""
    if isinstance(event, dict):
        event = NarrativeEvent(**{k: v for k, v in event.items() if k in NarrativeEvent.__annotations__})
    e = event
    detail = e.detail or {}
    year = f"Year {e.year}:"
    trait = (e.dimension or "").replace("_", " ")

    if e.trigger == LIFE or detail.get('model') == 'life-v1':
        from .life_narrative import sentence
        return sentence(e)

    if e.type in {'memory_formed', 'memory_retold', 'memory_carried'}:
        action = {'memory_formed': 'recorded an account of', 'memory_retold': 'retold an account of',
                  'memory_carried': 'received an account of'}[e.type]
        claim = detail.get('claim', {})
        text = claim.get('text', 'an earlier event') if isinstance(claim, dict) else 'an earlier event'
        return f"{year} People in {_place(e.settlement)} {action} the past: {text} (a recorded belief)."
    if e.type == 'ritual_held':
        return f"{year} People in {_place(e.settlement)} held a recorded observance using resources and productive labor."
    if e.type == 'ritual_deferred':
        return f"{year} People in {_place(e.settlement)} deferred a planned observance."
    if e.type == 'settlement_resettled':
        return f"{year} Settlers from {_place(e.other)} established {_place(e.settlement)} at the abandoned site of {_place(detail.get('former_settlement'))}."
    if e.type in {'faction_decision', 'breeding_selected'}:
        description = {'faction_decision': 'Civic groups made a recorded resource decision',
                       'breeding_selected': 'Paid selection changed locally inherited crop or livestock characteristics'}[e.type]
        return f"{year} {description} in {_place(e.settlement)}."
    if e.type == 'food_trade' and e.other is not None:
        return f"{year} Food was traded between {_place(e.settlement)} and {_place(e.other)}."
    if e.type in ECOLOGY_OUTCOMES:
        return f"{year} {ECOLOGY_OUTCOMES[e.type]} in {_place(e.settlement)}."

    if e.type in {"trade_route_opened", "trade_route_closed"}:
        action = "opened" if e.type.endswith("opened") else "closed"
        return f"{year} A trade route {action} between {_place(e.settlement)} and {_place(e.other)}."
    if e.type == "outbreak":
        cases = detail.get('cases', 0)
        return f"{year} Disease broke out in {_place(e.settlement)}, with {cases} {'case' if cases == 1 else 'cases'} recorded at onset."
    if e.type == "disease_deaths":
        deaths = detail.get('deaths', 0)
        return f"{year} Disease caused {deaths} {'death' if deaths == 1 else 'deaths'} in {_place(e.settlement)}."
    if e.type == "epidemic_ended":
        return f"{year} The outbreak in {_place(e.settlement)} ended after {detail.get('cases', 0)} cases and {detail.get('deaths', 0)} deaths from disease."
    if e.type == ERA_ENTERED:
        return f"{year} {_place(e.settlement).capitalize()} entered {detail.get('era', 'a new age')}."
    if e.type == ERA_LOST:
        return f"{year} {_place(e.settlement).capitalize()} lost {detail.get('previous_era', 'its advanced crafts')}, returning to {detail.get('era', 'an earlier age')}."
    if e.type == SETTLEMENT_FOUNDED:
        party = detail.get("party")
        if e.trigger == WORLD_START:
            return (
                f"{year} {_place(e.settlement).capitalize()} stood at the world's "
                f"beginning, {party} people strong."
            )
        return (
            f"{year} {_place(e.settlement).capitalize()} was founded from "
            f"{_place(e.other)} by a party of {party}."
        )
    if e.type == SETTLEMENT_CONQUERED:
        killed = detail.get("killed", 0)
        if detail.get('memory_contributed'):
            pressure = 'Food pressure and remembered grievance' if detail.get('shortage_contributed') else 'Remembered grievance'
            return (f"{year} {pressure} helped prompt {_place(detail['instigator'])} to attack "
                    f"{_place(detail['intended_target'])}; {_place(e.other)} won and conquered "
                    f"{_place(e.settlement)}{f', killing {killed}' if killed else ''}.")
        if detail.get('shortage_contributed'):
            return (f"{year} Food pressure helped prompt {_place(detail['instigator'])} to attack "
                    f"{_place(detail['intended_target'])}; {_place(e.other)} won and conquered "
                    f"{_place(e.settlement)}{f', killing {killed}' if killed else ''}.")
        return (
            f"{year} {_place(e.other).capitalize()} conquered {_place(e.settlement)}"
            f"{f', killing {killed}' if killed else ''}."
        )
    if e.type == SETTLEMENT_FREED:
        held = detail.get("years_held")
        return (
            f"{year} {_place(e.settlement).capitalize()} threw off {_place(e.other)} "
            f"after {held} years under its rule."
        )
    if e.type == SETTLEMENT_ABANDONED:
        return f"{year} {_place(e.settlement).capitalize()} was abandoned{_because(e.trigger, e.other, detail)}."
    if e.type == TRAIT_MAJORITY_GAINED:
        share = f"{100 * (e.magnitude or 0):.0f}%"
        was = f", displacing {e.from_value}," if e.from_value and e.from_value != e.to_value else ""
        return (
            f"{year} {e.to_value} became the majority {trait} in {_place(e.settlement)}"
            f"{was} held by {share} of its people{attribution(e)}."
        )
    if e.type == TRAIT_MAJORITY_LOST:
        share = f"{100 * (e.magnitude or 0):.0f}%"
        return (
            f"{year} {e.from_value} lost its majority as the {trait} of "
            f"{_place(e.settlement)}, down to {share} of its people."
        )
    if e.type == TRAIT_EXTINCT:
        absent = detail.get("absent_years")
        return (
            f"{year} no one alive held {e.from_value} as their {trait}, and none did "
            f"for the {absent} years that followed."
        )
    if e.type == TRAIT_REINVENTED:
        gone = detail.get("years_gone")
        where = f" in {_place(e.settlement)}" if e.settlement is not None else ""
        return (
            f"{year} a {trait} indistinguishable from the long-lost {e.to_value} arose "
            f"independently{where}, {gone} years after the last of its practitioners "
            f"died — no thread connects them."
        )
    if e.type in (CULTURE_DIVERGED, CULTURE_CONVERGED):
        shared, of = detail.get("shared_customs"), detail.get("of")
        moved = "drifted apart, now sharing only" if e.type == CULTURE_DIVERGED else \
                "grew alike, now sharing"
        # the structural circumstance names the specific party; the attribution
        # clause supplies the proportions. both, not one or the other.
        circumstance = _because(e.trigger, e.other, detail)
        return (
            f"{year} {_place(e.settlement).capitalize()} and {_place(e.other)} {moved} "
            f"{shared} of {of} customs{circumstance}{attribution(e)}."
        )
    if e.type == DROUGHT:
        if e.settlement is not None:
            return f"{year} The rains failed at {_place(e.settlement)}, beginning a drought."
        return f"{year} The rains failed, and a drought settled over the land."
    if e.type == DROUGHT_BROKE:
        years_dry = detail.get("years")
        if e.settlement is not None:
            return f"{year} The drought at {_place(e.settlement)} broke after {years_dry} years."
        return (
            f"{year} The drought broke after {years_dry} years, and the land "
            f"remembered how to be green."
        )
    if e.type == FLOOD:
        killed = detail.get("killed", 0)
        return (
            f"{year} The river rose over its banks at {_place(e.settlement)}"
            f"{f', taking {killed} people with it' if killed else ''}."
        )
    if e.type == MARRIAGE_ALLIANCE:
        return (
            f"{year} {_place(e.settlement).capitalize()} and {_place(e.other)} sealed "
            f"an alliance by marriage between their leading families."
        )
    if e.type == ALLIANCE_BROKEN:
        held = detail.get("years_held")
        reason = detail.get("reason")
        if reason == "conquest":
            return (
                f"{year} the alliance between {_place(e.settlement)} and "
                f"{_place(e.other)} was broken by conquest after {held} years."
            )
        if reason == "abandonment":
            return (
                f"{year} the alliance between {_place(e.settlement)} and "
                f"{_place(e.other)} ended when one of them stood empty."
            )
        return (
            f"{year} the alliance between {_place(e.settlement)} and {_place(e.other)} "
            f"lapsed after {held} years, its marriages passing out of living memory."
        )
    if e.type == SETTLEMENT_SECEDED:
        party = detail.get("party")
        return (
            f"{year} {party} people who no longer kept the customs of "
            f"{_place(e.other)} walked out together and founded {_place(e.settlement)}."
        )
    if e.type == CIVIL_WAR:
        party = detail.get("party")
        killed = detail.get("killed", 0)
        return (
            f"{year} {_place(e.other).capitalize()} turned on itself"
            f"{f', killing {killed},' if killed else ''} and the losing faction of "
            f"{party} fought its way out to found {_place(e.settlement)}."
        )
    if e.type == MUTATION_SURVIVED:
        arose = detail.get("arose_in")
        generations = detail.get("generations")
        scope = (
            "unknown anywhere in the world"
            if detail.get("novel_in_world")
            else "new to the settlement"
        )
        return (
            f"{year} the {trait} {e.to_value}, which arose in {_place(e.settlement)} in year "
            f"{arose} and was then {scope}, has survived {generations} generations "
            f"({detail.get('holders')} still hold it)."
        )
    return f"{year} {e.type} in {_place(e.settlement)} ({e.trigger})."
