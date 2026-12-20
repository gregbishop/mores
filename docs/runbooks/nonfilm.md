# Continuing and reading a Mores world

All commands run from the Mores project with its uv environment. Keep model
weights local and preinstalled. None of the simulation, language report, wiki
rendering or evidence-only commands calls a model.

## Exact continuation

A display snapshot contains only what a viewer needs. Use a `.mores` checkpoint
for the complete population, dead-agent identities, variants, random streams,
weather, politics, routes, infections and narrative tracker. Checkpoints enforce
a one-GiB size limit before replacing an existing file; oversized state fails
explicitly rather than producing a file the reader cannot load.

```sh
uv run mores run --config config/mores.toml --years 100 --checkpoint checkpoints/example.mores
uv run mores continue --checkpoint checkpoints/example.mores --years 100 --out checkpoints/example-next.mores
```

A kept database world can continue as a new kept child. The parent remains a
finished record. Earlier events keep their original IDs; reading a child includes
its ancestors. Names, voices and other small flavor caches are inherited.
Late confirmations retain their actual event date: an extinction confirmed in
a child can refer to a disappearance before the branch began. Its new evidence
belongs to the child and remains visible without rewriting the parent.

```sh
uv run mores checkpoint --run-id 6 --out checkpoints/run-6.mores --progress checkpoints/run-6-reconstruction.mores --register
uv run mores continue --run-id 6 --years 25 --changes config/continuations/trade-and-disease.toml --out checkpoints/continued-world.mores
```

Legacy runs need deterministic reconstruction because their census is not full
state. Reconstruction checks every recorded census and refuses any divergence.
It saves progress every century. `--register` also stores the verified final
checkpoint in the database so a later child run does not reconstruct it again. Repeating the same command resumes that file.
The occupation-regression rule is now recorded explicitly; old records without
it retain the earlier craft-copying rule. Do not edit a historical run's config
to make a failed reconstruction pass.

Fresh standalone templates (`mores`, `cyberpunk`, `worldengine` and
`worldengine-detailed`) credit every completed trading pair and keep copy-record
sampling separate from simulation randomness. Their recorded settings are
`settlements.trade_accounting = "per_pair_v1"` and
`history.copy_sampling = "independent_v1"`. Earlier configs without these fields
retain `"legacy"`; resuming a saved world or reopening its saved settings keeps
that behavior. Custom templates keep the values they specify.

With independent sampling, changing `history.agent_trait_sample` changes the
amount of copy-event detail recorded, while physical outcomes and narrative
sources stay identical. Verified history replay still requires the original
sampling fraction and behavior settings so that its observations also match.

The conditions file is sparse TOML. It can alter population dynamics, culture,
war, weather, migration, settlement conditions, alliance, secession, advancement,
trade and disease. The seed, world geometry, terrain and trait schema are fixed.
Provider configuration is never a continuation condition.

## Geography and disease

`[trade].enabled = true` uses shortest paths through the elevation grid. Travel
cost reflects slopes, forest, marsh, river and sea. Foreign contact favours cheaper
reachable routes; trade uses those reachable pairs. War and migration retain
their declared distance rules. The map draws the route polylines in world units.
Route openings and closures are recorded when the settlement network changes.
`[trade].settlement_attraction` adds a bounded proximity bonus when founders
compare habitable sites. It favours existing route corridors without extra
random draws; monuments continue to follow the settlements and their history.
The default is zero for older saved configurations, and the supplied continuation
and cyberpunk configurations use 0.75.

`[disease].enabled = true` adds a seeded susceptible/infected/recovered process.
Transmission follows local prevalence and reachable foreign contacts. Newly
infected people first transmit in the following year. Fatality is decided once
at infection's end; survivors acquire temporary immunity. Outbreaks, their ends
and disease deaths become canonical events, available to chronicles and the wiki.
The model is a world-building mechanism, not a medical prediction.

```sh
uv run mores narrate --run-id RUN_ID --type outbreak,epidemic_ended,disease_deaths --limit 15
```

Event-type and settlement filters apply before the display limit, so a short
selection can still find later matching events.

Both new mechanisms default off. `config/cyberpunk.toml` enables them in a new
world with its own data customs, networks, allegiances, augmentation, fabrication
and habitation. It does not change any film workflow.

```sh
uv run mores run --config config/cyberpunk.toml --years 250 --log --checkpoint checkpoints/cyberpunk.mores
uv run mores render --run-id RUN_ID --out renders/cyberpunk
```

## Language and the oracle

```sh
uv run mores languages --run-id 6 --out reports/run-6-languages.md
uv run mores ask "What happened to settlement 12?" --run-id 6 --evidence-only
uv run mores ask "Why did settlement 12 change its customs?" --run-id 6
```

