"""one complete md per settlement, plus an index — the primary reading surface.

promoted from the session script that first built settlements/. scratch output
is isolated by run; deliberately kept runs may be exported into a
generator-owned subtree of the one life vault. every cross-reference is an
obsidian wikilink, qualified by world and run in vault mode so identical
filenames from different runs never collide. Stable ids remain in link targets;
readers see the settlement's name in headings and prose.

sections per file:
  1. header — the current endonym, then the name's whole history: founding
     name, each rename with what changed, what others call it, and any
     imposed names with their intervals
  2. who they were — founders and every named figure whose home this was
  3. what they have — the line's material profile plus this settlement's drift
  4. the customs — every custom that held the majority here, with its years
  5. chronicle — every event the settlement was part of, attributed to its
     named leaders, in a settlement's own file always using its own name for
     itself

render generates nothing and calls no model. importing flavor or providers
here is forbidden (tests/test_no_llm_in_tick.py enforces it), so the three
helpers it needs — the lineage walk, dim#id resolution, the bolding stash —
are small and local.
"""

from __future__ import annotations

import ctypes
import errno
import fcntl
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
from collections import defaultdict
import dataclasses
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import monuments, queries
from .config import MonumentsCfg
from .terrain import regions_for

_WORLD_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_GENERATOR_MARKER = ".mores-generated"
_MANIFEST = "manifest.json"
_PREVIOUS = ".previous"
_INDEX_EXCLUDE = [f"{_PREVIOUS}/**"]
_UNPUBLISHED_PREFIX = "mores-unpublished-"
# Linux opens complete paths component by component below; O_NOFOLLOW then
# protects each component, including ordinary files opened relative to a fd.
_O_NOFOLLOW_ANY = 0x20000000 if sys.platform == "darwin" else os.O_NOFOLLOW
_RENAME_SWAP = 0x00000002
_RENAME_EXCL = 0x00000004
_RENAME_NOFOLLOW_ANY = 0x00000010
_F_GETPATH = 50
_DIRECTORY_FLAGS = (
    os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | _O_NOFOLLOW_ANY
)
_READ_FLAGS = os.O_RDONLY | os.O_CLOEXEC | _O_NOFOLLOW_ANY


@dataclass(frozen=True)
class RenderTarget:
    root: Path
    run_id: int
    world_slug: str | None = None
    vault_prefix: str | None = None
    anchor: Path | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "root", Path(self.root))
        if self.anchor is not None:
            object.__setattr__(self, "anchor", Path(self.anchor))
        if self.run_id < 1:
            raise ValueError("run id must be positive")


@dataclass(frozen=True)
class RenderManifest:
    run_id: int
    world_slug: str | None
    files: dict[str, str]
    previous: str | None = None


def _frontmatter(
    target: RenderTarget, kind: str, tags: tuple[str, ...] = ()
) -> list[str]:
    if target.world_slug is None:
        return []
    out = [
        "---",
        "domain: worldbuilding",
        f"kind: {kind}",
        "owner: generator",
        "access: private",
        f"world: {target.world_slug}",
        f"run: {target.run_id}",
        "generated: true",
    ]
    if tags:
        # line, region and fate feed obsidian search and the graph view
        out.append("tags:")
        out.extend(f"  - {tag}" for tag in tags)
    out.extend(["---", ""])
    return out


def _note_ref(target: RenderTarget, relative: str, label: str) -> str:
    path = f"{target.vault_prefix}/{relative}" if target.vault_prefix else relative
    return f"[[{path}|{label}]]"


def _remembered_ref(target: RenderTarget, relative: str, label: str) -> str:
    if target.vault_prefix:
        return _note_ref(target, relative, label)
    return f"[[../{relative}|{label}]]"


def _custom_stem(dimension: str, variant: int) -> str:
    # Recorded dimensions are free text. A shared check keeps both disk writes
    # and wiki links inside the same custom page, including for historical runs.
    if (not isinstance(dimension, str) or dimension in ("", ".", "..")
            or any(character in dimension for character in "/\\#[]|")
            or any(ord(character) < 32 for character in dimension)):
        raise ValueError("custom page dimension must be a safe filename and wikilink component")
    return f"{dimension}-{variant}"


def export_vault(conn, run_id: int, world_slug: str, vault: str | Path, *, section: str | None = None) -> Path:
    """export one deliberately kept run into a life-vault world subtree."""
    with conn.cursor() as cur:
        cur.execute("select keep from run where id = %s", (run_id,))
        row = cur.fetchone()
    if row is None:
        raise ValueError(f"no run {run_id}")
    if not row[0]:
        raise ValueError(f"run {run_id} is not kept; scratch runs cannot enter the vault")
    if not _WORLD_SLUG.fullmatch(world_slug):
        raise ValueError(
            "world must be a lowercase world slug using letters, digits, and single hyphens"
        )
    vault_path = Path(vault)
    if vault_path.is_symlink():
        raise ValueError(f"vault target is a symlink: {vault_path}")
    if not vault_path.is_dir():
        raise ValueError(f"vault target is not an existing directory: {vault_path}")
    target = vault_path / "worlds" / world_slug / "generated" / str(run_id)
    if section is not None:
        if not _WORLD_SLUG.fullmatch(section):
            raise ValueError("section must be a lowercase slug")
        target /= section
    current = vault_path
    for part in target.relative_to(vault_path).parts:
        current /= part
        if current.is_symlink():
            raise ValueError(f"vault export target contains a symlink: {current}")
        if current.exists() and not current.is_dir():
            raise ValueError(f"vault export path component is not a directory: {current}")
    try:
        target.resolve(strict=False).relative_to(vault_path.resolve())
    except ValueError:
        raise ValueError("vault export target escapes the vault") from None
    _after_vault_preflight()
    render_target = RenderTarget(
        root=target,
        run_id=run_id,
        world_slug=world_slug,
        vault_prefix=f"worlds/{world_slug}/generated/{run_id}" + (f"/{section}" if section else ""),
        anchor=vault_path,
    )
    _render_bundle(conn, render_target, remembered=True)
    return target


def _after_vault_preflight() -> None:
    """test hook for a namespace change after the readable preflight."""


def _bolded(text: str, names: set[str]) -> str:
    """the world's names bolded, longest first, via the same stash the
    chronicle command uses: each match hides behind a placeholder so a name
    inside an already-bolded name is not re-wrapped, and the sentence keeps
    whichever apostrophe it actually used."""
    matched: list[str] = []

    def stash(m):
        matched.append(m.group(0))
        return f"\x00{len(matched) - 1}\x00"

    for name in sorted(names, key=len, reverse=True):
        # cheap pre-filter before building a regex for every known name
        head = re.split(r"['’\s]", name)[0] if name else ""
        if not name or (len(head) >= 3 and head[:4] not in text):
            continue
        body = "['’]".join(
            re.escape(part) for part in re.split(r"['’]", name)
        )
        text = re.sub(
            r"(?<![\w'’])" + body + r"(?![\w'’])", stash, text
        )
    for i, original in enumerate(matched):
        text = text.replace(f"\x00{i}\x00", f"**{original}**")
    return text


def _monument_line(entry: dict, who) -> str:
    """one monument as reading-surface prose; `who` renders a settlement link."""

    def name(sid):
        return who(sid) if sid is not None else "a settlement lost to the record"

    kind, year = entry["kind"], entry["year"]
    if kind == "founding_shrine":
        if entry.get("world_start"):
            return "the first hearth, tended since the world's start"
        if entry.get("seceded"):
            return (
                f"the founders' shrine of year {year}, raised by the "
                f"walkers-out of {name(entry.get('parent'))}"
            )
        return (
            f"the founding shrine of year {year}, facing back toward "
            f"{name(entry.get('parent'))}"
        )
    if kind == "victory_stone":
        killed = entry.get("killed") or 0
        tail = f" — {killed} fell" if killed else ""
        return f"a victory stone of year {year}, raised over {name(entry.get('over'))}{tail}"
    if kind == "victory_stones":
        first, latest = entry["first"], entry["latest"]
        return (
            f"{entry['count']} victory stones — the first over "
            f"{name(first.get('over'))} (year {first['year']}), the latest over "
            f"{name(latest.get('over'))} (year {latest['year']})"
        )
    if kind == "mass_grave":
        return (
            f"a mass grave of year {year} — {entry['killed']} dead at the "
            f"hands of {name(entry.get('victor'))}"
        )
    if kind == "high_water_mark":
        killed = entry.get("killed") or 0
        tail = f" — the river took {killed}" if killed else ""
        return f"the high-water mark of the flood of year {year}{tail}"
    if kind == "parting_stone":
        parted = (
            "the civil war that made" if entry.get("civil_war")
            else "the walking-out that made"
        )
        return f"the parting stone of year {year} — {parted} {name(entry.get('seceded'))}"
    return f"a marker of year {year} ({kind})"


