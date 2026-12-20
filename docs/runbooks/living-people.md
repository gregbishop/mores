# Living people: study, inspect and verify

This workflow builds a world with persistent household hardship and movement,
grain obligations, succession, paid public works and continuing occupation. The
ordinary study and deliberately stressed scenario are separate saved worlds.
Neither uses a model provider. See [People and obligations](people-and-obligations.md)
for the settings and historical reader.

## Ordinary study

The hand-editable [riverlands profile](../../config/autopilot-people-riverlands.json)
runs 200 years on the saved detailed WorldEngine geography. Its 30-minute active
budget and 4 GiB storage limit cover simulation, verified history and up to five
story candidates. It preserves the geography and older saved runs.

```sh
uv run --no-sync python scripts/workshop.py autopilot-start --spec config/autopilot-people-riverlands.json
uv run --no-sync python scripts/workshop.py autopilot actual-autopilot-id
```

The first command returns a durable identifier. Read that identifier's status to
find its saved job and final report. Autopilot owns its pause/resume controls and
keeps its finished world only after exact history replay. No cloud or local model
rendering is launched by this profile.

## Controlled rare-event search

The [scenario conditions](../../config/scenarios/controlled-personal-lives.toml)
use ordinary simulation settings to look for homecomings, a funded host delaying
a return, a grain default and restricted road benefits. No event or mid-run state
is injected. A search may finish without all four; its evidence lists what is
missing and preserves its best actual result.

```sh
uv run --no-sync python scripts/create_life_scenario.py --base config/worldengine-detailed.toml --out-dir reports/personal-life-search --detach
```

The checked-in limits are at most eight seeds, 100 years each and 300 seconds of
active searching. The log sits beside the output directory. Saved generations
allow `--resume` with the same conditions and limits; changed source or budgets
are rejected. Use a new output directory for a different experiment.

A returned `best_job_id` is a completed controlled world, not yet verified history.
Use the supported Workshop operation and inspect its history status:

```sh
uv run --no-sync python scripts/workshop.py keep actual-job-id
uv run --no-sync python scripts/workshop.py history-status actual-job-id
uv run --no-sync python scripts/workshop.py life actual-job-id --year 0
```

## Evidence and written histories

For a verified kept world, this independent replay checks each annual food and
construction account, real household identities, finite debt balances, exact
narration and saved census coverage. It also validates source ordering, truthful
tribute batches and named story citations. A report without `--replay-annual`
explicitly says the annual replay was not performed.
Narrative magnitude is compared at the database column's declared `real`
precision; event identities, participants and JSON details still compare exactly.

```sh
uv run --no-sync python scripts/verify_life_evidence.py actual-job-id --out reports/personal-life-proof.json --replay-annual --max-seconds 600
uv run --no-sync mores render --run-id 123 --out renders/personal-life-study --remembered
```

Use the actual run ID shown by history status. Rendering reads recorded facts and
cached names; it does not call a model. Settlement Markdown includes its latest
life census, actual officeholder, household hardship, obligations, project
progress and occupation, with exact event links. Canonical numeric identities
remain technical references; reader prose uses proper names.

The UI verifier in the companion runbook checks a named saved world's desktop and
mobile reader. Choose fresh evidence paths to retain earlier proofs. A source
change after a study requires a new compatibility check; a running process is
not evidence that the resulting history is correct.

## Interpretation limits

Founding household units begin as co-residents; recorded parent–child links are
used when present. Votes, loyalties and behavior are bounded simulation rules.
They do not constitute generated inner thoughts or conversations. Food nutrition
uses consumed grain from the annual balance; people do not consume it twice.
Grain transfers require ecology, while debt deadlines remain active if a branch
turns ecology off. No food observation means no invented repayment or forgiveness.

Projects consume wealth, materials and labor in paid stages. Service capacity is
fixed when built; population growth does not conjure a larger structure. When
ecology is off, construction pays for explicitly aggregate materials. Road
restrictions withhold the owner's road benefit, not all travel. A host's refusal
can delay a feasible return for at most two years while its unfinished project
remains funded. Occupation flight is a household decision, so an occupied town
can retain residents who collaborate or resist.
