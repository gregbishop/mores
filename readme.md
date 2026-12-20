# mores

a cultural evolution simulator. agents live in settlements on a 2d map, copy
each other's customs, have children, found colonies, trade, and conquer each
other. run it for a few thousand years and watch cultures form, diverge,
spread and collide.

local-first. no cloud, no game engine, no build step.

[Trying to get home](docs/runbooks/homecoming-goals.md) adds persistent household
intentions, actual choices and source-linked outcomes. It includes an editable
study and the local Workshop workflow.

Personal information: [knowledge, secrets and rumors](docs/runbooks/personal-knowledge.md)
explains the new settings, private witnesses, mistaken reports and their decision effects.

## running it

Requires Python 3.12 or newer and `uv`. Node.js runs the browser helper tests;
PostgreSQL is optional for saved history. Run commands from the repository root.
The simulation and viewer start without a database or model weights.

WorldEngine generation additionally needs Docker. Film rendering is an optional,
experimental pipeline with separate local tools and model files; the native MLX
integration requires Apple silicon and macOS. Atomic publication of generated
Markdown directories supports macOS and Linux. See the
[film runbook](docs/runbooks/scene-pipeline.md) for the retained tools.

```sh
uv sync --locked
uv run mores serve                    # then open http://127.0.0.1:8765/
uv run mores run                      # headless, 1000 years, per-century stats
uv run mores run --years 3000 --dimensions
uv run mores run --config config/mores.toml --snapshot /tmp/world.json
uv run mores config                   # resolved config + trait fingerprint
uv run pytest
node --test tests/*.mjs               # browser helpers (no npm install)
```

the database-backed tests skip unless `MORES_TEST_DATABASE_URL` points at a
**throwaway** database (its tables are dropped every run — never the real
`mores` db). a `mores_test` database on the same local postgres is the
expected shape.

with history (see "querying history" below):

```sh
cp .env.example .env                  # then set MORES_DATABASE_URL
uv run mores db migrate
uv run mores run --years 1000 --log --keep
uv run mores query --list
uv run mores terrain status --run-id 1
uv run mores render --run-id 1
uv run mores export-vault --run-id 1 --world river-people --vault /path/to/local-vault
```

history lives in its own `mores` database — not a schema alongside anything
else — so `drop database mores;` takes all of it and nothing else.

logged runs paint deterministic terrain from their stored seed and config as
they are written. three backends fill the same tables — `[terrain].generator =
"painter"` (bands + voronoi), `"worldengine"` (a pinned imported world), or
`"elevation"` (seeded fBm world: real coasts,
rivers from flow accumulation, regions as connected components; the shipped
default, and what `[weather]` derives its drought and flood cycle from).
historical runs can be retrofitted safely; repainting an
already-covered run is idempotent and repairs any missing settlement assignment:

```sh
uv run mores terrain paint --run-id 1
uv run mores terrain status --run-id 1
```

For generated physical worlds, `mores world` runs WorldEngine in a one-shot
local Docker container and imports its numeric terrain and climate layers.
Mores' Python environment does not need WorldEngine. New runs pin a saved map;
checkpoints embed its geography. Existing runs keep their original terrain.

```sh
uv run mores world build
uv run mores world generate --out worlds/my-world --seed 42
uv run mores world inspect worlds/my-world/world.npz
uv run mores world configure --world worlds/my-world/world.npz --config config/mores.toml --out config/my-world.toml
uv run mores run --config config/my-world.toml --years 50 --checkpoint checkpoints/my-world.mores
```

See [the WorldEngine runbook](docs/runbooks/worldengine.md) for generation,
continuation, physical scale, data units and the film-facing geography fields.
The ready WorldEngine config enables [regional weather](docs/runbooks/regional-weather.md):
local seasons, snowmelt and wet/dry patterns affect food capacity, migration and
founding. Drought and flood histories identify the affected settlements and retain
seasonal evidence for stories. Historical configs keep their earlier weather model.

The [World workshop](docs/runbooks/world-workshop.md) adds a global map and editable
settings to the browser: inspect terrain and climate layers, save complete TOML
configurations, and run a bounded history in the background with saved checkpoints
and narrative events. The detailed world retains its native 1024×1024 geography,
with sharp coastlines, terrain relief and independently sampled weather. Follow
the workshop runbook to generate it and open the setup screen; the original world
and its configuration remain available. The workshop can also generate new
geography, search all saved work, stop/resume a history, and continue it as a
separate next age. **Keep for stories** verifies and records a finished world in
the existing history database for naming, wiki, oracle and film preparation.
The [operations guide](docs/workshop-operations.md) includes the browser workflow
and editable commands through `scripts/workshop.py`.
**Autopilot** combines geography generation, a bounded simulation, verified kept
history and a cited story report in one resumable action. Set its time and
saved-data limits in the workshop, or edit
[`config/autopilot-example.json`](config/autopilot-example.json) and submit it
with the CLI. It identifies connected stories for film preparation without
calling a model or generating a movie.