def _life_section(row, year, names, target, sources):
    """The latest actual census, with links to unique recorded source events."""
    if not isinstance(row, dict):
        return []

    def reference(key):
        if not key:
            return ''
        source = sources.get(key)
        if source is None or source[1] > year:
            return ' (source unavailable)'
        event_id, when, sid, owner = source
        linked = _note_ref(target, f'settlement-{sid}#^event-{event_id}', f'recorded event, year {when}')
        return f' — {linked} (run {owner}, event {event_id})'

    def person(pid):
        return names.person(pid, year)

    def place(sid):
        return _note_ref(target, f'settlement-{sid}', names.name(sid, year))

    out = ['## People and obligations', '',
           f"Census year {year}: {int(row.get('population', 0))} residents. These are the latest saved observations.", '']
    governance = row.get('governance') or {}
    if type(governance.get('leader')) is int:
        since = f", since year {governance['since']}" if type(governance.get('since')) is int else ''
        out.append(f"- Leader: {person(governance['leader'])}{since}" + reference(governance.get('event_key')) + '.')
    elif governance and row.get('population', 0) > 0:
        out.append('- Leadership is vacant' + reference(governance.get('event_key')) + '.')
    dispute = governance.get('dispute')
    if dispute:
        out.append(f"- {person(dispute['challenger'])} maintains a rival leadership claim, bounded through year {dispute['until']}" + reference(dispute.get('event_key')) + '.')
    households = row.get('households') or {}
    if households:
        out.append(f"- Household pressure: {int(households.get('hungry', 0))} hungry; {int(households.get('displaced', 0))} displaced. Mean nutrition {float(households.get('nutrition', 1.)):.0%}.")
        for group in households.get('groups', []):
            blocks = [value for value in group.get('blocked_returns', {}).values()
                      if value.get('since', year + 1) <= year < value.get('blocked_until', 0)]
            separated = len(group.get('locations', [])) > 1
            if not (group.get('displaced') or group.get('nutrition', 1.) < .85 or separated or blocks):
                continue
            members = group.get('members') or []
            label = f"Household including {person(members[0])}" if members else 'Recorded household'
            text = f"- {label}: {len(members)} residents here; nutrition {float(group.get('nutrition', 1.)):.0%}"
            if group.get('deficit_years'):
                text += f" after {group['deficit_years']} consecutive years below food need"
            if group.get('displaced'):
                text += f"; {group['displaced']} displaced"
            if separated:
                text += '; members live across ' + ', '.join(place(sid) for sid in group['locations'])
            key = group.get('hunger_key') or group.get('separation_key') or group.get('last_move_key')
            out.append(text + reference(key) + '.')
            for refusal in blocks:
                out.append(f"- This household's homecoming to {place(refusal['home'])} was delayed at most until year {refusal['blocked_until']} by its host's unfinished project" + reference(refusal.get('event_key')) + '.')
    obligations = row.get('obligations') or {}
    for debt in obligations.get('debts', []):
        if debt.get('status') not in {'active', 'overdue', 'defaulted'} or debt.get('balance', 0.) <= 0:
            continue
        direction = f"Owes {place(debt['creditor'])}" if debt.get('debtor') == row.get('id') else f"Due from {place(debt['debtor'])}"
        out.append(f"- {direction}: {float(debt['balance']):g} person-years of grain; {debt['status']}" + reference(debt.get('event_key')) + '.')
    works = row.get('construction') or {}
    project = works.get('project')
    if project:
        out.append(f"- {project.get('label', 'Public work')}: {float(project['stages']):g} of {project['total_stages']} funded stages; {project['status']}" + reference(project.get('event_key')) + '.')
    for structure in works.get('structures', []):
        out.append(f"- {structure['label']}: condition {float(structure['condition']):.0%}; service capacity {float(structure['capacity']):g} people equivalent" + reference(structure.get('event_key')) + '.')
    occupation = governance.get('occupation')
    if occupation:
        since = (f"since year {occupation['since']}" if type(occupation.get('since')) is int
                 else f"first observed in year {occupation['observed_year']}; its start was not recorded")
        out.append(f"- Under occupation by {place(occupation['occupier'])}, {since}" + reference(occupation.get('event_key')) + '.')
        out.append(f"- Recorded loyalties: {len(occupation.get('resisters', []))} resisters; {len(occupation.get('collaborators', []))} collaborators.")
        if occupation.get('tribute_event_key'):
            out.append(f"- Last recorded tribute: {float(occupation.get('tribute', 0.)):g} wealth units" + reference(occupation['tribute_event_key']) + '.')
    relationships = row.get('relationships')
    if relationships is not None:
        out.extend(['', '### Personal relationships', '',
                    'Feelings describe each named person’s perspective; partnerships are reciprocal. Values are model indices, not percentages of responsibility.', ''])
        for resident in relationships.get('people', []):
            actor = person(resident['person'])
            for tie in resident.get('ties', []):
                peer = person(tie['other_person'])
                if tie['status'] == 'acquaintance' and not tie.get('memories'):
                    continue
                out.append(f"- {actor} → {peer}: {tie['status']}; trust {tie['trust']:.2f}, affection {tie['affection']:.2f}, grievance {tie['grievance']:.2f}" + reference(tie.get('event_key')) + '.')
                for memory in tie.get('memories', []):
                    out.append(f"- {actor}’s memory of {peer}, year {memory['year']}: {names.text(memory.get('basis', 'recorded interaction'), memory['year'])}" + reference(memory.get('event_key')) + '.')
        out.extend(['', 'Routine acquaintances remain available in the Workshop’s full relationship census.'])
    homecoming = row.get('homecoming')
    if homecoming is not None:
        from .homecoming import REASONS
        out.extend(['', '### Trying to get home', ''])
        for goal in homecoming.get('goals', []):
            out.append(f"- {person(goal['agents'][0])}'s household wanted to return to {place(goal['home'])} from year {goal['adopted']}" + reference(goal['started_key']) + '.')
            for step in goal['decisions']:
                out.append(f"- Year {step['year']}: {step['choice']}. {REASONS[step['reason']]}" + reference(step['event_key']))
                if step.get('tradeoff'):
                    from .competing_goals import describe
                    out.extend('- ' + line for line in describe(step['tradeoff'], party_size=len(step['agents'])))
            status = 'still active; the outcome is unobserved' if goal['status'] == 'active' else f"closed in year {goal['updated']}"
            out.append(f"- Goal {status}: {len(goal['returned'])} returned, {len(goal['settled'])} settled elsewhere, {len(goal['lost'])} died without resolving their goal" + reference(goal.get('outcome_key')) + '.')
    knowledge = row.get('knowledge')
    if knowledge is not None:
        out.extend(['', '### Knowledge, secrets and rumors', '',
                    'Characters know only their own reports. Recorded facts are shown separately for the reader.', ''])
        for resident in knowledge.get('people', []):
            for belief in resident.get('beliefs', []):
                fact=belief['incident']
                action='gave private ration assistance' if fact['kind']=='personal_aid' else 'delayed a household’s homecoming'
                basis={'witness':'direct participant knowledge','hearsay':'unverified report','testimony':'verified witness testimony'}[belief['basis']]
                out.append(f"- {person(resident['person'])}, year {belief['year']}, {basis}: {person(belief['subject'])} {action}. Recorded fact: {person(fact['subject'])} {action}" + reference(belief['event_key']) + reference(fact['source_key']) + '.')
    out.append('')
    return out


def _latest_life(conn, run_id, last_year):
    row = conn.execute('select year,detail from life_snapshot where run_id=%s and year<=%s order by year desc limit 1', (run_id,last_year)).fetchone()
    if row is None:
        return None, {}, {}
    year, value = row
    records = {entry['id']: entry for entry in value.get('settlements', []) if isinstance(entry, dict) and type(entry.get('id')) is int}
    keys = set()

    def collect(value):
        if isinstance(value, dict):
            for item in value.values():
                collect(item)
        elif isinstance(value, list):
            for item in value:
                collect(item)
        elif isinstance(value, str) and re.fullmatch(r'[a-z_]+:\d+:[\w:]+', value):
            keys.add(value)

    collect(value)
    sources = defaultdict(list)
    if keys:
        for ident, when, sid, key, owner in conn.execute('''select e.id,e.year,e.settlement_id,e.detail->>'key',p.run_id
                from narrative_event e join public.narrative_event p on p.id=e.id
                where e.run_id=%s and e.detail->>'key'=any(%s)''', (run_id,sorted(keys))):
            if sid is not None:
                sources[key].append((ident,when,sid,owner))
    return year, records, {key: values[0] for key, values in sources.items() if len(values) == 1}