Language families follow recorded founding ancestry. The report shows sound
inventories gained and lost, parent overlap and cumulative overlap with the
founding family. Crossing the configured overlap threshold creates a derived
speech-divergence marker. It does not assert measured mutual comprehension or
invent annual sound changes. The wiki links the report from its index.

The oracle uses only the configured loopback language model. It chooses among
saved parameterized evidence queries; model output is never executed as SQL.
The database separately enforces read-only transactions and five-second query
deadlines. The model selects relevant returned row IDs; Mores supplies the factual
wording from its deterministic chronicle, variant ancestry and settlement records.
The model cannot add historical prose or attach another event's cause weights.
Answers include the cited rows. Truncated evidence is labelled. Evidence-only mode works with
no language model. The SQL also runs through `mores query oracle-events`.

Canonical event evidence is always included. Explicit settlement numbers and year
ranges survive model planning; a made-up dimension filter is discarded against
the recorded trait registry. Event rows include the deterministic chronicle
sentence, and person IDs have explicit names so they cannot reasonably be read as
population counts. Cause weights are attribution scores in this simulation.
The model can still select incomplete or less relevant evidence. The oracle is a
record finder, not an exhaustive historical synthesis or an independent proof of
causation. Inspect the cited rows before using an answer as a story source.

Save the actual filters and bounded evidence alongside an answer:

```sh
uv run mores ask "What changed in settlement 12 between years 5024 and 5025?" --run-id 8 --limit 12 --out reports/oracle-answer.md --evidence-out reports/oracle-evidence.json
```

## Names and checks

```sh
uv run mores flavor repair-names --run-id 6
UV_OFFLINE=1 uv run pytest
UV_OFFLINE=1 uv run python scripts/test_suite.py --database
node --test tests/test_era_view.mjs
```

Name repair fills missing imposed names from their recorded phonology, using a
bounded deterministic syllable search and the existing dictionary, collision,
length and voice guards. It never changes a cached name. Fallback provenance is
stored with each new row. Unbuildable or exhausted inventories remain explicit
gaps rather than receiving invented sound inventories.

The database runner resolves the existing deployment credentials internally,
uses only `mores_test`, holds an advisory lock and refuses competing sessions.
Its test fixtures are destructive in that disposable database; production and
kept worlds must never be used for fixtures.

For an isolated viewer check, start `uv run python -m tests.preview_eras` and run
`UV_OFFLINE=1 uvx --from playwright python scripts/verify_viewer.py` in another
terminal. This is a synthetic preview, not the live application. The browser
uses a fresh headless profile and saves screenshots under `reports/viewer/`.
It does not inspect existing tabs. Stop the preview with Ctrl-C when finished.

## The current reading destination

Run 6's updated wiki is published under `worlds/mores/generated/6/history/` in
the owner vault. Its existing `characters/` sibling belongs to the film work.
Use `mores export-vault --run-id 6 --world mores --vault VAULT --section history`
for that destination; do not export over the shared run directory. The section
uses the same checked manifests, protected links and prior-output preservation
as the normal exporter.

## Verified continuation on 7 September 2026

Run 8 is the kept continuation of run 6, from year 5,000 to 5,025. Its published
reading surface is `worlds/mores/generated/8/history/index.md` in the owner vault. Its conditions
are saved in `config/continuations/trade-and-disease.toml`. The original is still
run 6. The branch's checkpoint is `checkpoints/run-6-trade-and-disease.mores`.

```sh
uv run python scripts/verify_branch.py --parent 6 --child 8 --baseline reports/run-6-parent-after-culture.json --checkpoint checkpoints/run-6-trade-and-disease.mores --hashes-only --out reports/run-8-verification-current.json
```

This verification compares the parent with its saved pre-branch baseline, checks
cache and variant identities, includes delayed confirmations, compares file and
database checkpoint hashes. The current baseline includes the 32 explicitly added
culture profiles and images; the original pre-branch baseline is retained.
`--hashes-only` keeps this routine check small in memory. Omit it to load and
advance a copy one year in memory; the recorded earlier continuation check already
proved that path. Neither mode writes to history.

The viewer uses the recorded vocabulary for invented customs. A reconnect after
older frames expire receives the visible vocabulary and its color ancestry in
bounded messages before replay frames.

Exporting a continued world uses one shared cast lookup. Migration 014 adds the
combined run/event cause index used by inherited histories. Apply the numbered
migrations before publishing; use a fresh export connection after adding an
index. The exporter still enforces its manifests and protected destination rules.
