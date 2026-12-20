# Personal relationships and remembered choices

Fresh Workshop drafts enable **Personal relationships** under **Relationships**.
Loading an older world's conditions retains its original setting. To inspect a
finished world, open **Saved work → People & obligations → Relationships &
memories**, choose a census year and settlement, then choose a named person.
Expand a tie to see their feelings and remembered events. **Inspect** opens the
exact saved source and returns to the same person and year when closed.

Trust, affection and grievance belong to the observer. Friendship can be
one-sided; partnership requires mutual affection between living adults aged at
least 18, or the configured adulthood age if higher. Recorded parents, siblings
and relatives sharing a grandparent cannot become partners. The model does not
infer missing genealogy or retroactively invent relationships. A partnership can
survive distance, but coparenting requires a living, local, fertile partner.
Death or broken trust can end the partnership; the survivor can retain a memory.

Relationships affect actual ration sharing, feasible refuge choices, succession
ballots, occupation responses and a leader's choice between permitting a
homecoming and retaining workers for funded public work. The saved comparison
uses the same base draw. A changed vote does not necessarily change an election;
both comparisons are recorded. Food sharing redistributes an existing ration,
and never creates more food. Releasing workers changes who is available for
later production; it does not charge unperformed future work.

People remember actual aid, delayed homecomings, protection, bereavement and a
conquest associated with the conqueror's recorded ruler. That last memory is
attributed blame; it is not evidence that the ruler ordered an attack. Feelings
are model indices, not measured probabilities or percentages of responsibility.

The default is eight outgoing ties per person and six recent memories per tie,
retained for up to 40 years. Feelings fade annually and encounters can reinforce
them. The event journal keeps the full history after an active memory expires or
a weak tie is displaced. **Influence on personal decisions** controls the effect
on behavior; zero keeps the ordinary decisions while allowing ties to develop.
Turning off **Adult partnerships** still permits friendship and rivalry.

## Runnable study

The hand-editable [relationship riverlands profile](../../config/autopilot-relationships-riverlands.json)
runs 200 years on the existing detailed geography, keeps verified history and
selects up to five story candidates. It uses a 30-minute active budget and 4 GiB
storage budget. The coordinator runs detached and prevents idle sleep on macOS.
No model service is used by this pipeline.

```sh
uv run --no-sync python scripts/workshop.py autopilot-start --spec config/autopilot-relationships-riverlands.json
uv run --no-sync python scripts/workshop.py autopilot actual-autopilot-id
uv run --no-sync python scripts/workshop.py life actual-job-id --year 0
```

Keep the returned identifier. Autopilot reports simulation, history verification
and story selection separately; a running process alone does not prove success.
Edit the input profile for a future study instead of editing frozen run files.

## Verification and written histories

Use the kept run ID returned by history status. The first command independently
replays every year, checks resources, relationship state, actual choice arithmetic,
saved censuses and exact event sources. Choose a fresh output path for each proof.

```sh
uv run --no-sync python scripts/verify_life_evidence.py actual-job-id --out reports/relationship-proof.json --replay-annual --max-seconds 900
uv run --no-sync mores render --run-id 123 --out renders/relationship-study --remembered
```

The written settlement histories include named significant ties and memories
with exact event links. Routine acquaintances remain in the full Workshop census.
Story selection treats routine encounters and developing feelings as context;
changed loyalty decisions and death or broken trust ending a partnership can
anchor an arc. Story connections identify shared people and places without
inventing intentions or dialogue.

The read-only browser check uses the already cached Playwright environment:

```sh
python scripts/verify_relationship_ui.py --job actual-job-id --out reports/relationship-ui-proof
```

It checks the live named selector, memories, exact Why source, desktop and mobile
layout, empty starting relationships and preservation of the working draft.
Migration 020 adds the event kinds; existing `life_snapshot` records hold the
optional relationship census. Old migrations, source worlds and their saved
checkpoints remain unchanged.