def _render_settlements_into(
    conn, run_id: int, out_path: Path, target: RenderTarget
) -> int:
    """write settlement-N.md for every settlement, plus index.md into staging.

    returns the number of settlement files written.
    """
    from .continuation import prepare_reads
    from .place_names import from_database
    prepare_reads(conn, run_id)
    places = from_database(conn, run_id)
    with conn.cursor() as cur:
        cur.execute("select last_year, parent_run_id, start_year from run where id = %s", (run_id,))
        row = cur.fetchone()
        if row is None:
            raise ValueError(f"no run {run_id}")
        last_year, parent_run, start_year = row
    life_year, life_records, life_sources = _latest_life(conn, run_id, last_year)

    labels = {
        (d, v): lab
        for d, v, lab in conn.execute(
            "select dimension, variant_id, label from trait_variant where run_id=%s",
            (run_id,),
        )
    }
    narrations = {
        int(s.split(":")[1]): t
        for s, t in conn.execute(
            "select subject, text from flavor_text "
            "where run_id=%s and kind='event_narration'", (run_id,),
        )
    }
    descriptions = dict(conn.execute(
        "select subject, text from flavor_text "
        "where run_id=%s and kind='custom_description'", (run_id,),
    ))
    materials = {
        s: d
        for s, d in conn.execute(
            "select subject, detail from flavor_text "
            "where run_id=%s and kind='material_profile'", (run_id,),
        )
    }
    settlements = {
        i: {"parent": p, "founded": f, "extinct": e, "x": x, "y": y}
        for i, p, f, e, x, y in conn.execute(
            "select id, parent_id, founded, extinct, x, y from settlement "
            "where run_id=%s order by id", (run_id,),
        )
    }
    terrain = regions_for(conn, run_id)

    # -- what stands here: monuments derived from the chronicle ---------
    config_row = conn.execute(
        "select config from run where id=%s", (run_id,)
    ).fetchone()
    stored_config = (config_row[0] if config_row else None) or {}
    monuments_cfg = MonumentsCfg(
        **{
            f.name: stored_config[f"monuments.{f.name}"]
            for f in dataclasses.fields(MonumentsCfg)
            if f"monuments.{f.name}" in stored_config
        }
    )
    monument_events = [
        {"year": y, "type": t, "settlement": s, "other": o, "detail": d or {}}
        for y, t, s, o, d in conn.execute(
            "select year, type, settlement_id, other_id, detail "
            "from narrative_event where run_id=%s and type in "
            "('settlement_founded', 'settlement_conquered', 'flood', "
            "'settlement_seceded', 'civil_war') order by year, id",
            (run_id,),
        )
    ]
    stands = monuments.derive(monument_events, monuments_cfg)
    ruins = monuments.ruins_near(settlements, monuments_cfg.ruin_sight_radius)

    # -- the name layer -----------------------------------------------
    founding: dict[int, str] = {}
    renames: dict[int, list] = defaultdict(list)
    line_names: dict[int, str] = {}
    exonyms: dict[int, list] = defaultdict(list)   # target -> [(observer, name)]
    imposed: dict[int, list] = defaultdict(list)   # target -> [(detail, name)]
    festivals: dict[int, list] = defaultdict(list)  # lineage -> [(detail, name)]
    figures: dict[int, str] = {}
    names_for_bolding = {lab for lab in labels.values() if lab and "#" not in lab}
    for kind, subject, text, detail in conn.execute(
        "select kind, subject, text, detail from flavor_text where run_id=%s "
        "and kind in ('settlement_name', 'line_name', 'exonym', "
        "'imposed_name', 'figure_name', 'dynasty_name', 'festival')", (run_id,),
    ):
        names_for_bolding.add(text)
        detail = detail or {}
        body = subject.split(":", 1)[1]
        if kind == "settlement_name":
            if "@" in body:
                sid, year = body.split("@")
                renames[int(sid)].append(
                    (int(year), text, detail.get("changed") or {})
                )
            else:
                founding[int(body)] = text
        elif kind == "line_name":
            line_names[int(body)] = text
        elif kind == "exonym":
            # the loop variable must not shadow the `target` parameter —
            # doing so turned it into a str and broke every later frontmatter
            observer, named_sid = body.split(":")
            exonyms[int(named_sid)].append((int(observer), text))
        elif kind == "imposed_name":
            imposed[int(detail.get("settlement", body.split(":")[0]))].append(
                (detail, text)
            )
        elif kind == "festival":
            festival_line, _ = body.split(":")
            festivals[int(festival_line)].append((detail, text))
        elif kind == "figure_name":
            figures[int(body)] = text
    for sid in renames:
        renames[sid].sort()

    rank1: dict[int, list[int]] = defaultdict(list)
    for event_id, agent in conn.execute(
        "select event_id, agent_id from narrative_principal "
        "where run_id=%s and rank=1 order by event_id, settlement_id", (run_id,),
    ):
        rank1[event_id].append(agent)
    founded_event = {
        s: e
        for e, s in conn.execute(
            "select id, settlement_id from narrative_event "
            "where run_id=%s and type='settlement_founded'", (run_id,),
        )
    }

    def lineage_of(sid):
        while settlements.get(sid, {}).get("parent") is not None:
            sid = settlements[sid]["parent"]
        return sid

    def name_at(sid, year=None):
        """the endonym in force at `year`; None past the end means current."""
        current = founding.get(sid)
        for y, name, _ in renames.get(sid, []):
            if year is not None and y > year:
                break
            current = name
        return current or places.name(sid, last_year if year is None else year)

    def link(sid, year=None):
        name = name_at(sid, year)
        return _note_ref(target, f"settlement-{sid}", name)

    def resolve(dim, val):
        """seed values arrive bare, minted variants as 'dim#id'."""
        if val is None:
            return None, "?"
        head, sep, tail = str(val).partition("#")
        if sep and tail.isdigit():
            lab = labels.get((dim, int(tail)))
            key = f"custom:{dim}:{tail}"
            if lab and "#" not in lab:
                return key, lab
            return key, str(val)
        return None, str(val)  # seeds have no description key

    def event_line(ev, own_sid):
        eid, year, typ, s, other, dim, frm, to, trigger, magnitude, detail = ev

        def who(sid_):
            # a settlement's own file always uses its own name for itself;
            # everyone else is a wikilink, so the graph view sees the war
            if sid_ is None:
                return "an unknown settlement"
            name = name_at(sid_, year)
            return (
                f"**{name}**"
                if sid_ == own_sid
                else _note_ref(target, f"settlement-{sid_}", name)
            )

        d = dim.replace("_", " ") if dim else ""
        if typ == "settlement_founded":
            party = (detail or {}).get("party")
            if (detail or {}).get("world_start"):
                return f"{who(s)} founded at the world's start ({party} people)"
            return f"{who(s)} founded by {who(other)} (party of {party})"
        if typ == "settlement_conquered":
            return f"{who(s)} conquered by {who(other)}"
        if typ == "settlement_freed":
            return f"{who(s)} freed from {who(other)}"
        if typ == "trait_majority_gained":
            return f"*{resolve(dim, to)[1]}* became the majority {d} in {who(s)}"
        if typ == "trait_majority_lost":
            return f"*{resolve(dim, frm)[1]}* lost its majority as {d} in {who(s)}"
        if typ == "trait_extinct":
            return f"*{resolve(dim, frm)[1]}* ({d}) died out of {who(s)}"
        if typ == "mutation_survived":
            return f"the new {d} *{resolve(dim, to)[1]}* took root in {who(s)}"
        if typ == "culture_diverged":
            return f"{who(s)} and {who(other)} grew apart into separate cultures"
        if typ == "culture_converged":
            return f"{who(s)} and {who(other)} became one culture"
        if typ in {"trade_route_opened", "trade_route_closed"}:
            return f"trade route {'opened' if typ.endswith('opened') else 'closed'} between {who(s)} and {who(other)}"
        if typ == "outbreak":
            return f"disease broke out in {who(s)} ({(detail or {}).get('cases', 0)} cases recorded at onset)"
        if typ == "disease_deaths":
            return f"{(detail or {}).get('deaths', 0)} people died of disease in {who(s)}"
        if typ == "epidemic_ended":
            return f"the outbreak in {who(s)} ended: {(detail or {}).get('cases', 0)} cases, {(detail or {}).get('deaths', 0)} disease deaths"
        if typ == "era_entered":
            era = (detail or {}).get("era", "a new age")
            return f"{who(s)} entered **{era}**"
        if typ == "era_lost":
            held = (detail or {}).get("previous_era", "its age")
            fell_to = (detail or {}).get("era", "an earlier age")
            return f"{who(s)} lost {held}, falling back to **{fell_to}**"
        from .narrative import narrate
        return places.text(narrate({'year': year, 'type': typ, 'settlement': s,
            'other': other, 'dimension': dim, 'from_value': frm, 'to_value': to,
            'trigger': trigger, 'magnitude': magnitude, 'detail': detail or {}}), year)

    out_path.mkdir(parents=True, exist_ok=True)

    # A continued world's life/event tables include its ancestors. Resolve
    # the named cast once, instead of repeating those large joins per page.
    cast_rows = []
    if settlements:
        _, cast_rows = queries.run(conn, "settlement-figures", {"run_id": run_id, "settlement": None})
    cast_by_settlement = defaultdict(list)
    for person in cast_rows:
        cast_by_settlement[person[-1]].append(person[:-1])

    for sid in sorted(settlements):
        rows = conn.execute(
            """select e.id, e.year, e.type, e.settlement_id, e.other_id,
                      e.dimension, e.from_value, e.to_value, e.trigger,
                      e.magnitude, e.detail,
                      coalesce((select jsonb_object_agg(k.cause, k.weight)
                                  from narrative_cause k
                                 where k.event_id = e.id), '{}'::jsonb)
                 from narrative_event e
                where e.run_id=%s and e.participants @> array[%s::integer]
                order by e.year, e.id""",
            (run_id, sid),
        ).fetchall()

        s = settlements[sid]
        line_root = lineage_of(sid)
        current = name_at(sid)
        heading = f"# {current}"
        if sid in terrain:
            heading += f" — {terrain[sid]['kind']}"
        tags = [f"line-{line_root}"]
        if sid in terrain:
            tags.append(terrain[sid]["kind"])
        tags.append("extinct" if s["extinct"] is not None else "standing")
        out = _frontmatter(target, "settlement", tuple(tags)) + [heading, ""]
        if s["parent"] is None:
            out.append(f"A founding settlement, there from the world's start "
                       f"(year {s['founded']}). Root of founding line {line_root}.")
        else:
            out.append(f"Founded in year {s['founded']} by "
                       f"{link(s['parent'], s['founded'])}, of founding line {line_root}.")
        if line_names.get(line_root):
            out.append(f"Its people call themselves **{line_names[line_root]}**.")
        if s["extinct"] is not None:
            out.append(f"Extinct since year {s['extinct']}.")
        out.append("")

        out.extend(_life_section(life_records.get(sid), life_year, places, target, life_sources))

        # -- the name's history ---------------------------------------
        history = []
        if founding.get(sid):
            history.append(f"named **{founding[sid]}** at its founding")
        for year, name, changed in renames.get(sid, []):
            what = "; ".join(
                f"{d.replace('_', ' ')}: {old} → {new}"
                for d, (old, new) in sorted(changed.items())
            )
            history.append(f"from year {year} written **{name}**"
                           + (f" — {what}" if what else ""))
        others = []
        for observer, exo in sorted(exonyms.get(sid, [])):
            caller = (f"the **{line_names[observer]}**" if line_names.get(observer)
                      else f"line {observer}")
            others.append(f"{caller} (line {observer}) say **{exo}**")
        if others:
            history.append("what others call it: " + "; ".join(others))
        for detail, name in sorted(imposed.get(sid, []),
                                   key=lambda pair: pair[0].get("from_year", 0)):
            conqueror = detail.get("conqueror")
            until = detail.get("to_year")
            span = (f"years {detail.get('from_year')}–{until}"
                    if not detail.get("open")
                    else f"from year {detail.get('from_year')} to the end of the record")
            history.append(
                f"held by {link(conqueror, detail.get('from_year'))}, whose "
                f"records call it **{name}**, {span}"
            )
        if history:
            out.append("## The name")
            out.append("")
            out.extend(f"- {entry}" for entry in history)
            out.append("")

        # -- who they were --------------------------------------------
        def figure_page(agent, name):
            # the wiki's figure page, linked from the settlement so the
            # graph view connects people to places (phase 10)
            return _note_ref(target, f"figures/figure-{agent}", name)

        founders = [(a, figures[a]) for a in rank1.get(founded_event.get(sid), [])
                    if a in figures]
        cast = cast_by_settlement[sid]
        if founders or cast:
            out.append("## Who they were")
            out.append("")
            if founders:
                out.append("Founded under "
                           + ", ".join(figure_page(a, n) for a, n in founders) + ".")
                out.append("")
            for (agent, name, led, first, last, span, born, died, dynasty) in cast:
                life = ""
                if born is not None or died is not None:
                    parts = ([f"b. {born}"] if born is not None else []) \
                        + ([f"d. {died}"] if died is not None else [])
                    life = " (" + ", ".join(parts) + ")"
                entry = (f"{figure_page(agent, name)}{life} — led {led} event(s), "
                         f"years {first}–{last}")
                if dynasty:
                    entry += f", of the **{dynasty}** line"
                out.append(f"- {entry}")
            out.append("")

        # -- what they have -------------------------------------------
        out.append("## What they have")
        out.append("")
        root_det = materials.get(f"material:{line_root}") or {}
        portrait_year = root_det.get('portrait_year')
        if type(portrait_year) is int:
            out.append(f"Founding-line reference around year {portrait_year}; an artistic interpretation of the recorded material culture.")
            out.append("")
        if root_det.get("feel"):
            out.append(f"*{root_det['feel']}*")
            out.append("")
        for key in ("dress", "textiles", "adornment", "hair", "tools",
                    "vessels", "dwelling_interior"):
            if root_det.get(key):
                out.append(f"**{key.replace('_', ' ').title()}** — {root_det[key]}")
                out.append("")
        if sid != line_root:
            own = materials.get(f"material:{sid}") or {}
            if own.get("deviations"):
                out.append(f"**Their own drift** — {own['deviations']}")
                out.append("")

        if festivals.get(line_root):
            out.append("## The festivals")
            out.append("")
            for detail, title in sorted(
                festivals[line_root], key=lambda pair: (
                    pair[0].get("event_year", 0), pair[0].get("event_id", 0)
                )
            ):
                year = detail.get("event_year")
                event_settlement = detail.get("event_settlement", line_root)
                link_to_year = _note_ref(
                    target,
                    f"settlement-{event_settlement}#Year {year}",
                    f"year {year}",
                )
                out.append(f"**{title}** — remembers {link_to_year}.")
                out.append("")
                out.append(detail.get("rite", ""))
                out.append("")

        # -- what stands here: stones, graves, shrines, ruins ----------
        shown, elided = monuments.summarize(
            stands.get(sid, []), monuments_cfg.shown_per_settlement
        )
        seen_ruins = ruins.get(sid, [])
        if shown or seen_ruins:
            out.append(
                "## What remains" if s["extinct"] is not None else "## What stands here"
            )
            out.append("")
            if s["extinct"] is not None:
                out.append(
                    f"Only the ruin, empty since year {s['extinct']} — and among "
                    f"it, what the living years raised:"
                )
                out.append("")
            for entry in shown:
                out.append(f"- {_monument_line(entry, who=lambda t: link(t, entry['year']))}")
            if elided:
                out.append(f"- …and {elided} older marker(s) besides")
            for ruin in seen_ruins:
                ruin_name = name_at(ruin["settlement"], ruin["extinct"])
                ruin_ref = _note_ref(
                    target,
                    f"settlement-{ruin['settlement']}",
                    ruin_name or f"settlement {ruin['settlement']}",
                )
                out.append(
                    f"- within sight: the ruin of {ruin_ref}, "
                    f"empty since year {ruin['extinct']}"
                )
            out.append("")

        # -- the eras: the settlement's climb (and falls) --------------
        era_rows = [
            ev for ev in rows
            if ev[3] == sid and ev[2] in ("era_entered", "era_lost")
        ]
        if era_rows:
            out.append("## The eras")
            out.append("")
            for ev in era_rows:
                year, typ, detail = ev[1], ev[2], ev[10] or {}
                if typ == "era_entered":
                    out.append(f"- year {year} — entered **{detail.get('era', 'a new age')}**")
                else:
                    out.append(
                        f"- year {year} — lost {detail.get('previous_era', 'its age')}, "
                        f"falling back to **{detail.get('era', 'an earlier age')}**"
                    )
            out.append("")

        # -- the customs, across the whole run ------------------------
        # every value that ever held the majority here, with its spans
        spans = defaultdict(list)   # (dim, display, desc_key) -> [(from, to|None)]
        open_span = {}
        order = []
        for ev in rows:
            eid, year, typ, s_, other, dim, frm, to = ev[:8]
            if s_ != sid or typ not in ("trait_majority_gained", "trait_majority_lost"):
                continue
            if typ == "trait_majority_gained":
                key, disp = resolve(dim, to)
                k = (dim, disp, key)
                if k not in open_span:
                    open_span[k] = year
                    if k not in order:
                        order.append(k)
            else:
                key, disp = resolve(dim, frm)
                k = (dim, disp, key)
                start = open_span.pop(k, None)
                if start is not None:
                    spans[k].append((start, year))
        for k, start in open_span.items():
            spans[k].append((start, None))

        out.append("## The customs")
        out.append("")
        out.append("Every custom that held the majority here, in order of "
                   "first adoption, with the years it reigned.")
        out.append("")
        # seed values carry bare labels; their variant id is the label's
        # first appearance in the registry, so the custom page can be linked
        label_ids: dict[tuple[str, str], int] = {}
        for (label_dim, variant_id), label in sorted(labels.items(), key=lambda kv: kv[0]):
            label_ids.setdefault((label_dim, label), variant_id)

        dims_seen = []
        for k in order:
            if k[0] not in dims_seen:
                dims_seen.append(k[0])
        grouped = [k for d in dims_seen for k in order if k[0] == d]
        last_dim = None
        for k in grouped:
            dim, disp, desc_key = k
            if dim != last_dim:
                last_dim = dim
                out.append(f"### {dim.replace('_', ' ')}")
                out.append("")
            merged, interrupted = [], False
            for a, b in sorted(spans[k], key=lambda s_: s_[0]):
                if merged and a - (merged[-1][1] or a) <= 5:
                    merged[-1][1] = b
                    interrupted = True
                else:
                    merged.append([a, b])
            years = ", ".join(
                f"{a}–{b if b is not None else 'end'}" for a, b in merged
            )
            if interrupted:
                years += ", with brief lapses"
            page_id = None
            if "#" not in disp:  # named customs have wiki pages
                if desc_key:
                    page_id = int(desc_key.split(":")[2])
                else:
                    page_id = label_ids.get((dim, disp))
            if page_id is not None:
                out.append(f"{_note_ref(target, f'customs/{_custom_stem(dim, page_id)}', disp)} ({years})")
            else:
                out.append(f"**{disp}** ({years})")
            out.append("")
            desc = descriptions.get(desc_key) if desc_key else None
            if desc:
                out.append(desc)
            elif desc_key is None:
                out.append("*A custom held since before the cultures had names "
                           "for themselves.*")
            else:
                out.append("*Never widespread enough to earn a name.*")
            out.append("")

        # -- chronicle ------------------------------------------------
        out.append("## Chronicle")
        year = None
        for ev in rows:
            eid, ev_year, causes = ev[0], ev[1], ev[11]
            if ev_year != year:
                year = ev_year
                out.append("")
                out.append(f"### Year {year}")
                out.append("")
            narrated = narrations.get(eid)
            if narrated:
                text = _bolded(places.text(narrated, year), names_for_bolding)
            else:
                text = event_line(ev[:11], sid)
                if causes and ev[8] not in {'community', 'life'} and (ev[10] or {}).get('cause_basis') != 'recorded_driver_presence':
                    why = ", ".join(
                        f"{cause.replace('_', ' ')} ({weight:.0%})"
                        for cause, weight in
                        sorted(causes.items(), key=lambda kv: -kv[1])
                    )
                    text += f" — after: {why}"
            leaders = [figures[a] for a in rank1.get(eid, []) if a in figures]
            if leaders and ev[8] != 'life' and (ev[10] or {}).get('model') != 'life-v1' and not any(name in text for name in leaders):
                text += " — led by " + ", ".join(f"**{n}**" for n in leaders)
            out.append(f"- {text} ^event-{eid}")
        out.append("")
        out.append(f"*{len(rows)} events across the run.*")

        (out_path / f"settlement-{sid}.md").write_text("\n".join(out) + "\n")

    # -- the front door ------------------------------------------------
    index = _frontmatter(target, "world-index") + [
        "# The settlements", "",
    ]
    if parent_run is not None:
        index += [f"Run {run_id} continues run {parent_run} after year {start_year}; "
                  f"its new history runs through year {last_year}. Earlier history and names are inherited.", ""]
    index += [
        "Every settlement by name, line, founding year and fate.", "",
        "| settlement | line | founded | fate |",
        "| --- | --- | --- | --- |",
    ]
    for sid, s in sorted(settlements.items()):
        root = lineage_of(sid)
        line_cell = (f"**{line_names[root]}** (line {root})"
                     if line_names.get(root) else f"line {root}")
        fate = (f"extinct {s['extinct']}" if s["extinct"] is not None
                else "standing")
        index.append(f"| {link(sid)} | {line_cell} | {s['founded']} | {fate} |")
    (out_path / "index.md").write_text("\n".join(index) + "\n")

    return len(settlements)