The [living-world guide](docs/runbooks/living-world.md) covers crops, livestock,
regional plants and animals, crop threats and settlement responses. New templates
enable food purchases over reachable routes, irrigation, rationing, crop changes,
habitat protection and shortage-influenced war. Saved maps and **Why it happened**
retain measured costs and exact event links. The
[500-year Riverlands profile](config/autopilot-living-riverlands.json) is an editable
Autopilot example using the detailed saved geography. Proposed next capabilities
are kept in [living-world ideas](docs/living-world-ideas.md).

`mores render` writes scratch reading surfaces to a run-specific
`renders/run-<id>/`: one markdown file per settlement plus `index.md`, and
the wiki wings — `figures/`, `customs/` (with phylogeny and phase-9
effects) and `lines/` — cross-linked with the settlement pages so the
obsidian graph sees people, places and practices as one web. an
explicit `--out` may be used for another local scratch target, but a non-empty
target must already carry a matching Mores generator marker and manifest. the
legacy `settlements/` tree is never selected or rewritten by default. each
settlement header includes its terrain region when the run has been painted.
`mores flavor names` also generates three remembered festivals per founding
line; rendered portraits link each rite back to its canonical event.

`mores flavor documentary --from-year A --to-year B [--sections N]` writes the
film pipeline's first artifact: cached voice-over sections (kind
`documentary_section`) synthesized strictly from the window's already-guarded
event narrations — `mores flavor narrate` must have covered the window first.
`mores render` then includes a `documentary-<from>-<to>.md` script per
generated window in the reading surface, and
`mores flavor forget --kinds documentary_section` drops the sections for
regeneration.

With `--settlement N` the documentary becomes a story: that settlement is
the protagonist, its events (as either party) drive the sections, and every
name the flavor pass ever minted — endonyms by era, figures, dynasties — is
resolved into the narration, which is written in a storyteller's register
while staying bound to the record's names and numbers. The rendered file is
`documentary-s<N>-<from>-<to>.md`.

With `--myth SETTLEMENT:EVENT_ID` (after `mores flavor remember` has run) it
writes three movements about one remembered event — the telling (the myth as
that culture believes it), the record (what the chronicle preserves), and
the distance between them. `--myth list` ranks the most promising
candidates: most-mythologized memory of the heaviest events. Rendered as
`documentary-m<N>-e<EVENT>.md`.

`mores voice --from-year A --to-year B [--voice NAME] [--out DIR] [--run-id N]
[--dsn URL]` speaks a generated script: one wav per section plus a combined
`narration.wav`, written to `renders/run-<id>-audio/` by default. It uses the
local kokoro-82m weights only — run `scripts/models/fetch-kokoro.sh` once
first (pinned and checksum-verified; the command refuses to download anything
itself). The audio dependencies live in the `audio` group:
`uv sync --group audio`.

### exporting a kept world to the life vault

Only a run marked `keep` may cross into an Obsidian life vault:

```sh
uv run mores export-vault \
  --run-id 7 \
  --world river-people \
  --vault /path/to/local-vault
```

Like the other history commands, `--dsn` is optional and otherwise resolves
from `MORES_DATABASE_URL` without putting a credential in the command line.

The command accepts a lowercase `--world` slug and writes only beneath
`worlds/<slug>/generated/<run-id>/`. Every generated Markdown note declares
`domain: worldbuilding`, `owner: generator`, `access: private`, its world and
run, while `manifest.json` records provenance and SHA-256 hashes. Links include
the world and run path, so identical settlement filenames from two runs do not
collide. Rerendering requires an intact matching manifest and refuses hand
edits. Authored lore belongs in `worlds/<slug>/canon/`, which Mores never writes.
On macOS and Linux, rerender publication uses one native atomic
directory exchange; if that exchange is unavailable or fails, the previous
verified output stays in place. Writer output starts in private temporary
storage, then moves beside the pinned run as a hidden `.mores-recovery-*`
directory before it can become visible. An uncertain interruption or failed
rollback therefore leaves durable recovery there and reports its exact path.
On Linux, when the temporary directory and destination use different filesystems,
staging uses the pinned destination directory so publication stays on one mount.
Every path component is opened without following symlinks. Linux requires libc
and filesystem support for `renameat2` with `RENAME_EXCHANGE` and
`RENAME_NOREPLACE`; there is no non-atomic fallback.
An ordinary successful rerender preserves the displaced output at the exact
`worlds/<slug>/generated/<run-id>/.previous` path. The manifest declares that
path as `previous`, declares `.previous/**` in `index_exclude`, and omits the
subtree from generated-file hashes; Bellows also excludes its dot-prefixed path
from indexing. A further rerender refuses before generating anything while
`.previous` exists, so recovery never grows recursively and is never silently
deleted. After reviewing or recovering it, explicitly move or remove that exact
`.previous` directory to permit one more bounded rerender; no manifest edit is
needed.
The export is a model-free read of already-recorded run facts; it cannot call a
flavor provider or HTTP client.

