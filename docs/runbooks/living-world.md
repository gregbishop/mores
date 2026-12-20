# Living landscape and recorded explanations

The workshop can simulate vegetation, animal feeding groups, crops, livestock
and food stores. Enable **Living landscape** in the sidebar before starting a
new run. Its harvest, woodcutting, cultivated area, storage, livestock and food
dependence controls are saved with the complete TOML configuration. Loading an
older ecology-disabled world keeps its original behavior.

**Map layer** includes trees and woodland, grass, flowering plants, small
wildlife, wild herbivores, predators, pollinators, fish, cultivated crops,
pasture and soil fertility when the corresponding layer exists. Trees and land
animals are shown on land; fish are shown in water and recorded waterways.
The ecological grid is separate from the detailed geography. Zoom preserves the
terrain's native coastlines and does not invent ecological detail between samples.

Plant and cultivated-land values are cell cover fractions. Animals are aggregate
biomass or abundance indices, not counts of individual organisms. Crop and pasture
areas use world square units; livestock uses aggregate livestock biomass units.
Food reserves, consumption, harvest, foraging, hunting, fishing and seasonal yields
use person-years of food. Food support compares available food with annual need;
harvest adequacy compares the harvest with its normal potential. These are
deterministic model quantities, not calibrated ecological forecasts.

**Annual food need at year start** uses the population present before that
year's births, deaths and movement, so it can differ from the displayed census.
**Food in growing crops** remains in the fields and is separate from stored
reserves. Seasonal harvests use shared northern calendar names; southern
harvests occur with a half-year offset.

## Food exchange, responses and regional species

New templates enable **Settlement responses** and **Regional species and crop
threats** under Living landscape. Older saved configurations leave these additions
off unless deliberately enabled for a new world. Their complete settings remain
in the saved TOML. The sidebar groups numeric controls under **Farms and food
stores**, **Food trade and responses**, and **Species and crop threats**.

**Settlement responses** allows recorded decisions to irrigate, ration food,
change crop allocation or protect habitat. The landscape's settlement view shows
the saved decision label, reason, adoption year and current levels. Irrigation,
rationing, habitat protection and crop allocation are percentages; crop areas
elsewhere remain world square units. Response costs use wealth units. Irrigation
water is a model availability quantity multiplied by world area, not litres.
Changing crops can sacrifice food already growing in the fields; that loss is
shown separately.

**Food exchange & consumption** shows imported and exported food, transport loss,
payments and the actual recorded transfers for the selected settlement and year.
Imports are food received; exports are food sent. Transport loss is an amount of
food in person-years. Per-transfer payments are calculated from the recorded price
and food dispatched, including food lost in transit. A recorded status explains unavailable, unaffordable or
unneeded purchases without inferring a refusal. Food transport also requires
terrain-aware trade to be enabled. Buyers need wealth and reachable suppliers
need actual surplus.

Rationing reduces planned consumption and may conserve food. It does not claim
that everybody ate enough: **Annual food need at year start**, **Food consumed**,
**Planned consumption after rationing** and **Unmet food need** retain distinct
meanings. Deliberately forgone food remains part of unmet nutritional need.

The **Regional species** layer group uses the simulation's recorded catalog of
named plants and animals, their habitat descriptions and their units. Land
species follow native land boundaries; aquatic species follow water and recorded
waterways. Species divide existing feeding-group stocks, so adding their values
to those groups would double-count the same habitat stocks. These are stylized
habitat preferences for a fictional world, not claims about a real ecosystem.
**Crop pests** and **Crop disease** show crop-host burden fractions; the settlement
view also shows measured food losses. The local species list describes recorded
stocks near the selected settlement. Earlier worlds without these records hide
the additional sections and layers. An abandoned settlement in a legacy living-v1
snapshot may retain habitat readings from its last occupied year; the view states
that their exact measurement year was not recorded.

## Inspect a world