def _render_wiki_into(conn, run_id: int, out_path: Path, target: RenderTarget) -> tuple[int, int, int]:
    """figures/, customs/ and lines/: the run's browsable encyclopedia
    (phase 10). pure renderer work over what phases 1–9 already persist —
    every cross-reference is a wikilink, so the graph view sees the world.
    """
    from .place_names import from_database
    places = from_database(conn, run_id)
    last_year = conn.execute('select last_year from run where id=%s', (run_id,)).fetchone()[0]
    settlements = {
        i: {"parent": p, "founded": f, "extinct": e}
        for i, p, f, e in conn.execute(
            "select id, parent_id, founded, extinct from settlement "
            "where run_id=%s order by id", (run_id,),
        )
    }

    def lineage_of(sid):
        while settlements.get(sid, {}).get("parent") is not None:
            sid = settlements[sid]["parent"]
        return sid

    # current endonym per settlement: the founding name, then the last rename
    names: dict[int, tuple[int, str]] = {}
    line_names: dict[int, str] = {}
    festivals: dict[int, list] = defaultdict(list)
    figures: dict[int, dict] = {}
    dynasties: dict[int, str] = {}
    myths_by_event: dict[int, str] = {}
    for kind, subject, text, detail in conn.execute(
        "select kind, subject, text, detail from flavor_text where run_id=%s "
        "and kind in ('settlement_name', 'line_name', 'figure_name', "
        "'dynasty_name', 'festival', 'myth')", (run_id,),
    ):
        detail = detail or {}
        body = subject.split(":", 1)[1]
        if kind == "settlement_name":
            if "@" in body:
                sid, year = body.split("@")
                sid, year = int(sid), int(year)
            else:
                sid, year = int(body), -1
            if names.get(sid, (-2, ""))[0] < year:
                names[sid] = (year, text)
        elif kind == "line_name":
            line_names[int(body)] = text
        elif kind == "figure_name":
            figures[int(body)] = {"name": text, "detail": detail}
        elif kind == "dynasty_name":
            for member in detail.get("members", []):
                dynasties[int(member)] = text
        elif kind == "festival":
            festivals[int(body.split(":")[0])].append((detail, text))
        elif kind == "myth":
            true_event = detail.get("true_event_id")
            if true_event is not None:
                myths_by_event[int(true_event)] = text

    def wiki_ref(relative: str, label: str) -> str:
        """a link written FROM inside a wiki subdirectory. vault exports link
        by full vault path; scratch surfaces link file-relative."""
        prefix = "" if target.vault_prefix else "../"
        return _note_ref(target, f"{prefix}{relative}", label)

    def place(sid):
        label = places.name(sid, last_year)
        return wiki_ref(f"settlement-{sid}", label)

    def figure_ref(agent):
        return wiki_ref(f"figures/figure-{agent}", figures[agent]["name"])

    # -- figures -------------------------------------------------------
    figure_dir = out_path / "figures"
    figure_dir.mkdir(parents=True, exist_ok=True)
    ids = sorted(figures)
    lives: dict[int, dict] = {i: {} for i in ids}
    children: dict[int, list[int]] = defaultdict(list)
    if ids:
        for agent, year, kind, mother, father, age, home in conn.execute(
            "select agent_id, year, kind, mother_id, father_id, age, "
            "settlement_id from life_event where run_id=%s and agent_id = any(%s)",
            (run_id, ids),
        ):
            record = lives[agent]
            if kind == "birth":
                record.update(born=year, mother=mother, father=father, home=home)
            else:
                record.update(died=year, age=age)
        for child, mother, father in conn.execute(
            "select agent_id, mother_id, father_id from life_event "
            "where run_id=%s and kind='birth' and (mother_id = any(%s) "
            "or father_id = any(%s))", (run_id, ids, ids),
        ):
            for parent in (mother, father):
                if parent in figures:
                    children[parent].append(child)
        led: dict[int, list] = defaultdict(list)
        for agent, event_id, year, type_, sid, other in conn.execute(
            "select p.agent_id, e.id, e.year, e.type, e.settlement_id, "
            "e.other_id from narrative_principal p join narrative_event e "
            "on e.run_id = p.run_id and e.id = p.event_id "
            "where p.run_id=%s and p.rank=1 and p.agent_id = any(%s) "
            "order by e.year, e.id", (run_id, ids),
        ):
            led[agent].append((event_id, year, type_, sid, other))

        for agent in ids:
            info = figures[agent]
            life = lives[agent]
            line = lineage_of(life.get("home")) if life.get("home") is not None else None
            tags = ["figure"] + ([f"line-{line}"] if line is not None else [])
            if agent in dynasties:
                tags.append("dynasty")
            page = _frontmatter(target, "figure", tuple(tags))
            page += [f"# {info['name']}", ""]
            if agent in dynasties:
                page.append(f"Of the **{dynasties[agent]}** line.")
            span = []
            if life.get("born") is not None:
                where = f" in {place(life['home'])}" if life.get("home") is not None else ""
                span.append(f"born year {life['born']}{where}")
            if life.get("died") is not None:
                span.append(f"died year {life['died']}"
                            + (f", aged {life['age']}" if life.get("age") is not None else ""))
            if span:
                page.append(("; ".join(span)).capitalize() + ".")
            kin = []
            for label, parent in (("mother", life.get("mother")), ("father", life.get("father"))):
                if parent in figures:
                    kin.append(f"{label} {figure_ref(parent)}")
            named_children = [c for c in children.get(agent, []) if c in figures]
            if named_children:
                kin.append("children " + ", ".join(figure_ref(c) for c in named_children))
            if kin:
                page.append("Kin: " + "; ".join(kin) + ".")
            page.append("")
            if led.get(agent):
                page.append("## What they led")
                page.append("")
                for event_id, year, type_, sid, other in led[agent]:
                    what = type_.replace("_", " ")
                    entry = f"year {year} — {what}, at {place(sid)}" if sid is not None \
                        else f"year {year} — {what}"
                    if other is not None:
                        entry += f" (with {place(other)})"
                    page.append(f"- {entry}")
                    remembered = myths_by_event.get(event_id)
                    if remembered:
                        page.append(f"  - *as remembered:* {remembered}")
                page.append("")
            (figure_dir / f"figure-{agent}.md").write_text("\n".join(page) + "\n")

    figure_index = _frontmatter(target, "figure-index") + ["# The figures", ""]
    for agent in ids:
        life = lives[agent]
        years = ""
        if life.get("born") is not None or life.get("died") is not None:
            years = (f" ({life.get('born', '?')}–{life.get('died', '—')})")
        figure_index.append(f"- {figure_ref(agent)}{years}")
    (figure_dir / "index.md").write_text("\n".join(figure_index) + "\n")

    # -- customs -------------------------------------------------------
    custom_dir = out_path / "customs"
    custom_dir.mkdir(parents=True, exist_ok=True)
    descriptions = dict(conn.execute(
        "select subject, text from flavor_text "
        "where run_id=%s and kind='custom_description'", (run_id,),
    ))
    variants = conn.execute(
        "select dimension, variant_id, label, parent_id, born_year, born_in, "
        "peak_holders, is_seed, effects from trait_variant where run_id=%s "
        "order by dimension, variant_id", (run_id,),
    ).fetchall()
    by_key = {(d, v): (label, parent) for d, v, label, parent, *_ in variants}
    named = [row for row in variants if "#" not in row[2]]

    def custom_ref(dimension, variant):
        label = by_key.get((dimension, variant), (f"{dimension}#{variant}", None))[0]
        return wiki_ref(f"customs/{_custom_stem(dimension, variant)}", label)

    spread = {
        (dimension, value): (first, last, peak_settlements)
        for dimension, value, first, last, peak_settlements in conn.execute(
            "select dimension, value, min(year), max(year), "
            "count(distinct settlement_id) from culture_census "
            "where run_id=%s group by dimension, value", (run_id,),
        )
    }
    census_row = conn.execute(
        "select max(year) from culture_census where run_id=%s", (run_id,)
    ).fetchone()
    last_census = census_row[0] if census_row else None

    for dimension, variant, label, parent, born_year, born_in, peak, is_seed, effects in named:
        tags = ["custom", dimension] + (["seed"] if is_seed else [])
        page = _frontmatter(target, "custom", tuple(tags))
        page += [f"# {label} ({dimension.replace('_', ' ')})", ""]
        description = descriptions.get(f"custom:{dimension}:{variant}")
        if description:
            page.append(description)
            page.append("")
        if is_seed:
            page.append("A practice held since before the cultures had names "
                        "for themselves.")
        else:
            origin = f"Arose in year {born_year}"
            if born_in is not None:
                origin += f" in {place(born_in)}"
            if parent is not None:
                origin += f", drifting out of {custom_ref(dimension, parent)}"
            page.append(origin + f". At its height {peak} people practised it.")
        if effects:
            worded = ", ".join(
                f"{axis.replace('_', ' ')} ×{value:g}" for axis, value in sorted(effects.items())
            )
            page.append("")
            page.append(f"*A custom with consequences: {worded}.*")
        page.append("")
        census_key = label if is_seed else f"{dimension}#{variant}"
        seen = spread.get((dimension, census_key))
        if seen:
            first, last, breadth = seen
            gone = last_census is not None and last < last_census
            page.append("## Spread")
            page.append("")
            page.append(f"- first counted in a census of year {first}")
            page.append(f"- practised in {breadth} settlement(s) over its life")
            page.append(
                f"- last counted in year {last}" + (" — died out" if gone else " — still practised")
            )
            page.append("")
        descendants = [
            (d, v, lab) for d, v, lab, p, *_ in variants
            if d == dimension and p == variant and "#" not in lab
        ]
        if descendants:
            page.append("## What drifted out of it")
            page.append("")
            page.extend(f"- {custom_ref(d, v)}" for d, v, _ in descendants)
            page.append("")
        (custom_dir / f"{_custom_stem(dimension, variant)}.md").write_text("\n".join(page) + "\n")

    custom_index = _frontmatter(target, "custom-index") + ["# The customs", ""]
    last_dimension = None
    for dimension, variant, label, *_ in named:
        if dimension != last_dimension:
            last_dimension = dimension
            custom_index.append(f"## {dimension.replace('_', ' ')}")
            custom_index.append("")
        custom_index.append(f"- {custom_ref(dimension, variant)}")
    (custom_dir / "index.md").write_text("\n".join(custom_index) + "\n")

    # -- lines ---------------------------------------------------------
    line_dir = out_path / "lines"
    line_dir.mkdir(parents=True, exist_ok=True)
    members: dict[int, list[int]] = defaultdict(list)
    for sid in settlements:
        members[lineage_of(sid)].append(sid)
    for root in sorted(members):
        title = line_names.get(root, f"line {root}")
        page = _frontmatter(target, "line", ("line", f"line-{root}"))
        page += [f"# {title}", ""]
        page.append(f"The founding line of {place(root)}.")
        page.append("")
        page.append("## Settlements")
        page.append("")
        for sid in sorted(members[root]):
            fate = (f"extinct {settlements[sid]['extinct']}"
                    if settlements[sid]["extinct"] is not None else "standing")
            page.append(f"- {place(sid)} — founded {settlements[sid]['founded']}, {fate}")
        page.append("")
        if festivals.get(root):
            page.append("## Festivals")
            page.append("")
            for detail, festival_name in sorted(
                festivals[root], key=lambda pair: pair[0].get("event_year", 0)
            ):
                page.append(f"- **{festival_name}** — remembers year "
                            f"{detail.get('event_year')}")
            page.append("")
        (line_dir / f"line-{root}.md").write_text("\n".join(page) + "\n")

    line_index = _frontmatter(target, "line-index") + ["# The founding lines", ""]
    for root in sorted(members):
        title = line_names.get(root, f"line {root}")
        living = sum(1 for sid in members[root] if settlements[sid]["extinct"] is None)
        line_index.append(
            f"- {wiki_ref(f'lines/line-{root}', title)} — "
            f"{living} of {len(members[root])} settlements standing"
        )
    (line_dir / "index.md").write_text("\n".join(line_index) + "\n")

    # -- the front door learns about its wings -------------------------
    index_path = out_path / "index.md"
    if index_path.exists():
        front = index_path.read_text().rstrip("\n")
        front += "\n\n## The wiki\n\n"
        front += f"- {_note_ref(target, 'figures/index', 'the figures')} ({len(ids)})\n"
        front += f"- {_note_ref(target, 'customs/index', 'the customs')} ({len(named)})\n"
        front += f"- {_note_ref(target, 'lines/index', 'the founding lines')} ({len(members)})\n"
        index_path.write_text(front + "\n")

    return len(ids), len(named), len(members)