### keeping and pruning runs

parameter tuning generates a lot of runs nobody will ever look at again, so
**every run is scratch unless told otherwise**. the default is the safe one:
forgetting to mark a run costs a run you did not care about, never one you did.

```sh
uv run mores run --years 1000 --log --keep --note "baseline before retuning war"
uv run mores db keep --run-id 7 --note "the one where the north went matrilineal"
uv run mores db scratch --run-id 7
uv run mores db prune --dry-run           # list what would go
uv run mores db prune                     # delete every scratch run
```

every history table cascades from `run(id)`, so pruning a run takes everything
it produced with it.

## watching it

### continuing a world

`mores run --checkpoint checkpoints/world.mores` saves the complete simulation,
including its random stream and cultural provenance. A display `--snapshot` is
not resumable state. `mores checkpoint --run-id 6 --out checkpoints/run-6.mores`
exports a recorded run; legacy runs are replayed from their stored configuration
and checked against every recorded census. For a long reconstruction, add
`--progress checkpoints/run-6-progress.mores` to resume after interruption. Add
`--register` to keep the verified checkpoint in the database for future continuations.

`mores continue --run-id 6 --years 100 --changes config/continuations/trade-and-disease.toml` creates
a **kept child run** with new years. The parent remains unchanged; earlier history
is inherited through the normal queries and renderer, and names/voices are copied
without model calls. The supplied conditions enable trade and disease. Conditions files contain only
changes; another example is:

```toml
[war]
rate = 0.003
```

Seed, terrain, world geometry and the trait schema remain the world's identity.
Without a database, use `mores continue --checkpoint checkpoints/world.mores
--years 100 --out checkpoints/world-next.mores`; this writes a separate headless
checkpoint and does not log a run. Apply migrations before logging new runs.

`uv run python scripts/test_suite.py --database` enables the full database tests
against the declared disposable `mores_test` database, checking for other active
sessions first. It resolves the connection without putting credentials in commands.

`mores serve` runs the world and streams it. the page animates continuously and
interpolates between years, so change is smooth even though the world only
moves once a year.

| control | |
| --- | --- |
| `space` or ❚❚ | pause the world |
| speed slider | 0.5× to 32× years per second |
| timeline | scrub back through everything so far |
| `←` `→` | step a year (hold shift for 25) |
| `l` or LIVE | jump back to the present |
| click a settlement | its earned age, customs, structures, lineage and wars |

what you are looking at:

- **dots** are settlements, area proportional to population, coloured by their
  dominant culture.
- **the wash underneath** is territory: every point shaded by the population-
  weighted blend of the cultures nearest it. where two cultures meet the wash
  fades between them and loses saturation — that gradient is the cultural
  border, and it is the thing worth watching.
- **rings** mark change, because a slow colour drift is easy to miss. a hard
  double ring is a conquest, a slow bloom is a new settlement being founded, a
  small white ring is a settlement's dominant culture changing.
- **faint lines** run from a subjugated settlement to its conqueror.

colour is derived from the trait vector so that **culturally similar means
visually similar**: every (dimension, value) pair gets a fixed vector, a
culture is the normalised sum of its values, and that direction maps into
OKLab. cultures sharing six of seven customs land next to each other; sharing
none puts them across the wheel. verified monotonic — mean colour distance
falls with every extra shared custom. colour is never the only channel: the
detail panel names every value in text.

scrubbing is instant because the client mirrors the whole run locally; it never
asks the server to seek. the server keeps `[stream].history_years` of history
for clients that join late.

With advancement enabled, the settlement panel shows its **earned age** and
the tiers of its dominant crafts. The least advanced dominant craft sets the
age. Recent age changes show both advancement and knowledge loss, with the
year and driving craft. Scrubbing restores the age at the selected frame and
hides later changes; the change list covers the available stream history only.
Runs with advancement disabled have no age section.

For a paused, synthetic advance → loss → recovery preview, run
`uv run python -m tests.preview_eras` and open the local viewer on port 8766.
This is a separate preview, not a saved world; its title says so. Select
settlement 0 and move the timeline between the four frames. It uses no model
or database and writes no history. Stop it with Ctrl-C when finished.

## reading the output

