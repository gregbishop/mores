# Community traditions and named histories

**Community & traditions** opens a saved community census without changing the
working draft. It brings together civic affiliations, remembered accounts,
observances, crop and herd selection, and the history of inhabited sites. Community
records are independent of ecological snapshots; memories and rituals remain
available in a world without the living landscape. Breeding requires crops or herds.

New worlds use proper settlement names immediately. Generated cultural names take
precedence when available. Names in timelines and stories follow the event year;
opening an older world improves its displayed names without rewriting its facts.

## Start a new community study

In the Workshop, enable **Community life** under **Community &
traditions**. **Features and frequency** contains the five individual switches
and the exposed timing and response controls:

| Control | Meaning |
| --- | --- |
| Competing memories | Communities retain attributed interpretations of factual events. |
| Civic factions | Living adults affiliate with civic interests and participate in recorded decisions. |
| Festivals and rituals | Observances can consume recorded food and wealth. A tradition does not guarantee an occurrence. |
| Crop and herd selection | Paid selection changes inherited characteristics; enable the living landscape to supply crops and herds. |
| Returns to abandoned sites | A founding party can establish a new community at a former settlement's site. |
| Conflict from remembered grievances | Sets the possible contribution of recorded grievances to conflict initiation. |
| Memory half-life (years) | Sets the decay timescale for retained memories. |
| Observance interval (years) | Sets the interval used by observance traditions. |
| Selection response | Sets the response of inherited crop and herd characteristics to selection. |
| Return travel range | Bounds the distance considered for returning parties, in world-coordinate units. |
| Minimum years abandoned | Sets the minimum known abandoned interval before a return. |

The complete configuration preserves advanced values beyond these controls.
Missing historical community settings leave community life disabled; opening an
older run does not enable new simulation rules in that run.

The hand-editable [community study profile](../../config/autopilot-community-riverlands.json)
starts a new 200-year history on the existing detailed Riverlands geography. It
enables all five community features, the living landscape, settlement responses,
regional species, trade and regional weather. Its simulation seed, duration,
resource bounds and story selection are explicit JSON values. Editing this file
changes the next study; it does not change an existing frozen plan or world.

From the project directory, this command deliberately starts the new study:

```sh
uv run --no-sync python scripts/workshop.py autopilot-start --spec config/autopilot-community-riverlands.json
```

The result supplies an Autopilot ID. Use that returned ID to inspect progress and
the eventual report; the saved JSON plan and complete TOML remain with its
Autopilot artifacts. The study may finish without a return or a particular
conflicting account. Inspect actual events rather than treating absent rare
outcomes as proof that a mechanism failed.

## Read a saved community

1. Open **Saved work** and find the history by its name. Choose **Community &
   traditions** on the card. The same button appears below a completed run.
2. Choose **Recorded year** and **Community**. Available years come from saved
   censuses. The selected community is retained across years when it is present.
3. Read **Interests & decisions**, then expand **How this community remembers
   its past**. The lower sections show observances, inherited crop/herd traits
   and site history. **Locate this community** opens the separate location map.
4. Use an **Inspect … record** or **Inspect factual source** button for exact
   evidence. Closing the explanation returns focus to that source. Closing the
   community view preserves the parent search, scroll position and working draft.

If a requested year has no exact census, the view states the recorded year it can
show. A final snapshot can be inspected before Keep; historical censuses and exact
database event citations require verified saved history. Older worlds without
community records show that limit explicitly. The main climate preview continues
to show starting community state at year 0; changing a climate preview year does
not simulate a community's future.

Factions are civic affiliations among living adults, not occupations. Membership
is a count of affiliated adults; proposal support is actual adult ballots. The
recorded weighted score is a model decision quantity, not a causal percentage.
Breeding traits are bounded indices, selection generations count selection steps,
selection labor is a fraction, and selection costs use wealth units. Food spent
at an observance uses person-years of food; participant counts come from its
recorded attendee list.

A returning settlement has a new identity and keeps its actual sending parent.
The former settlement retains its own lifetime and name. Shared site history
connects their locations without reviving the former people or silently merging
the two communities. If only an observation of abandonment was recorded, the UI
does not invent the departure year.

## Beliefs, facts and names

Remembered accounts are explicitly labelled as attributed beliefs. Accounts from
different communities are shown together only when they refer to the same exact
recorded source. A community's claim can disagree with that event; the factual
source remains a separate block. The explanation view distinguishes **Recorded
causal links** from **Accounts & source references**. Interpretation, transmission,
commemoration and shared site history do not themselves establish causation.
Unresolved or ambiguous references remain unavailable rather than linking to a
nearby event. Story candidates retain source events for inspection.

Paid crop improvements, faction investments and observances remain available in
story evidence. Those routine activities alone do not make a sequence ready for
film preparation. Headlines and summaries foreground recorded consequences so a
war is not hidden behind improvements made before or after it.

Names appear in maps, history, transfers, explanations, the original viewer and
story reports, including older saved worlds. Recorded names and recorded renamings
take precedence at their historical year. Previously unnamed places receive stable
proper names without consuming simulation randomness. This reader projection does
not rewrite old canonical events, checkpoints or population history. Internal IDs
remain useful in machine-readable evidence and exact citations. An older server
without a usable recorded name or legacy seed displays **Unnamed settlement**.

## Read-only command workflow

The existing operator helper prints JSON and uses the local Workshop API. First
list saved work, then substitute the actual returned job ID in the later commands:

```sh
uv run --no-sync python scripts/workshop.py library
uv run --no-sync python scripts/workshop.py community saved-job-id
uv run --no-sync python scripts/workshop.py community saved-job-id --year 0
uv run --no-sync python scripts/workshop.py history saved-job-id --offset 0 --limit 100
uv run --no-sync python scripts/workshop.py why saved-job-id 123
```

Use an actual event ID from that job's history for `why`; `123` above is a
placeholder. `community` sends only a GET to
`/api/workshop/jobs/{id}/community?year={year}`. Omitting `--year` requests the
latest saved census; zero is valid. The response carries `available`, requested
and recorded years, the available census years, and the map's community data.
These commands do not start, resume, Keep or modify a world.

## Verification

The focused browser fixture is explicitly synthetic and intercepts every request.
It checks safe account text, exact factual-source navigation, historical-year
selection, independent capability gates, stale responses, focus, draft preservation
and mobile layout. It is not evidence from a simulated study:

```sh
python scripts/verify_community_ui.py --out reports/living-cultures-verification/ui-fixtures-review
```

For an existing kept community job, the live verifier is read-only. Supply real
job and Autopilot IDs and a new evidence directory:

```sh
python scripts/verify_living_cultures.py community-job-id --legacy-job older-job-id --autopilot autopilot-id --require memories factions rituals breeding --out reports/living-cultures-verification/browser-review
```

Add `conflicting_accounts` or `resettlement` to `--require` when actual saved
evidence is expected. A required but absent outcome fails explicitly. The verifier
also checks named history, source explanations, the report download, working-draft
preservation and desktop/mobile views. It refuses to overwrite an existing report.
`--legacy-viewer-url` optionally checks the original local viewer with outgoing
socket controls blocked; only a map selection is used. Neither verifier launches
or advances a real world, installs dependencies or downloads models.