def _render_remembered_into(
    conn, run_id: int, out: Path, target: RenderTarget
) -> int:
    from .place_names import from_database
    places = from_database(conn, run_id)
    last_year = conn.execute('select last_year from run where id=%s', (run_id,)).fetchone()[0]
    out.mkdir(parents=True, exist_ok=True)
    settlements = conn.execute(
        "select id from settlement where run_id=%s order by id", (run_id,)
    ).fetchall()
    names = dict(conn.execute(
        "select settlement_id, text from flavor_text "
        "where run_id=%s and kind='settlement_name' and settlement_id is not null",
        (run_id,),
    ).fetchall())
    myths: dict[int, list[tuple[str, dict]]] = {}
    for settlement_id, text, detail in conn.execute(
        "select settlement_id, text, detail from flavor_text "
        "where run_id=%s and kind='myth' order by settlement_id, "
        "(detail->>'event_year')::int, (detail->>'true_event_id')::bigint",
        (run_id,),
    ):
        myths.setdefault(settlement_id, []).append((text, detail))

    for (settlement_id,) in settlements:
        name = places.name(settlement_id, last_year)
        lines = _frontmatter(target, "remembered-history") + [
            f"# Remembered history - {name}",
            "",
            "This is not the canonical chronicle. It records how this settlement "
            "remembers selected events.",
            "",
            "Canonical record: "
            + _remembered_ref(target, f"settlement-{settlement_id}", name),
        ]
        for text, detail in myths.get(settlement_id, []):
            year = detail.get("event_year")
            tier = detail.get("tier", "remembered")
            event_id = detail.get("true_event_id")
            lines.extend([
                "", f"## Year {year} - {tier}", "", places.text(text, year if type(year) is int else last_year), "",
                "True event: "
                + _remembered_ref(
                    target,
                    f"settlement-{settlement_id}#Year {year}",
                    f"event {event_id}",
                ),
            ])
        (out / f"settlement-{settlement_id}.md").write_text(
            "\n".join(lines) + "\n"
        )
    return len(settlements)


def _run_provenance(conn, run_id: int) -> dict:
    with conn.cursor() as cur:
        cur.execute(
            "select label, seed, trait_fingerprint, config from run where id = %s",
            (run_id,),
        )
        row = cur.fetchone()
    if row is None:
        raise ValueError(f"no run {run_id}")
    label, seed, trait_fingerprint, config = row
    canonical_config = json.dumps(
        config, sort_keys=True, separators=(",", ":"), default=str
    ).encode()
    return {
        "id": run_id,
        "label": label,
        "seed": seed,
        "trait_fingerprint": trait_fingerprint,
        "config_sha256": hashlib.sha256(canonical_config).hexdigest(),
    }


def _identity(metadata: os.stat_result) -> tuple[int, int]:
    return metadata.st_dev, metadata.st_ino


def _descriptor_path(descriptor: int, fallback: Path) -> Path:
    try:
        if sys.platform == "linux":
            path = os.readlink(f"/proc/self/fd/{descriptor}")
        else:
            raw = fcntl.fcntl(descriptor, _F_GETPATH, b"\0" * 1024)
            path = os.fsdecode(raw.split(b"\0", 1)[0])
    except (OSError, ValueError):
        return fallback
    return Path(path) if path else fallback


def _open_directory_path(path: Path, *, purpose: str) -> int:
    try:
        if sys.platform == "linux":
            if ".." in path.parts:
                raise ValueError(f"{purpose} contains traversal: {path}")
            absolute = Path(os.path.abspath(path))
            descriptor = os.open(absolute.anchor, _DIRECTORY_FLAGS)
            try:
                display = Path(absolute.anchor)
                for component in absolute.parts[1:]:
                    display /= component
                    child = _open_directory_at(descriptor, component, display=display)
                    os.close(descriptor)
                    descriptor = child
                return descriptor
            except BaseException:
                os.close(descriptor)
                raise
        return os.open(path, _DIRECTORY_FLAGS)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ValueError(f"{purpose} contains a symlink: {path}") from None
        if exc.errno == errno.ENOTDIR:
            raise ValueError(f"{purpose} contains a non-directory: {path}") from None
        raise


def _open_directory_at(parent_fd: int, name: str, *, display: Path) -> int:
    try:
        child_fd = os.open(name, _DIRECTORY_FLAGS, dir_fd=parent_fd)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ValueError(f"render target contains a symlink: {display}") from None
        if exc.errno == errno.ENOTDIR:
            try:
                metadata = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
            except OSError:
                metadata = None
            if metadata is not None and stat.S_ISLNK(metadata.st_mode):
                raise ValueError(f"render target contains a symlink: {display}") from None
            raise ValueError(f"render target contains a non-directory: {display}") from None
        raise
    try:
        named = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        opened = os.fstat(child_fd)
        if not stat.S_ISDIR(named.st_mode) or _identity(named) != _identity(opened):
            raise ValueError(f"render target changed while opening: {display}")
    except BaseException:
        os.close(child_fd)
        raise
    return child_fd


@dataclass
class _PinnedTarget:
    root: Path
    anchor_path: Path
    anchor_identity: tuple[int, int]
    parent_fd: int
    root_name: str
    chain: list[tuple[int, str, int, tuple[int, int], Path]]
    fds: list[int]

    def revalidate(self) -> None:
        reopened = _open_directory_path(
            self.anchor_path, purpose="render target anchor"
        )
        try:
            if _identity(os.fstat(reopened)) != self.anchor_identity:
                raise ValueError(f"render target changed during publishing: {self.root}")
        finally:
            os.close(reopened)
        for parent_fd, name, child_fd, expected, display in self.chain:
            try:
                named = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
            except OSError:
                raise ValueError(
                    f"render target changed during publishing: {self.root}"
                ) from None
            if (
                not stat.S_ISDIR(named.st_mode)
                or _identity(named) != expected
                or _identity(os.fstat(child_fd)) != expected
            ):
                raise ValueError(
                    f"render target changed during publishing: {self.root}"
                )

    def close(self) -> None:
        for descriptor in reversed(self.fds):
            os.close(descriptor)