1. Use **Update preview** to inspect the starting landscape. Changing **Climate
   at year** samples future climate, while plants, animals and land use remain at
   year 0. The map states both contexts explicitly.
2. After a run produces a snapshot, **Open this run’s settings & map** displays
   its saved settlement and ecological state at that snapshot's year. This
   existing action deliberately loads the run's settings into the draft.
3. For an independent historical view, use **Inspect living landscape** beneath
   a run result, or **Living landscape** on its **Saved work** card. This opens a
   separate map and preserves the draft. Choose **Recorded year**, then a layer.
4. Select a **Recorded settlement** to read its crops, herds, food support,
   reserves and seasonal harvests. Click a map region for local habitat stocks.

Only available snapshots appear in **Recorded year**. A completed run can expose
its own final snapshot before Keep; earlier ecological history requires
**Keep for stories** and its verified record. If the requested year does not have
an exact record, the view states which saved year is displayed. Missing or
ecology-disabled history is reported explicitly; no earlier land use is invented.

## Why an event happened

Open **Read history**, then choose **Why it happened** beneath an event. The same
action is available under an Autopilot story candidate's **Read the source
events**. Both open the exact event within the selected run.

The explanation shows the recorded circumstance, contributions, mechanism
measurements, people, places and evidence limits. A separate location map shows
the recorded places when geography is available; the text list remains usable if
the map cannot load. Closing the explanation returns focus and scroll position
to its source, retaining the history search and the working draft.

- **Recorded drivers** retain their measured model input values and units. They
  are not causal effect sizes or percentages of responsibility.
- **Cultural provenance** weights describe how people acquired customs. They
  are not numerical explanations of every structural event.
- **Recorded trigger categories** state a categorical basis without inventing
  a numerical weight.
- **Linked records** require an exact saved source reference within the same
  history. Events close in time never create an inferred causal connection.

Food pressure can contribute to war initiation when the recorded initiation draw
crosses the food-adjusted threshold. The saved instigator and intended target are
separate from the eventual winner and loser. Only an explicitly recorded shortage
reference creates a linked explanation; a nearby shortage or a conquest outcome
does not establish a motive. Follow the linked source event to inspect the actual
food shortage. Recorded loot describes food transferred after combat.
An ongoing shortage can span generations: the earlier event dates its onset,
while the war's own measurements describe needs and risks when the attack began.
In enhanced worlds, a recovery links back to the crisis it resolves; remaining
crop damage is not credited as a cause of improvement.

Missing drivers, individual participants, before/after measurements or explicit
links remain visible as evidence limits. No model service is called to invent an
explanation. Older servers hide unsupported controls and receive no ecology or
explanation requests.

## Inspect from the command line

The existing operator script reads the same local Workshop records and prints
JSON. Use a job ID from `library` and a positive event ID from that job's
`history` response:

```sh
uv run python scripts/workshop.py library
uv run python scripts/workshop.py ecology JOB_ID --year 20
uv run python scripts/workshop.py history JOB_ID
uv run python scripts/workshop.py why JOB_ID EVENT_ID
```

Both `ecology` and `why` use read-only requests. Omit `--year` for the latest
saved landscape; the response keeps `requested_year` and `recorded_year`
separate when an earlier census supplies the record. The explanation uses the
event's exact identity within that job's verified history. Missing records stay
explicit, and these commands do not start a run or Keep an unfinished world.

## Verify the browser workflow

Use the cached Playwright environment already used by the workshop verifiers:

```sh
python scripts/verify_living_world.py JOB_ID --out reports/living-world-verification/browser
```

Replace `JOB_ID` with an existing kept ecology run. The default is read-only:
it opens existing data and verifies year/layer selection, food/crop units, exact
event references, delayed-response handling, focus, draft preservation, desktop
and mobile layout. It saves screenshots and a JSON report at the chosen output.
Optional `--legacy-job JOB_ID` and `--autopilot AUTOPILOT_ID` verify a legacy
world’s unavailable ecology and Autopilot’s source-event action.