```
  year  agents  setts  cultures  largest  within  between    edge  regions  subj
   100     814     10        20    0.136   0.940    0.291   0.649        8     1
  2000    7468     60       254    0.052   0.883    0.422   0.461       26    36
```

| column | meaning |
| --- | --- |
| `cultures` | distinct trait vectors alive right now |
| `largest` | share of the population in the single most common culture |
| `within` | mean trait overlap between two agents of the *same* settlement |
| `between` | mean trait overlap between two agents of *different* settlements |
| `edge` | `within - between` — the cultural boundary |
| `regions` | connected groups of nearby, culturally-alike settlements |
| `subj` | settlements currently subjugated by a conqueror |

what a healthy run looks like:

- **`within` high (0.85–0.95)** — settlements are internally coherent. people in
  one place mostly share customs.
- **`edge` large and *flat over time* (~0.45)** — boundaries exist and persist.
  an edge that decays toward 0 means the world is homogenising into monoculture.
- **`largest` small (< 0.2)** — no single culture has eaten the map.
- **`cultures` in the hundreds, not tens of thousands.** one distinct culture per
  agent is not diversity, it is noise. that is a failed run.

`regions` is informative but noisy — the same config across three seeds gave 21,
30 and 42. don't tune against it. tune against `edge` and `largest`.

## the model

axelrod's culture dissemination model (axelrod 1997, *the dissemination of
culture: a model with local convergence and global polarization*), with three
departures, all deliberate:

1. **prestige bias multiplies overlap, it never adds to it.**
   in axelrod, the chance two agents interact *is* their cultural overlap, and
   an overlap of zero means they never interact. that absorbing condition is the
   entire reason cultural boundaries freeze instead of dissolving. prestige here
   scales that probability (`overlap × (1 + w·Δstanding)`), so a prestigious
   neighbour pulls harder on people who already share something with it, and
   still cannot reach across a boundary of total difference.
   `prestige_weight = 0.0` gives you unmodified axelrod.

2. **settlements replace the lattice.** interaction is dense within a settlement
   and sparse between settlements (`foreign_contact_rate`). settlements, not
   grid cells, are the unit of cultural divergence. war and migration are the
   long-range transmission vectors.

3. **agents are born and die.** vertical transmission (children inherit each
   dimension from one parent or the other, then drift) runs alongside horizontal
   copying.

conquest does **not** overwrite a culture. it marks the loser subjugated for
`subjugation_years`, during which its people preferentially contact the
conqueror (`subjugation_pull`) and weight its customs more heavily
(`subjugation_bias`). the culture shifts over decades, and can fail to shift.

### one implementation note that is load-bearing

axelrod's rule is **sequential**. a year of contact is run as
`interactions_per_agent` sub-rounds in which each agent acts at most once
against freshly-read state. batching many interactions per agent into a single
vectorised update looks equivalent and is not: an agent ends up absorbing
different dimensions from many different partners at once, becoming a mosaic of
its whole settlement rather than becoming more like one neighbour. that version
never converges — within-settlement overlap sits at chance no matter how much
contact you add. if you ever "optimise" `_interact` back into one pass, watch
`within` collapse to ~0.2 and you'll know.

## open-ended novelty

trait values are **not a fixed set**. the values in `config/mores.toml` are
SEEDS; a mutation mints a brand new variant with a pointer to the one it
descended from. so trait space grows over a run, an id is never reissued, and
**loss is permanent**.

the two novelty sources do different jobs, deliberately:

| source | what it is | what it does |
| --- | --- | --- |
| `culture.mutation_rate` | invention | mints a new variant with a parent |
| `culture.inheritance_drift` | imitation error | re-rolls onto a variant that already exists |

a child mishearing a parent lands on a practice that exists; it does not invent
one. making both mint would double the minting rate for no conceptual gain.