def _pin_target(target: RenderTarget) -> _PinnedTarget:
    root = Path(os.path.abspath(target.root))
    if ".." in target.root.parts:
        raise ValueError(f"render target contains traversal: {target.root}")
    if target.anchor is None:
        anchor = Path(root.anchor)
    else:
        if ".." in target.anchor.parts:
            raise ValueError(f"render target anchor contains traversal: {target.anchor}")
        anchor = Path(os.path.abspath(target.anchor))
    try:
        relative = root.relative_to(anchor)
    except ValueError:
        raise ValueError(f"render target escapes its anchor: {target.root}") from None
    if not relative.parts:
        raise ValueError(f"render target must name a directory below its anchor: {target.root}")
    for component in relative.parts:
        if component in ("", ".", "..") or "/" in component:
            raise ValueError(f"render target contains an unsafe component: {target.root}")

    anchor_fd = _open_directory_path(anchor, purpose="render target anchor")
    fds = [anchor_fd]
    chain: list[tuple[int, str, int, tuple[int, int], Path]] = []
    current_fd = anchor_fd
    current_display = anchor
    try:
        for component in relative.parts[:-1]:
            current_display /= component
            try:
                child_fd = _open_directory_at(
                    current_fd, component, display=current_display
                )
            except FileNotFoundError:
                try:
                    os.mkdir(component, mode=0o700, dir_fd=current_fd)
                except FileExistsError:
                    pass
                child_fd = _open_directory_at(
                    current_fd, component, display=current_display
                )
            expected = _identity(os.fstat(child_fd))
            chain.append(
                (current_fd, component, child_fd, expected, current_display)
            )
            fds.append(child_fd)
            current_fd = child_fd
        pinned = _PinnedTarget(
            root=target.root,
            anchor_path=anchor,
            anchor_identity=_identity(os.fstat(anchor_fd)),
            parent_fd=current_fd,
            root_name=relative.parts[-1],
            chain=chain,
            fds=fds,
        )
        pinned.revalidate()
        return pinned
    except BaseException:
        for descriptor in reversed(fds):
            os.close(descriptor)
        raise


def _entry_stat(parent_fd: int, name: str) -> os.stat_result | None:
    try:
        return os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    except FileNotFoundError:
        return None


def _entry_matches(parent_fd: int, name: str, opened_fd: int) -> bool:
    named = _entry_stat(parent_fd, name)
    return (
        named is not None
        and stat.S_ISDIR(named.st_mode)
        and _identity(named) == _identity(os.fstat(opened_fd))
    )


def _open_root(pinned: _PinnedTarget) -> int | None:
    metadata = _entry_stat(pinned.parent_fd, pinned.root_name)
    if metadata is None:
        return None
    if stat.S_ISLNK(metadata.st_mode):
        raise ValueError(f"render target is a symlink: {pinned.root}")
    if not stat.S_ISDIR(metadata.st_mode):
        raise ValueError(f"render target is not a directory: {pinned.root}")
    opened = _open_directory_at(
        pinned.parent_fd, pinned.root_name, display=pinned.root
    )
    if _identity(metadata) != _identity(os.fstat(opened)):
        os.close(opened)
        raise ValueError(f"render target changed while opening: {pinned.root}")
    return opened


def _fd_is_empty(directory_fd: int) -> bool:
    with os.scandir(directory_fd) as entries:
        return next(entries, None) is None


def _read_fd(descriptor: int) -> bytes:
    os.lseek(descriptor, 0, os.SEEK_SET)
    chunks: list[bytes] = []
    while True:
        chunk = os.read(descriptor, 1024 * 1024)
        if not chunk:
            return b"".join(chunks)
        chunks.append(chunk)


