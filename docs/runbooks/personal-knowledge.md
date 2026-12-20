# Personal knowledge, secrets and rumors

People initially know only private actions in which they participated. The first
supported actions are giving food from one's own ration and a leader delaying a
household's homecoming for actual funded work. “Private” means restricted knowledge;
it does not invent theft, secret motives or dialogue.

Each adult with a retained report may share one report with one actual co-resident
per year. Newly learned reports cannot be relayed until a later year. Migrants carry
their own knowledge to their new home; an unstaffed trade route does not transmit
news automatically. A report can misidentify an adult resident, falsely crediting a
helper or accusing the wrong person of delaying a return. Repeating hearsay does not
reinforce confidence. An original witness can later confirm or correct a report.

Beliefs are separate from canonical facts and direct relationship memories. Their
bounded preference adjustment affects leadership ballots and occupation loyalties
when personal relationships are enabled. Each decision records the comparison with
the same personal ties and base draw but without belief influence. A correction
removes the mistaken attribution from future choices; past events stay intact.
This layer does not yet simulate private debts, promises, deliberate lying, theft,
or treaty negotiations. Those require their own recorded actions and rules.

## Settings and reader

New Workshop drafts enable Knowledge alongside Relationships. Old saved
configurations remain off unless explicitly branched with the setting enabled.
Enabling it in a branch starts empty at the branch year, without retroactive secrets.

- Personal knowledge & rumors: enable the component.
- Reports retained per person: 1–32, default 8.
- Report retention: 1–500 years from the original event, default 30.
- Annual sharing chance: default 0.35.
- Misidentification chance per transmission: default 0.12.
- Influence on votes and loyalties: default 0.6; zero preserves ordinary choices.

Open a saved world's **People & obligations → Knowledge, secrets & rumors**, then
choose a named person. Each report shows the person's belief, its confidence as a
model index, the independently recorded fact, and exact source buttons. Reader
access to facts does not give those facts to simulated characters. Old worlds hide
the section. Fresh worlds correctly show no recorded knowledge yet.

## Runnable study and verification

The editable Autopilot specification is `config/autopilot-knowledge-riverlands.json`.
When the history service is available, the normal workflow is:

```sh
uv run --no-sync python scripts/workshop.py autopilot-start --spec config/autopilot-knowledge-riverlands.json
```

An offline study needs no database or model. Supply a complete imported-world
configuration and a fresh output directory. It explicitly produces unpublished
evidence; it does not masquerade as a kept world in Workshop.

```sh
uv run --no-sync python scripts/verify_knowledge_study.py --config config/worldengine-detailed.toml --out reports/knowledge-study --years 200
```

Use `--resume` with the same output after interruption. Checkpoints and journals are
saved every 25 years. Its journal verifier checks actual source identity, original
witnesses, later-year transmission, wrong attribution, corrections and the ballot
comparison. Resource ledgers are checked every year. Checkpoint regression tests
independently continue the same world and narrator from a saved midpoint.

The guarded real database gate remains:

```sh
uv run --no-sync python scripts/test_suite.py --database -rs --tb=short
node --test tests/*.mjs
```

Migration 021 only expands accepted event kinds. Apply it with the existing
`mores db migrate` command before restarting the owned Workshop. Do not publish a
new kept study until migration, real database checks, preserved-world readback and
the named reader at the destination have been verified.
