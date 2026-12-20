# People and obligations

The Workshop has a separate **People & obligations** reader for saved
households, grain aid and debt, leadership, shared construction and occupation.
It preserves the working draft and reads the selected world's own census. Its
records are available independently of community traditions and ecological maps.

## Prepare a new world

Fresh Workshop drafts enable **People and obligations**. Opening a saved setup
preserves its complete configuration: an older world without `[life]` stays
disabled. Turning a feature on in a new draft does not add records to an older
history or resume that history.

Under **People & obligations**, expand **Features and responses**. The individual
switches are **Households and homecomings**, **Grain aid and debt**, **Leadership
and succession**, **Shared construction**, and **Occupation and loyalties**.

| Control | Meaning |
| --- | --- |
| Nutrition threshold for seeking refuge | Nutrition threshold considered alongside sustained food deficit. |
| Refuge travel range | Maximum considered refuge travel distance in world coordinates; saved terrain constrains reachable destinations. |
| Minimum years before homecoming | Minimum displacement interval before a feasible return can be considered. |
| Grain aid capacity | Bounds donor budgets and route capacity relative to population; transfers still require actual food. |
| Loan term (years) | Sets the due year when a new grain loan is issued. |
| Funded construction stages | Required paid stages for a new project; an unfunded year does not advance completion. |
| Construction labor share | Share of production labor committed to funded construction. |
| Structure maintenance cost | Wealth cost of upkeep, scaled by recorded capacity and condition. |
| Occupation tribute share | Share of existing wealth transferred to the occupier each year. |
| Resistance pressure | Controls the possibility of recorded resistance shortening an occupation term. |

The complete TOML also retains adult age, nutrition decline and recovery,
starvation settings, aid range and debt grace. Food hardship and grain transfers
use the living landscape's actual food supply. Leadership and construction can
operate without ecological snapshots; construction then records paid aggregate
material procurement. A particular world need not produce every rare outcome.

The main climate preview labels life data **Starting people & obligations · year
0**. Previewing a later climate year does not simulate future households, debts
or rulers. A completed run's records carry their actual saved year.

## Read a saved census

1. Open **Saved work**, find the named run, and choose **People & obligations**.
   The same button appears below a completed run.
2. Choose **Recorded year** and **Settlement**. The place remains selected when
   it exists in the newly selected census.
3. Expand a household, debt or project to inspect its actual facts and named
   people. Leadership shows recorded claims and votes. Occupation distinguishes
   the occupier from residents recorded as collaborating or resisting.
4. Choose **Inspect … · year …** for an exact recorded source. Closing **Why it
   happened** returns focus to that record. **Locate this settlement** opens its
   separate historical map.

Only saved censuses can be browsed. A request between censuses shows the latest
census at or before that year and labels the year actually shown. Before **Keep
for stories**, the final snapshot alone is available. Exact event citations need
verified saved history. Missing, future, ambiguous or foreign-run event references
remain unavailable; nearby events do not become causes.

An empty ledger or a vacant office is distinct from records that were never
saved. Disabled features remain absent. Household membership is not automatically
biological kinship: founding co-residents are labelled accordingly. A blocked
homecoming records the refusal and its exact construction source; a later return
keeps its own event. Settlement debts survive changes of officeholder and are not
presented as a leader's personal debts.

Nutrition and project progress use fractions. Grain uses person-years of food;
construction labor uses person-years of labor, materials use material units, and
tribute and other payments use wealth units. Counts and zero values remain
visible. Facts keep their declared units; source buttons never infer quantities
or causal strength.

## Read-only command and API

Use actual IDs returned by the library in place of `saved-job-id` and `123`:

```sh
uv run --no-sync python scripts/workshop.py library
uv run --no-sync python scripts/workshop.py life saved-job-id
uv run --no-sync python scripts/workshop.py life saved-job-id --year 0
uv run --no-sync python scripts/workshop.py why saved-job-id 123
```

`life` sends a GET to `/api/workshop/jobs/{id}/life?year={year}`. Omitting the
year requests the latest saved census. The response contains `available`,
`requested_year`, `recorded_year`, `years`, `latest_year`, and either an honest
unavailable message or a map with `life`. Each section contains named records,
dated facts with units, optional leadership claims, and exact event references.
The catalog advertises `capabilities.life`; older servers do not acquire life
controls merely because they support ecology or community traditions.

## Browser verification

The checked-in verifier uses the already cached Playwright environment. It
installs nothing. This command tests explicit synthetic records while intercepting
every request; it never reads or controls a live world:

```sh
python scripts/verify_life_ui.py --fixture --out reports/life-verification/ui-fixtures
```

After a new study is complete, this separate mode reads that specified saved job
without launching, keeping or resuming it:

```sh
python scripts/verify_life_ui.py --job saved-job-id --legacy-job old-job-id --out reports/life-verification/saved-browser
```

Use `--require-all` only when actual saved censuses are expected to contain all
five kinds of records. The verifier reports absent features instead of inventing
events. It saves JSON evidence and desktop/mobile screenshots, checks exact Why
navigation, and guards durable mutation requests. Choose a new output directory
to preserve previous evidence. The synthetic fixture additionally checks stale
responses, literal markup, year zero, independent gates and restored focus.