def _write_new_file_at(directory_fd: int, name: str, content: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | _O_NOFOLLOW_ANY
    descriptor = os.open(name, flags, 0o600, dir_fd=directory_fd)
    try:
        remaining = memoryview(content)
        while remaining:
            written = os.write(descriptor, remaining)
            if written < 1:
                raise OSError(errno.EIO, "generated metadata write made no progress")
            remaining = remaining[written:]
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _remove_tree_contents_fd(directory_fd: int) -> None:
    with os.scandir(directory_fd) as scanned:
        names = sorted(entry.name for entry in scanned)
    for name in names:
        metadata = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
        if stat.S_ISDIR(metadata.st_mode):
            child_fd = _open_directory_at(directory_fd, name, display=Path(name))
            try:
                _remove_tree_contents_fd(child_fd)
            finally:
                os.close(child_fd)
            os.rmdir(name, dir_fd=directory_fd)
        else:
            os.unlink(name, dir_fd=directory_fd)


def _remove_pinned_stage(
    stage_parent_fd: int, stage_name: str, stage_fd: int, stage: Path
) -> None:
    if not _entry_matches(stage_parent_fd, stage_name, stage_fd):
        recovery = _descriptor_path(stage_fd, stage)
        raise ValueError(
            "render staging cleanup refused an identity change; "
            f"recovery is at {recovery}"
        )
    _remove_tree_contents_fd(stage_fd)
    os.rmdir(stage_name, dir_fd=stage_parent_fd)


def _open_regular_at(directory_fd: int, name: str, *, root: Path) -> int:
    try:
        descriptor = os.open(name, _READ_FLAGS, dir_fd=directory_fd)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ValueError(
                f"render target has a symlinked generated file: {root}"
            ) from None
        raise
    try:
        named = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(named.st_mode) or _identity(named) != _identity(opened):
            raise ValueError(f"render target changed while reading: {root}")
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def _file_hashes_fd(root_fd: int, root: Path) -> dict[str, str]:
    files: dict[str, str] = {}

    def walk(directory_fd: int, prefix: tuple[str, ...] = ()) -> None:
        try:
            with os.scandir(directory_fd) as scanned:
                names = sorted(entry.name for entry in scanned)
        except OSError:
            raise ValueError(f"generated output is unreadable: {root}") from None
        for name in names:
            if not prefix and name == _PREVIOUS:
                continue
            relative_parts = (*prefix, name)
            try:
                metadata = os.stat(
                    name, dir_fd=directory_fd, follow_symlinks=False
                )
            except OSError:
                raise ValueError(f"generated output is unreadable: {root}") from None
            if stat.S_ISLNK(metadata.st_mode):
                raise ValueError(f"generated output contains a symlink: {root}")
            if stat.S_ISDIR(metadata.st_mode):
                child_fd = _open_directory_at(
                    directory_fd, name, display=root / "/".join(relative_parts)
                )
                try:
                    walk(child_fd, relative_parts)
                finally:
                    os.close(child_fd)
            elif stat.S_ISREG(metadata.st_mode):
                relative = "/".join(relative_parts)
                if relative == _MANIFEST:
                    continue
                descriptor = _open_regular_at(directory_fd, name, root=root)
                try:
                    files[relative] = hashlib.sha256(_read_fd(descriptor)).hexdigest()
                finally:
                    os.close(descriptor)
            else:
                raise ValueError(f"generated output has an unsupported entry: {root}")

    walk(root_fd)
    return files


def _read_json_at(root_fd: int, name: str, root: Path) -> dict:
    descriptor = _open_regular_at(root_fd, name, root=root)
    try:
        value = json.loads(_read_fd(descriptor))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError(f"render target has an unreadable generator manifest: {root}") from None
    finally:
        os.close(descriptor)
    if not isinstance(value, dict):
        raise ValueError(f"render target has an unreadable generator manifest: {root}")
    return value


def _previous_state(root_fd: int, root: Path) -> str | None:
    metadata = _entry_stat(root_fd, _PREVIOUS)
    if metadata is None:
        return None
    if not stat.S_ISDIR(metadata.st_mode):
        raise ValueError(f"render prior is not a real directory: {root / _PREVIOUS}")
    previous_fd = _open_directory_at(root_fd, _PREVIOUS, display=root / _PREVIOUS)
    try:
        if _entry_stat(previous_fd, _PREVIOUS) is not None:
            raise ValueError(
                f"render prior contains an unbounded nested prior: {root / _PREVIOUS}"
            )
    finally:
        os.close(previous_fd)
    return _PREVIOUS


def _verify_existing_fd(
    root_fd: int,
    target: RenderTarget,
    root: Path,
    *,
    allow_missing_previous: bool = False,
) -> None:
    try:
        marker = _read_json_at(root_fd, _GENERATOR_MARKER, root)
        payload = _read_json_at(root_fd, _MANIFEST, root)
    except FileNotFoundError:
        raise ValueError(
            f"render target is non-empty without a mores generator marker: {root}"
        ) from None
    expected_identity = {
        "generator": "mores",
        "run_id": target.run_id,
        "world": target.world_slug,
    }
    if marker != expected_identity:
        raise ValueError(f"render target belongs to a different generator or run: {root}")
    if (
        payload.get("generator") != "mores"
        or (payload.get("run") or {}).get("id") != target.run_id
        or payload.get("world") != target.world_slug
    ):
        raise ValueError(f"render manifest belongs to a different generator or run: {root}")
    previous = _previous_state(root_fd, root)
    declared_previous = payload.get("previous")
    previous_matches = declared_previous == previous or (
        allow_missing_previous
        and declared_previous == _PREVIOUS
        and previous is None
    )
    if not previous_matches or payload.get("index_exclude") != _INDEX_EXCLUDE:
        raise ValueError(f"render target has invalid recovery metadata: {root}")
    expected_files = payload.get("files")
    if not isinstance(expected_files, dict) or expected_files != _file_hashes_fd(root_fd, root):
        raise ValueError(
            f"generated output drift detected in {root}; move authored lore into canon"
        )


def _verify_existing(root: Path, target: RenderTarget) -> None:
    descriptor = _open_directory_path(Path(root), purpose="render target")
    try:
        _verify_existing_fd(
            descriptor,
            target,
            Path(root),
            allow_missing_previous=True,
        )
    finally:
        os.close(descriptor)


def _renameatx(
    source_fd: int,
    source_name: str,
    destination_fd: int,
    destination_name: str,
    flags: int,
) -> None:
    for name in (source_name, destination_name):
        if name in ("", ".", "..") or "/" in name or "\0" in name:
            raise ValueError("atomic publication requires a single child component")
    if flags not in (_RENAME_SWAP | _RENAME_NOFOLLOW_ANY,
                      _RENAME_EXCL | _RENAME_NOFOLLOW_ANY):
        raise ValueError("unsupported atomic publication flags")
    if sys.platform not in {"darwin", "linux"}:
        raise OSError(
            errno.ENOTSUP,
            "atomic directory publication is unavailable on this platform",
        )
    libc = ctypes.CDLL(None, use_errno=True)
    try:
        rename = libc.renameatx_np if sys.platform == "darwin" else libc.renameat2
    except AttributeError:
        raise OSError(
            errno.ENOTSUP,
            "atomic directory publication is unavailable in this system library",
        ) from None
    if sys.platform == "linux":
        # renameat2 operates on the final entries themselves. Single component
        # names cannot traverse an ancestor; the publisher checks pinned inode
        # identities after the operation and rolls back concurrent substitutions.
        for descriptor, name in ((source_fd, source_name),
                                 (destination_fd, destination_name)):
            entry = _entry_stat(descriptor, name)
            if entry is not None and stat.S_ISLNK(entry.st_mode):
                raise OSError(errno.ELOOP, "atomic publication refuses symlink entries")
        flags = 2 if flags & _RENAME_SWAP else 1  # EXCHANGE / NOREPLACE
    rename.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    rename.restype = ctypes.c_int
    ctypes.set_errno(0)
    result = rename(
        source_fd,
        os.fsencode(source_name),
        destination_fd,
        os.fsencode(destination_name),
        flags,
    )
    if result != 0:
        error = ctypes.get_errno() or errno.EIO
        raise OSError(
            error,
            f"atomic directory publication failed: {os.strerror(error)}",
        )


def _atomic_exchange(left: Path, right: Path) -> None:
    """atomically exchange two real directories through pinned parent fds."""
    left_parent = _open_directory_path(left.parent, purpose="exchange parent")
    right_parent = _open_directory_path(right.parent, purpose="exchange parent")
    left_fd = right_fd = None
    try:
        left_fd = _open_directory_at(left_parent, left.name, display=left)
        right_fd = _open_directory_at(right_parent, right.name, display=right)
        _renameatx(
            left_parent,
            left.name,
            right_parent,
            right.name,
            _RENAME_SWAP | _RENAME_NOFOLLOW_ANY,
        )
        if not _entry_matches(left_parent, left.name, right_fd) or not _entry_matches(
            right_parent, right.name, left_fd
        ):
            raise ValueError("atomic directory exchange ended in an uncertain state")
    finally:
        if right_fd is not None:
            os.close(right_fd)
        if left_fd is not None:
            os.close(left_fd)
        os.close(right_parent)
        os.close(left_parent)


def _stage_prefix(root: Path, parent_fd: int) -> str:
    parent = os.fstat(parent_fd)
    identity = hashlib.sha256(
        f"{parent.st_dev}:{parent.st_ino}:{root.name.casefold()}".encode()
    ).hexdigest()[:24]
    return f".mores-recovery-{identity}-"


def _stage_parent() -> Path:
    return Path(os.path.realpath(tempfile.gettempdir()))


def _recovery_residue(root: Path, parent_fd: int | None = None) -> list[Path]:
    opened_parent = None
    if parent_fd is None:
        try:
            opened_parent = _open_directory_path(
                root.parent, purpose="render recovery parent"
            )
        except (OSError, ValueError):
            return []
        parent_fd = opened_parent
    try:
        display_parent = _descriptor_path(parent_fd, root.parent)
        prefix = _stage_prefix(root, parent_fd)
        with os.scandir(parent_fd) as entries:
            names = sorted(entry.name for entry in entries)
        found = [
            display_parent / name
            for name in names
            if name.startswith(prefix)
            or name.startswith(f".{root.name}.staging-")
            or name.startswith(f".{root.name}.previous-")
        ]
        return sorted(found, key=lambda path: str(path))
    finally:
        if opened_parent is not None:
            os.close(opened_parent)


def _after_atomic_exchange() -> None:
    """test hook for the signal window immediately after a returned swap."""


def _after_first_publish_rename() -> None:
    """test hook for an ancestor change after a first publish rename."""


def _after_displaced_verification() -> None:
    """test hook for a late flush through an fd opened before rerender."""


def _before_publish_rename() -> None:
    """test hook for an ancestor substitution after descriptor pinning."""


def _reverse_mismatched_swap(
    pinned: _PinnedTarget,
    stage_parent_fd: int,
    stage_name: str,
    new_fd: int,
) -> bool:
    """put a proven-new root back in staging after a final-name substitution."""
    if not _entry_matches(pinned.parent_fd, pinned.root_name, new_fd):
        return False
    try:
        _renameatx(
            pinned.parent_fd,
            pinned.root_name,
            stage_parent_fd,
            stage_name,
            _RENAME_SWAP | _RENAME_NOFOLLOW_ANY,
        )
    except BaseException:
        return _entry_matches(stage_parent_fd, stage_name, new_fd)
    return _entry_matches(stage_parent_fd, stage_name, new_fd)


def _reverse_mismatched_previous_move(
    pinned: _PinnedTarget,
    stage_parent_fd: int,
    stage_name: str,
    new_fd: int,
) -> bool:
    """remove an impostor prior, then put the proven-new tree back in staging."""
    if _entry_stat(stage_parent_fd, stage_name) is None:
        if _entry_stat(new_fd, _PREVIOUS) is None:
            return False
        try:
            _renameatx(
                new_fd,
                _PREVIOUS,
                stage_parent_fd,
                stage_name,
                _RENAME_EXCL | _RENAME_NOFOLLOW_ANY,
            )
        except BaseException:
            return False
    return _reverse_mismatched_swap(
        pinned, stage_parent_fd, stage_name, new_fd
    )


def _rollback_exchange(
    pinned: _PinnedTarget,
    old_fd: int,
    stage_parent_fd: int,
    stage_name: str,
    new_fd: int,
    *,
    embedded: bool,
) -> bool:
    try:
        if embedded:
            _renameatx(
                new_fd,
                _PREVIOUS,
                stage_parent_fd,
                stage_name,
                _RENAME_EXCL | _RENAME_NOFOLLOW_ANY,
            )
        if not _entry_matches(stage_parent_fd, stage_name, old_fd):
            return False
        _renameatx(
            pinned.parent_fd,
            pinned.root_name,
            stage_parent_fd,
            stage_name,
            _RENAME_SWAP | _RENAME_NOFOLLOW_ANY,
        )
    except BaseException:
        return False
    return _entry_matches(
        pinned.parent_fd, pinned.root_name, old_fd
    ) and _entry_matches(stage_parent_fd, stage_name, new_fd)


def _publish_render(conn, target: RenderTarget, writer) -> None:
    root = target.root
    pinned = _pin_target(target)
    old_fd: int | None = None
    stage_fd: int | None = None
    temporary_parent_fd: int | None = None
    stage_parent_fd: int | None = None
    stage: Path | None = None
    cleanup_stage = False
    try:
        residue = _recovery_residue(root, pinned.parent_fd)
        if residue:
            paths = ", ".join(str(path) for path in residue)
            raise ValueError(
                f"render recovery residue must be resolved before publishing: {paths}"
            )

        old_fd = _open_root(pinned)
        mode = "missing"
        if old_fd is not None:
            previous = _entry_stat(old_fd, _PREVIOUS)
            if previous is not None:
                raise ValueError(
                    "render prior must be resolved before publishing: "
                    f"{root / _PREVIOUS}"
                )
            if _fd_is_empty(old_fd):
                mode = "empty"
            else:
                _verify_existing_fd(
                    old_fd, target, root, allow_missing_previous=True
                )
                mode = "replacing"

        stage_parent_path = _stage_parent()
        temporary_parent_fd = _open_directory_path(
            stage_parent_path, purpose="render staging parent"
        )
        if (sys.platform == "linux" and
                os.fstat(temporary_parent_fd).st_dev != os.fstat(pinned.parent_fd).st_dev):
            os.close(temporary_parent_fd)
            temporary_parent_fd = os.dup(pinned.parent_fd)
            # A container's /tmp often has a different mount from its output.
            # Stage through the pinned descriptor, so an ancestor rename cannot
            # redirect the writer and the final exchange stays on one filesystem.
            stage_parent_path = Path(f"/proc/self/fd/{temporary_parent_fd}")
        stage_parent_fd = temporary_parent_fd
        stage = Path(
            tempfile.mkdtemp(prefix=_UNPUBLISHED_PREFIX, dir=stage_parent_path)
        )
        cleanup_stage = True
        stage_fd = _open_directory_at(
            stage_parent_fd, stage.name, display=stage
        )
        if os.fstat(stage_fd).st_dev != os.fstat(pinned.parent_fd).st_dev:
            raise OSError(
                errno.EXDEV,
                "render staging and destination must share a filesystem",
            )

        writer(stage)
        if not _entry_matches(stage_parent_fd, stage.name, stage_fd):
            raise ValueError(f"render staging directory changed: {stage}")
        marker = {
            "generator": "mores",
            "run_id": target.run_id,
            "world": target.world_slug,
        }
        _write_new_file_at(
            stage_fd,
            _GENERATOR_MARKER,
            (
                json.dumps(marker, sort_keys=True, separators=(",", ":")) + "\n"
            ).encode(),
        )
        manifest = RenderManifest(
            run_id=target.run_id,
            world_slug=target.world_slug,
            files=_file_hashes_fd(stage_fd, stage),
            previous=_PREVIOUS if mode == "replacing" else None,
        )
        payload = {
            "generator": "mores",
            "run": _run_provenance(conn, manifest.run_id),
            "world": manifest.world_slug,
            "rendered_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "previous": manifest.previous,
            "index_exclude": _INDEX_EXCLUDE,
            "files": manifest.files,
        }
        _write_new_file_at(
            stage_fd,
            _MANIFEST,
            (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode(),
        )
        if not _entry_matches(stage_parent_fd, stage.name, stage_fd):
            raise ValueError(f"render staging directory changed: {stage}")
        _verify_existing_fd(
            stage_fd,
            target,
            stage,
            allow_missing_previous=mode == "replacing",
        )

        token = stage.name.removeprefix(_UNPUBLISHED_PREFIX)
        durable_name = f"{_stage_prefix(root, pinned.parent_fd)}{token}"
        cleanup_stage = False
        try:
            _renameatx(
                temporary_parent_fd,
                stage.name,
                pinned.parent_fd,
                durable_name,
                _RENAME_EXCL | _RENAME_NOFOLLOW_ANY,
            )
        except OSError:
            if _entry_matches(temporary_parent_fd, stage.name, stage_fd):
                cleanup_stage = True
            raise
        if not _entry_matches(pinned.parent_fd, durable_name, stage_fd):
            recovery = _descriptor_path(stage_fd, stage)
            raise ValueError(
                "render staging promotion ended in an uncertain state; "
                f"generated output is recoverable at {recovery}"
            )
        stage_parent_fd = pinned.parent_fd
        stage = _descriptor_path(pinned.parent_fd, root.parent) / durable_name
        cleanup_stage = True

        _before_publish_rename()
        pinned.revalidate()
        if not _entry_matches(stage_parent_fd, stage.name, stage_fd):
            raise ValueError(f"render staging directory changed: {stage}")

        if mode == "missing":
            if _entry_stat(pinned.parent_fd, pinned.root_name) is not None:
                raise ValueError(f"render target changed during staging: {root}")
            cleanup_stage = False
            try:
                _renameatx(
                    stage_parent_fd,
                    stage.name,
                    pinned.parent_fd,
                    pinned.root_name,
                    _RENAME_EXCL | _RENAME_NOFOLLOW_ANY,
                )
            except OSError:
                if _entry_matches(stage_parent_fd, stage.name, stage_fd):
                    cleanup_stage = True
                raise
            _after_first_publish_rename()
            if not _entry_matches(pinned.parent_fd, pinned.root_name, stage_fd):
                recovery = _descriptor_path(stage_fd, root)
                raise ValueError(
                    "render publication ended in an uncertain state; "
                    f"generated output is recoverable at {recovery}"
                )
            try:
                pinned.revalidate()
            except BaseException as change:
                try:
                    _renameatx(
                        pinned.parent_fd,
                        pinned.root_name,
                        stage_parent_fd,
                        stage.name,
                        _RENAME_EXCL | _RENAME_NOFOLLOW_ANY,
                    )
                except BaseException as rollback_error:
                    if _entry_matches(stage_parent_fd, stage.name, stage_fd):
                        recovery = _descriptor_path(stage_fd, stage)
                        raise ValueError(
                            f"{change}; rolled-back output was preserved at {recovery}"
                        ) from change
                    raise ValueError(
                        f"render target changed; published tree remains recoverable at {root}"
                    ) from rollback_error
                if _entry_matches(stage_parent_fd, stage.name, stage_fd):
                    recovery = _descriptor_path(stage_fd, stage)
                    raise ValueError(
                        f"{change}; rolled-back output was preserved at {recovery}"
                    ) from change
                raise ValueError(
                    f"{change}; uncertain published tree remains at {root}"
                ) from change
            _verify_existing_fd(stage_fd, target, root)
            return

        if old_fd is None or not _entry_matches(
            pinned.parent_fd, pinned.root_name, old_fd
        ):
            raise ValueError(f"render target changed during staging: {root}")
        if mode == "empty" and not _fd_is_empty(old_fd):
            raise ValueError(f"render target changed during staging: {root}")
        if mode == "replacing":
            _verify_existing_fd(
                old_fd, target, root, allow_missing_previous=True
            )

        cleanup_stage = False
        try:
            _renameatx(
                pinned.parent_fd,
                pinned.root_name,
                stage_parent_fd,
                stage.name,
                _RENAME_SWAP | _RENAME_NOFOLLOW_ANY,
            )
        except OSError:
            if _entry_matches(
                pinned.parent_fd, pinned.root_name, old_fd
            ) and _entry_matches(stage_parent_fd, stage.name, stage_fd):
                cleanup_stage = True
            raise
        _after_atomic_exchange()
        if not _entry_matches(
            pinned.parent_fd, pinned.root_name, stage_fd
        ) or not _entry_matches(stage_parent_fd, stage.name, old_fd):
            rolled_back = _reverse_mismatched_swap(
                pinned, stage_parent_fd, stage.name, stage_fd
            )
            new_location = _descriptor_path(stage_fd, stage if rolled_back else root)
            prior_location = _descriptor_path(old_fd, root)
            raise ValueError(
                "render target changed during atomic publication; "
                f"new output is recoverable at {new_location}; "
                f"prior output is recoverable at {prior_location}"
            )

        if mode == "empty":
            try:
                pinned.revalidate()
            except BaseException as change:
                rolled_back = _rollback_exchange(
                    pinned,
                    old_fd,
                    stage_parent_fd,
                    stage.name,
                    stage_fd,
                    embedded=False,
                )
                if rolled_back:
                    raise ValueError(
                        f"{change}; rolled-back output was preserved at {stage}"
                    ) from change
                raise ValueError(
                    f"{change}; uncertain render state includes {stage}"
                ) from change
            os.rmdir(stage.name, dir_fd=stage_parent_fd)
            _verify_existing_fd(stage_fd, target, root)
            return

        try:
            _verify_existing_fd(
                old_fd, target, stage, allow_missing_previous=True
            )
        except BaseException as drift:
            if _rollback_exchange(
                pinned,
                old_fd,
                stage_parent_fd,
                stage.name,
                stage_fd,
                embedded=False,
            ):
                raise ValueError(
                    f"{drift}; rolled-back output was preserved at {stage}"
                ) from drift
            raise ValueError(
                f"{drift}; atomic rollback failed, so the prior tree "
                f"was preserved at {stage}"
            ) from drift

        _after_displaced_verification()
        try:
            pinned.revalidate()
        except BaseException as change:
            rolled_back = _rollback_exchange(
                pinned,
                old_fd,
                stage_parent_fd,
                stage.name,
                stage_fd,
                embedded=False,
            )
            if rolled_back:
                raise ValueError(
                    f"{change}; rolled-back output was preserved at {stage}"
                ) from change
            raise ValueError(
                f"{change}; uncertain render state includes {stage}"
            ) from change

        try:
            _renameatx(
                stage_parent_fd,
                stage.name,
                stage_fd,
                _PREVIOUS,
                _RENAME_EXCL | _RENAME_NOFOLLOW_ANY,
            )
        except OSError as move_error:
            embedded = _entry_matches(stage_fd, _PREVIOUS, old_fd)
            rolled_back = _rollback_exchange(
                pinned,
                old_fd,
                stage_parent_fd,
                stage.name,
                stage_fd,
                embedded=embedded,
            )
            if rolled_back:
                raise ValueError(
                    f"{move_error}; rolled-back output was preserved at {stage}"
                ) from move_error
            raise ValueError(
                f"{move_error}; uncertain render state includes {stage}"
            ) from move_error

        if not _entry_matches(stage_fd, _PREVIOUS, old_fd):
            rolled_back = _reverse_mismatched_previous_move(
                pinned, stage_parent_fd, stage.name, stage_fd
            )
            new_location = _descriptor_path(stage_fd, stage if rolled_back else root)
            prior_location = _descriptor_path(old_fd, stage)
            raise ValueError(
                "render prior changed during atomic publication; "
                f"new output is recoverable at {new_location}; "
                f"prior output is recoverable at {prior_location}"
            )
        try:
            pinned.revalidate()
            if not _entry_matches(pinned.parent_fd, pinned.root_name, stage_fd):
                raise ValueError(f"render target changed during publishing: {root}")
            _verify_existing_fd(stage_fd, target, root)
        except BaseException as final_error:
            rolled_back = _rollback_exchange(
                pinned,
                old_fd,
                stage_parent_fd,
                stage.name,
                stage_fd,
                embedded=True,
            )
            if rolled_back:
                raise ValueError(
                    f"{final_error}; rolled-back output was preserved at {stage}"
                ) from final_error
            raise ValueError(
                f"{final_error}; uncertain render state includes {stage}"
            ) from final_error
    finally:
        try:
            if (
                cleanup_stage
                and stage is not None
                and stage_fd is not None
                and stage_parent_fd is not None
            ):
                _remove_pinned_stage(
                    stage_parent_fd, stage.name, stage_fd, stage
                )
        finally:
            if stage_fd is not None:
                os.close(stage_fd)
            if old_fd is not None:
                os.close(old_fd)
            if temporary_parent_fd is not None:
                os.close(temporary_parent_fd)
            pinned.close()


def _render_documentary_into(conn, run_id: int, out_path: Path) -> int:
    """write documentary-<from>-<to>.md per cached script window into staging.

    a reading surface over `flavor_text` kind `documentary_section` — no model
    involved; the sections were generated by `mores flavor documentary`.
    returns the number of documentary files written.
    """
    rows = conn.execute(
        "select subject, text, detail from flavor_text "
        "where run_id=%s and kind='documentary_section'", (run_id,),
    ).fetchall()
    if not rows:
        return 0

    windows: dict[tuple, list[tuple[int, dict, str]]] = {}
    for _subject, text, detail in rows:
        detail = detail or {}
        key = (detail.get("settlement"), detail.get("from_year", 0),
               detail.get("to_year", 0), detail.get("event_id"))
        windows.setdefault(key, []).append((detail.get("index", 0), detail, text))

    written = 0
    for (settlement, from_year, to_year, event_id), sections in sorted(
        windows.items(),
        key=lambda item: (item[0][0] is not None, item[0][3] is not None,
                          item[0][1:3]),
    ):
        sections.sort(key=lambda item: item[0])
        if event_id is not None:
            hero = sections[0][1].get("settlement_name") or f"settlement {settlement}"
            tier = sections[0][1].get("tier", "remembered")
            lines = [f"# how {hero} remembers year {from_year} "
                     f"({tier} memory)", ""]
        elif settlement is not None:
            hero = sections[0][1].get("settlement_name") or f"settlement {settlement}"
            lines = [f"# {hero} — a story, years {from_year}–{to_year}", ""]
        else:
            lines = [f"# documentary — years {from_year}–{to_year}", ""]
        for _index, detail, text in sections:
            title = detail.get("title") or (
                f"years {detail.get('span_from', '?')}–{detail.get('span_to', '?')}"
            )
            lines.append(
                f"## {title} ({detail.get('span_from', from_year)}–"
                f"{detail.get('span_to', to_year)})"
            )
            if detail.get("source") == "template":
                lines.append("")
                lines.append("*(assembled from the chronicle verbatim — the "
                             "model's synthesis was rejected)*")
            lines.append("")
            lines.append(text)
            lines.append("")
        if event_id is not None:
            stem = f"documentary-m{settlement}-e{event_id}"
        elif settlement is not None:
            stem = f"documentary-s{settlement}-{from_year}-{to_year}"
        else:
            stem = f"documentary-{from_year}-{to_year}"
        path = out_path / f"{stem}.md"
        path.write_text("\n".join(lines).rstrip() + "\n")
        written += 1
    return written


def _render_bundle(conn, target: RenderTarget, *, remembered: bool) -> tuple[int, int]:
    from .continuation import prepare_reads
    prepare_reads(conn, target.run_id)
    counts = [0, 0]

    def write(stage: Path) -> None:
        counts[0] = _render_settlements_into(conn, target.run_id, stage, target)
        _render_wiki_into(conn, target.run_id, stage, target)
        from . import languages
        language_data = languages.read(conn, target.run_id)
        from .place_names import from_database
        places = from_database(conn, target.run_id)
        last_year = conn.execute('select last_year from run where id=%s', (target.run_id,)).fetchone()[0]
        language_page = languages.markdown(language_data, lambda sid: _note_ref(target, f"settlement-{sid}", places.name(sid, last_year)))
        (stage / "languages.md").write_text("\n".join(_frontmatter(target, "language-families")) + "\n" + places.text(language_page, last_year))
        with (stage / "index.md").open("a") as index:
            index.write("\n" + _note_ref(target, "languages", "Language families") + "\n")
        from .imagery import verify_asset
        import shutil
        image_rows = conn.execute("select detail from flavor_text where run_id=%s and kind='image' and subject like 'culture-image:%%' order by subject", (target.run_id,)).fetchall()
        if image_rows:
            gallery = _frontmatter(target, "culture-images") + ["# Culture illustrations", "", "Artistic interpretations of the recorded material profiles. These pictures add no canonical events or customs.", ""]
            culture_names = dict(conn.execute("select subject,text from flavor_text where run_id=%s and kind='line_name'", (target.run_id,)).fetchall())
            image_labels = {'dress': 'Clothing', 'mark': 'Woven banner', 'dwelling': 'Dwelling'}
            image_rows.sort(key=lambda row: (int(row[0]['line']), list(image_labels).index(row[0]['kind'])))
            last_line = None
            (stage / "assets").mkdir(exist_ok=True)
            for (detail,) in image_rows:
                source = verify_asset(detail)
                name = f"line-{int(detail['line'])}-{detail['kind']}-{detail['sha256'][:12]}.png"
                if detail['kind'] not in {'dress', 'mark', 'dwelling'}:
                    raise ValueError("unknown culture image kind")
                shutil.copyfile(source, stage / "assets" / name)
                embed = "!" + _note_ref(target, f"assets/{name}", f"{detail['kind']} illustration")
                if detail['line'] != last_line:
                    culture_name = culture_names.get(f"line:{detail['line']}", f"Founding line {detail['line']}")
                    gallery += ["## " + _note_ref(target, f"lines/line-{int(detail['line'])}", culture_name), ""]
                    last_line = detail['line']
                year = detail.get('portrait_year')
                caption = image_labels[detail['kind']] + (f" — year {year}" if type(year) is int else "")
                gallery += [f"### {caption}", "", embed, ""]
                line_page = stage / "lines" / f"line-{int(detail['line'])}.md"
                if line_page.exists():
                    with line_page.open("a") as page: page.write("\n" + caption + " (artistic interpretation)\n\n" + embed + "\n")
            (stage / "culture-images.md").write_text("\n".join(gallery) + "\n")
            with (stage / "index.md").open("a") as index:
                index.write("\n" + _note_ref(target, "culture-images", "Culture illustrations") + "\n")
        _render_documentary_into(conn, target.run_id, stage)
        if remembered:
            counts[1] = _render_remembered_into(
                conn, target.run_id, stage / "remembered", target
            )

    _publish_render(conn, target, write)
    return counts[0], counts[1]


def _as_target(run_id: int, target: RenderTarget | str | Path) -> RenderTarget:
    if isinstance(target, RenderTarget):
        if target.run_id != run_id:
            raise ValueError(
                f"render target is for run {target.run_id}, not requested run {run_id}"
            )
        return target
    return RenderTarget(root=Path(target), run_id=run_id)


def render_world(
    conn,
    run_id: int,
    target: RenderTarget | str | Path,
    *,
    remembered: bool = False,
) -> tuple[int, int]:
    """atomically publish the complete requested scratch reading surface."""
    return _render_bundle(conn, _as_target(run_id, target), remembered=remembered)


def render_settlements(
    conn, run_id: int, target: RenderTarget | str | Path
) -> int:
    """atomically write canonical settlement notes and their manifest."""
    render_target = _as_target(run_id, target)
    count = [0]

    def write(stage: Path) -> None:
        count[0] = _render_settlements_into(conn, run_id, stage, render_target)

    _publish_render(conn, render_target, write)
    return count[0]


def render_remembered(
    conn, run_id: int, target: RenderTarget | str | Path
) -> int:
    """atomically write generator-owned remembered histories and their manifest."""
    render_target = _as_target(run_id, target)
    count = [0]

    def write(stage: Path) -> None:
        count[0] = _render_remembered_into(conn, run_id, stage, render_target)

    _publish_render(conn, render_target, write)
    return count[0]