`--require-ecology-link` additionally finds an actual food-shortage record with
an explicit source reference, follows its **Why it happened** button to the
recorded harvest failure, and verifies the source citation and return focus.
`--legacy-url URL` opens a separate fresh browser context for an explicitly
selected older local server and proves unsupported controls stay hidden and
unsupported requests are absent. This compatibility check only reads data and
calculates a draft preview; it never uses simulation controls.

For a kept world with the new mechanisms, add `--require-society` and
`--require-biodiversity`. `--require-food-trade` requires an actual food transfer
in its saved censuses. `--require-food-conflict` requires a recorded
shortage-contributed conflict, scans up to 10,000 loaded history events and follows
its exact shortage source. For a longer study whose source episodes occurred near
its founding, `--history-limit 50000` extends that explicit search bound. These requirements fail honestly if the chosen world
does not contain the evidence. `--previous-ecology-job JOB_ID` checks that an older
living-v1 world does not acquire invented policy or species displays. Additional
screenshots show responses, exchanges, land/water species and crop threats on
desktop and mobile.

`--launch --years 20` explicitly permits one bounded new run and **Keep** through
the visible UI. It uses the currently selected saved geography and requires the
workshop's configured history database. It does not generate geography, install
dependencies, load models, alter the separate original viewer or operate shared
services. The new job ID is written immediately to the report so an interrupted
check can resume in the default read-only mode using that ID.

Focused code checks:

```sh
node --test tests/test_ecology_ui.mjs tests/test_why_ui.mjs tests/test_world_map.mjs tests/test_workshop_ui.mjs tests/test_autopilot_ui.mjs
```

To verify a kept world's ecological censuses and exact event links against its
checkpoint and the real history database, use:

```sh
UV_CACHE_DIR=/private/tmp/mores-worldengine-uv uv run --no-sync python scripts/verify_living_evidence.py JOB_ID
```

This reads the selected world and saves a destination report and factual story
candidate report under `reports/living-world-verification/`. It does not change
the saved world, history or existing Autopilot reports.

Before a separate implementation verification, the preservation script can create
a new baseline while checking an earlier one:

```sh
UV_CACHE_DIR=/private/tmp/mores-worldengine-uv uv run --no-sync python scripts/verify_living_preservation.py --capture --out-dir reports/living-societies-verification --prior reports/living-world-verification/before.json
UV_CACHE_DIR=/private/tmp/mores-worldengine-uv uv run --no-sync python scripts/verify_living_preservation.py --out-dir reports/living-societies-verification
```

Capture refuses to replace an existing baseline. It first checks inherited file
hashes, then includes every current kept job's artifacts and existing Autopilot
files. Both commands only read simulation/history state; the second checks saved
run identities, original-viewer continuity and the paused Workshop before writing
its separate preservation report.

## Reproduce the living-societies study

The editable `config/autopilot-living-riverlands.json` specifies 500 years with
the detailed saved WorldEngine geography and the society/species features enabled.
Its complete configuration is frozen when submitted through the running Workshop:

```sh
UV_CACHE_DIR=/private/tmp/mores-worldengine-uv uv run --no-sync python scripts/workshop.py autopilot-start --spec config/autopilot-living-riverlands.json
```

This starts a new independent world. To inspect the existing study, use its saved
Autopilot ID instead of submitting the profile again. Once its history is kept
and verified, the enhanced evidence check reads its files and database records:

```sh
UV_CACHE_DIR=/private/tmp/mores-worldengine-uv uv run --no-sync python scripts/verify_societies_evidence.py JOB_ID --out reports/living-societies-verification/destination.json
```

Use a separate output path for a subsequent audit. The check compares the saved
checkpoint with the verified replay, verifies every recorded ecological census,
food-transfer accounts, species stocks, exact event sources, war outcomes and
story citations. Add `--replay-annual` to replay independently in memory and check
food conservation in every intervening year; it can take about as long as another
simulation pass. These checks do not rewrite the source world or its history.