set `[culture].open_novelty = false` for the old closed set, where a value that
vanishes can only come back as a re-roll collision — which is why, in that
mode, the narration says a practice was **reinvented** ("indistinguishable from
the long-lost X, no thread connects them") and never that it returned.

### most invention dies unnoticed

measured over 800 years across mutation rates spanning 125×:

| outcome | share of minted variants |
| --- | --- |
| never had a second practitioner | **~90%** |
| reached 5 practitioners | ~8% |
| ever became a settlement's leading custom | **~2%** |
| still alive at the end of the run | ~0.7% |

that ~2% establishment rate is near-constant across mutation rates, so
`mutation_rate` linearly controls how many successful innovations a run
produces without changing the odds of any one succeeding. at the default, ~100
inventions per run become somebody's leading custom, and the most successful
single invention has been practised by over 7,000 people — most of the world.

open novelty also differentiates cultures *more* than a closed set, not less
(edge 0.561 vs 0.533 at the default; between-settlement overlap collapses to
0.017 at high rates where the closed set holds 0.199).

### customs have a phylogeny

```sh
uv run mores query custom-lineage
```

```
dimension        label                 generation  born_year  peak_holders  descended_from
marriage_custom  marriage_custom#436   1           639        1420          dowry
food_taboo       food_taboo#382        1           580        1250          fish
```

minted variants carry opaque labels; naming them is the flavour pass's job, and
it can update `trait_variant.label` in place.

on the map, **a variant's colour is derived from its parent's** — hue nudged,
not redrawn — so descent shows up as colour drift and a family of related
customs looks like a family. the drift constant is the largest value that keeps
colour distance monotonic in cultural distance (checked: 0.28 passes, 0.5 and
above break it, and 0.28 costs no contrast against the closed set).

## earned eras

the engine's only upward axis. a dimension marked `craft = true` in the trait
set carries **knowledge tiers**: seeds are tier 0, a minted descendant
inherits its parent's tier, and sometimes a mint is a **breakthrough** — a
better way, tier + 1. the chance is gated by what the minting settlement has
earned (population and wealth, `[advancement]`), and capped so no craft
outruns the settlement's era floor by more than `craft_lead_max`.

a settlement's **era** is the floor of its dominant craft tiers — what its
people actually practise, not what anyone once knew. tiers ride the same
axelrod channels as every custom — spread by contact, imposed by conquest,
dead with their last holders — with one asymmetry, **the ratchet**: nobody
copies a lower-tier craft over a higher one. without it, measured over 4000
years, breakthroughs died as one-holder curiosities and no era was ever
entered. the ratchet is a choice, so it **breaks under the boot**: while a
settlement is subjugated, its conqueror's ways — and the ways of neighbours
already forced — replace better ones, which is how a **dark age** actually
happens; liberation re-arms the ratchet and any surviving keepers re-teach
what they kept. an era change also knows its causes: the gating craft's
holder provenance says whether the age came mainly by invention, contact,
or imposition. era feeds back through carrying capacity and war strength, which is
what makes advancement selected for rather than decorative.

the era *ladder* — `[[advancement.eras]]`, mudbrick up to starfaring — is
presentation data. the engine only ever sees tier numbers; the ladder names
the ages for the chronicle, the settlement pages, and the films
(`mores/filmstyle.py` resolves each act's visual world from its era).
`[advancement].enabled` defaults off in code and on in the shipped config,
the same replay-safety split as weather and alliances: a stored run config
that predates the section replays its rng stream identically.

## trait geometry — read this before retuning

**changing the number of dimensions, or the number of values per dimension,
changes the model's behaviour, not just its detail.** it is not a cosmetic
choice about how much flavour you want. it moves where the whole system sits
between "everyone converges to one culture" and "nothing but noise".

measured in this model, 800 years, 3 seeds each, mean share of the population in
the largest single culture:

| dimensions (F) | values (q) | largest culture |
| --- | --- | --- |
| 4 | 6 | 0.195 |
| 7 | 6 | 0.119 |
| 10 | 6 | 0.060 |
| 7 | 3 | 0.129 |
| 7 | 9 | 0.084 |

more dimensions **and** more values per dimension both mean more surviving
distinct cultures and less dominance by any one of them. adding an eighth
dimension makes the world more fragmented; dropping to four makes it markedly
more homogeneous.

(classic axelrod, on a fixed lattice run all the way to its absorbing state,
predicts the *opposite* for F — more features means more overlap, more
interaction, fewer surviving regions. this model departs from that because it
never reaches an absorbing state: demography, mutation and conquest keep
stirring it. that's why the table above is measured here rather than quoted.)

6–8 dimensions with 5–10 values each is the intended operating range.

### mutation has a ceiling

`mutation_rate` is per agent, per dimension, per year. cultural drift above
roughly `1/N` dissolves axelrod domains into permanent disorder — you get
thousands of distinct cultures, `within` at chance, and no boundaries at all.
the default `0.0002` is well below that. if you raise it and `cultures`
explodes while `edge` collapses, that's the phase transition, not a bug.

## extensibility

trait dimensions are **data**. they live in `config/mores.toml` and nowhere
else. no dimension name, count or value appears in model logic — the engine
only ever sees an `(agents × dimensions)` integer matrix and a vector of
per-dimension value counts. adding a ninth dimension is a config edit and
nothing more; `tests/test_engine.py` runs the engine over trait shapes from
2 dimensions to 9 to keep it that way.

each trait set has a **fingerprint** (`uv run mores config`) recorded with every
run, so runs with different trait sets stay distinguishable when querying
history later.

## architecture

the simulation is headless and knows nothing about drawing. `mores/state.py`
emits world state — settlement positions in world units, populations, trait
vectors as indices, structures with their type and orientation as trait
*values*, lineage — and carries the trait schema alongside, so a client can
render a trait set it has never seen. **no colours, no pixel coordinates, no
palette, no view state.** clients decide how to render. `tests/test_state.py`
and `tests/test_server.py` fail the build if a view-specific key appears.

the browser canvas is one client among possible others. everything about
appearance — the colour mapping, dot sizes, the territory field, the pulses —
lives in `web/`, and a godot client could ignore all of it and read the same
stream.

    server -> client   hello    world bounds, trait schema, run metadata
                       backlog  history so far, chunked by encoded size
                       frame    one per emitted year: settlements + events
                       control  paused / rate acknowledgement
    client -> server   control  paused / rate

structures are declared in `config/mores.toml`, not in code: a rule names a
`kind`, how many people it takes to build one, and which trait dimensions give
its type and orientation. the engine never sees those names.

## querying history

`--log` writes the run to postgres. schema changes are numbered forward-only
sql files in `migrations/`, applied with `mores db migrate`. no orm.

| table | one row per |
| --- | --- |
| `run` | run — trait schema, retention flag, and every config value that was active |
| `settlement` | settlement, with its founding year, parent and extinction |
| `life_event` | birth and death, with kin |
| `settlement_event` | founding, conquest, extinction |
| `trait_change` | change of a dominant value on one dimension |
| `culture_snapshot` | settlement per census year — whole vector as jsonb |
| `culture_census` | settlement × dimension × value — how many people hold it |
| `narrative_event` | a narratable thing that happened, with its cause |

**dimensions are never columns.** they are text values in rows, or keys in
jsonb. adding a ninth dimension needs no migration, and
`tests/test_db.py::test_the_schema_never_names_a_trait_dimension` reads the
active trait set out of config and greps the sql to keep it that way.
`tests/test_history.py` logs a 3-dimension run and a 9-dimension run into the
same tables and asserts no migration became pending.

every run stores its `trait_fingerprint`. runs with different fingerprints used
different trait sets and are **not** directly comparable — see trait geometry
above.

`run.config` holds the **fully resolved** configuration — every knob's actual
value, not a path to a file that has since changed — so a run from six months
ago is still interpretable.
`test_the_stored_config_is_every_resolved_value_not_a_file_path` walks every
field of every config section and asserts it is present with its real value, so
a knob added later cannot silently go unrecorded.

### the queries

`queries/*.sql` are plain files with named parameters, so they work from psql
or pgadmin too. `mores query <name>` fills in the newest run and its last
census year unless you say otherwise.

```sh
uv run mores query runs
uv run mores query trait-cooccurrence --min-settlements 5
uv run mores query trait-spread --dimension food_taboo --value pig
uv run mores query trait-adoption-order --dimension food_taboo --value pig
uv run mores query cultural-ancestry
```

`trait-cooccurrence` reports **lift** — how much more often two values share a
settlement than chance would give. from a 1000-year run:

```
dim_a              val_a     dim_b               val_b       settlements  lift
building_material  mudbrick  burial_orientation  north       6            3.00
burial_orientation north     marriage_custom     trial_year  19           2.48
```

`cultural-ancestry` walks the founding chain back to each settlement's original
line, then asks whether that line is still one culture:

```
founding_line  settlements  distinct_cultures  people
2              13           10                 1572     <- diverged
5              6            4                  763      <- held together
```

### narratable events

alongside the raw state changes, every run logs `narrative_event` — discrete
things with a time, the parties, and a cause. each row is meant to reconstruct
into a sentence, and `mores narrate` does exactly that, deterministically and
offline. no model is involved; the flavour pass (`mores flavor`) is a
separate, out-of-band thing.

```sh
uv run mores narrate                                   # the whole chronicle
uv run mores narrate --settlement 3                    # one settlement's story
uv run mores narrate --type settlement_conquered,mutation_survived
uv run mores query narrative-causes                    # what drives change here
```

```
Year 107: Settlement 10 was founded from settlement 3 by a party of 20.
Year 170: the building material timber, which arose in settlement 3 in year 70
          and was then unknown anywhere in the world, has survived 4 generations
          (115 still hold it).
Year 173: hearth became the majority patron deity in settlement 3, displacing
          river, held by 56% of its people after an influx of 8 people from
          settlement 7.
Year 208: Settlement 10 conquered settlement 3, killing 13.
```

**types**: `settlement_founded`, `settlement_conquered`, `settlement_freed`,
`settlement_abandoned`, `trait_majority_gained`, `trait_majority_lost`,
`trait_extinct`, `trait_reborn`, `culture_diverged`, `culture_converged`,
`mutation_survived`.

### causes are weighted, not chosen

an event stores a **distribution** over causes, in `narrative_cause`, summing
to 1.0. this is not decoration — picking a single winning cause structurally
erases any influence that is diffuse. migration is exactly that: a trickle that
moves real cultural mass without ever producing a discrete moment worth naming.
counting winners scored it at 16 events per run. counting influence scores it
at 13% of everything:

| cause | share of influence | events touched | times dominant |
| --- | --- | --- | --- |
| drift | 36.2% | 8,441 | 7,870 |
| neighbour_contact | 27.2% | 9,976 | 5,473 |
| conquest | 16.4% | 7,488 | 2,800 |
| **migration** | **13.4%** | **8,011** | **1,714** |
| mutation | 4.7% | 1,589 | 956 |
| founder_effect | 1.4% | 1,108 | 203 |

the weights are a real decomposition, not an estimate. every agent carries a
per-dimension tag recording how its current value arrived, inheritance carries
the parent's tag forward, and a copy *within* a settlement inherits the
partner's tag — so a custom brought in by migration two lifetimes ago is still
credited to migration instead of dissolving into "drift". tagging each copy
with its own last hop instead collapses everything to 92% drift and recreates
the erasure; there is a test for that.

`trigger` and `causes` answer different questions and neither replaces the
other. `trigger` is the structural circumstance the sim can point at ("this
pair are kin", "this settlement was conquered"); `causes` is where the holders
of the value actually got it. `lineage_split` is a kinship fact and can never
win a share-of-holders vote, so letting the distribution overwrite `trigger`
silently destroyed it — also tested.

sentences carry the proportions:

```
Year 347: Settlement 2 and settlement 11 drifted apart, now sharing only 2 of 7
          customs — a daughter settlement parting from its founding line —
          carried chiefly by incomers settling among them (63%), not traffic
          with its neighbours (26%).
```

### who was there

every event records the highest-standing people in each involved settlement at
the moment it fired, in `narrative_principal` — agent id, rank, standing, age.
standing moves and agents die, so this is not recoverable afterwards. joined to
the kin links in `life_event`, it is the raw material for named figures and
houses:

```sh
uv run mores query dynasties
```

```
agent_id  settlement  events_led  first_seen  last_seen  mean_standing  children
84764     8           47          760         782        0.938          10
```

`[narrative].principals_per_settlement` controls how many (default 3, 0 to
switch it off).

**thresholds are editorial, not physical.** a custom does not *become* the
majority at any particular share; `[narrative]` is where we decide it does at
0.5, that parting means falling below 0.35 similarity, and that a mutation
counts as having stuck after 4 generations.

### volume, and the one knob that matters

logging costs almost nothing at the defaults — a 1000-year run took 15.2s with
history on against 15.5s with it off. that is because **individual** trait
copies are not logged by default.

there are a lot of them. a tuned 1000-year run performs ~48 million trait
copies; 2000 years is over 100 million. `[history].agent_trait_sample = 1.0`
means one row each, and the run becomes bound by inserts rather than by the
sim. settlement-level changes are always recorded, and they are what the spread
and co-occurrence questions actually need. raise the sample only when you want
to study individual transmission, and raise it a little.

`[history].census_every` controls snapshot and census density; `life_events`
turns off per-birth and per-death rows, which are the bulk of the row count at
the defaults (~285k rows for 1000 years).

## no model calls in the tick loop

nothing in the simulation calls a language model, and nothing in it touches the
network. `mores/flavor.py` is the flavour pass — voices, custom labels,
figure and dynasty names, place names and exonyms, material profiles,
descriptions, narrations and remembered histories — and it runs out of band
against a finished run, never inside a tick (`mores flavor run / figures /
describe / names / narrate / documentary / remember`). remembered histories are cached
separately and render only with `mores render --remembered`; default settlement
files remain canonical. `mores/render.py` renders the finished world to markdown
with no model at all. The shipped flavor configuration is local by default:
`gemma-3-27b` at the loopback LM Studio endpoint. Runtime generation accepts only
local providers at an explicit loopback host. Historical cloud-provider settings
remain readable for saved provenance, but cannot construct a client. Provider,
model, and endpoint command-line overrides are scratch-only; kept runs reject
those overrides before a provider is constructed. LM Studio is shared infrastructure: Mores does not start, stop,
load, or unload its models. `tests/test_no_llm_in_tick.py` enforces that the
engine can import neither flavor nor providers, and that render and vault export
stay model-free.

## every knob is in the config file

`config/mores.toml` holds every tuning value the model uses. that is enforced,
not just intended: `tests/test_knobs.py` reads the config dataclasses as the
source of truth and fails if a knob exists in code but not in the file, or
if the file sets one that no longer exists. adding a knob without exposing it
breaks the build rather than quietly becoming a magic number. every knob is
also asserted to round-trip into the run record, so old runs stay readable.

the ones that most change the model:

| knob | what it does |
| --- | --- |
| `culture.homophily` | exponent on cultural overlap. 1.0 is pure axelrod; higher means people only mix with the very similar and borders harden. weak below ~2 in practice, because foreign contact is already rare |
| `culture.mutation_rate` | invention. linearly sets how many successful innovations happen |
| `culture.inheritance_drift` | imitation error. comparable in size to mutation and easy to forget |
| `culture.prestige_weight` | how hard standing pulls. 0 is pure axelrod |
| `culture.foreign_contact_rate` | the share of contact that crosses a settlement boundary — the main brake on everything long-range |
| `war.rate` | at 3× the default, conquest stops being an event and becomes a permanent background condition |
| `migration.rate` | a trickle by design; it moves real cultural mass without producing nameable moments |
| `world.interaction_radius` | too large and the whole map is one well-mixed pool that never converges |

## phases

- [x] **phase 1** — sim core, headless, per-century trait stats
- [x] **phase 2** — live browser view: canvas, animation, play/pause/speed/scrub,
      click a settlement for its traits and lineage
- [x] **phase 3** — postgres history (jsonb traits, no schema migration per
      dimension) plus example queries
- [x] **phase 4** — full config coverage of every tuning knob, enforced by drift tests

## layout

```
mores/config.py         trait schema + tuning knobs, loaded from toml
mores/traits.py         generic trait-vector operations (overlap, mutate, inherit)
mores/engine.py         agents, settlements, the yearly tick
mores/stats.py          the measurements above
mores/state.py          world state for clients — no view data
mores/server.py         websocket stream + static hosting
mores/db.py             connection + forward-only migration runner
mores/history.py        postgres sink — buffered, COPY, never in the tick
mores/queries.py        runs the files in queries/
mores/narrative.py      narratable events, their causes, and their sentences
mores/flavor.py         the out-of-band flavour pass (names, prose, guards)
mores/render.py         atomic scratch rendering + kept-world life-vault export
mores/cli.py            run / serve / db / query / narrate / flavor / render / export-vault / config
migrations/             numbered forward-only sql
queries/                the example queries
web/culture-color.js    trait vector -> OKLab colour
web/render.js           canvas layers
web/app.js              stream, history buffer, playback, controls
config/mores.toml       every knob
```

Language families and the history oracle:

```sh
uv run mores languages --run-id 6 --out reports/run-6-languages.md
uv run mores ask "Why did settlement 12 change its customs?" --run-id 6
uv run mores ask "What happened to settlement 12?" --run-id 6 --evidence-only
```

The language report derives family ancestry and sound-inventory overlap from saved
voice profiles; the overlap is a proxy, not measured comprehension. The oracle
uses the configured loopback model, selects bounded parameterized queries and
selects relevant recorded rows. Mores supplies factual wording from its deterministic
chronicle and ancestry records, with row citations attached. The model cannot add
historical prose; its bounded selection may be incomplete. Evidence-only mode
makes no model requests. Neither command changes the history.

Culture illustrations use saved ComfyUI workflows and cached local images:

```sh
uv run mores images --run-id 6 --out assets/run-6
uv run mores images --run-id 6 --out assets/run-6 --generate
```

The first command prepares hand-editable graphs. The second resumes missing
images using existing ComfyUI models; it never downloads weights. Re-rendering
the wiki copies hash-verified cached images into its assets and links them from
line pages. See [the culture imagery runbook](docs/runbooks/culture-imagery.md).

The non-film continuation, trade, disease, language, oracle and verification
commands are collected in [the non-film runbook](docs/runbooks/nonfilm.md).

`config/cyberpunk.toml` is a complete alternative world configuration.
`mores flavor materials --roots-only` prepares just the founding-line material
profiles needed by the image pass. `mores flavor repair-names` fills missing
imposed names without a model or changes to existing names.

Vault exports may use `--section history` to publish their owned wiki beside
other generated work for the same run. Links include the section. The normal
keep, symlink, manifest and hand-edit guards still apply.


## source and license

Mores is licensed under [MIT](LICENSE). Model weights, external tools and their
licenses are separate; none are bundled with this source.

A fresh checkout contains code, synthetic fixtures, example configurations and
runbooks. Saved worlds, renders, reports, checkpoints, model weights, backups,
local credentials and private planning notes are excluded by `.gitignore`.
Examples that select saved WorldEngine geography require generating that world
first; see the [WorldEngine runbook](docs/runbooks/worldengine.md).

Browser verification scripts use a separate Playwright installation. For an HTTPS
installation, set `MORES_WORKSHOP_ORIGIN` to that origin in both the server and
verification environment. Ordinary tests use synthetic fixtures and need no model
service, weights or browser installation.
