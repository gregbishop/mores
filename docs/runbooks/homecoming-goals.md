# Trying to get home

Displaced households can retain the intention to return home. They wait for a safe,
reachable home, obey the existing bounded restriction for funded public work, and
can settle elsewhere after prolonged exile. Death and partial return remain separate
outcomes. The reader follows actual choices and their recorded sources.

Open [Stories](http://127.0.0.1:8766/stories.html), choose **Trying to
get home**, and select a household's story. Its timeline follows recorded choices
and keeps returned, settled and deceased members separate. **Why it happened** opens
the exact event evidence. The story address can be bookmarked and reopened.

For census details in the Workshop, open **Saved work → Runs → Trying to get home
→ People & obligations → Trying to get home**. No model or film rendering is needed.
Settlement Markdown uses the macOS or Linux export described below.

## Settings and compatibility

- `life.homecoming_enabled`: default false in historical/explicit configurations;
  enabled in new Workshop drafts. Requires personal lives and households.
- `life.homecoming_wait_years`: default 2 years before a feasible goal-driven return.
- `life.homecoming_patience`: default 40 years before accepting a safe host when
  home remains unavailable. This is a starting calibration, not a realism claim.
- Food, occupancy, conquest, travel and funded-work rules still apply. An unsafe
  host can trigger further refuge rather than holding people in danger.
- Children enter their mother's actual displaced household goal. Only recorded
  movements count as returns. Returned members retain that outcome if later
  displaced again; the later displacement can have its own goal.
- An enabled branch adopts only identifiable recorded displacement; it never
  rewrites an earlier year. Disabled historical configurations retain prior behavior.
- A census holds at most 64 decisions per goal and eight closed goals per household;
  active goals and the full canonical event journal are retained. Story selection
  keeps distinct waiting reasons and the intention within its existing bounded cap.
- “Ordinary rule” comparisons evaluate the old return rule under the same observed
  conditions. They are not a claim about a whole alternate future. Paired runs are
  needed to compare divergent histories.

## Reproduce the bounded study

From the Mores directory, using its locked existing environment:

```sh
uv run --no-sync python scripts/verify_homecoming_study.py --out reports/homecoming-study-new
```

The editable input is `config/scenarios/homecoming-goals.toml`. Default scope is
three seeds, with and without goals, 100 years each, capped at 180 seconds. Each case
saves its config, journal, atomic checkpoint bundle, balance/source checks and
next-year resume comparison. Use the same command with `--resume` after a budget
pause; it refuses changed inputs or implementation. Reports are controlled stress
studies, with no injected events. They are not published Workshop history until Keep
has replayed and verified them.

The preserved short-patience study produced no goal-driven returns. With 40 years,
the three seeds produced returning, settling, still-active and unresolved-death
outcomes. Seed 8 returned 14 members in year 75 after flight in year 52. Ten members
died without resolving that goal. Paired ordinary runs returned more people overall;
this increment proves persistent, consequential intentions, not improved survival.

## Run a new saved example

Open the [Mores Workshop](http://127.0.0.1:8766) to read saved worlds.
Start the server with `uv run mores serve --paused --port 8766`; use that port
in your browser and the Workshop CLI. The CLI defaults to port 8766.

With the local Workshop running and its history database configured:

```sh
uv run python scripts/prepare_homecoming.py
uv run python scripts/workshop.py autopilot-start --spec config/autopilot-homecoming.json
```

Preparation refuses to overwrite an existing setup. Edit the saved setup or select
a new `--out config/worlds/<name>.toml` and update the JSON's `config_id`. The editable
JSON caps execution at eight minutes and saved data at 256 MiB. The normal Autopilot
pipeline simulates, replays into the database, verifies, keeps and selects stories.
It survives the submitting command ending. Read progress using the returned ID:

```sh
uv run python scripts/workshop.py autopilot <id>
uv run python scripts/workshop.py autopilot-report <id>
```

To re-edit a completed report after selection changes, preserving prior versions:

```sh
uv run python scripts/refresh_story_report.py --job <id>
```

## Verification and Markdown

From the Mores source directory:

```sh
uv sync --locked
uv run pytest
node --test tests/*.mjs
```

Database tests skip unless `MORES_TEST_DATABASE_URL` points to a disposable test
database. The dev dependencies include the library used by fake-voice tests;
no speech model is needed. Obsolete tests for removed film experiments have been
retired; no test exclusions are needed.

For a saved run, the optional Playwright check reads existing history, checks
layout and confirms that opening history preserves the working draft:

```sh
python scripts/verify_life_ui.py --job <id> --out reports/homecoming-browser
uv run mores render --run-id <run-id> --out renders/homecoming
```

Rendering exports saved facts without a model. Atomic replacement of existing
Markdown output supports macOS and Linux with native atomic directory exchange.
Unsupported filesystems fail without replacing the verified output.
Back up your database and generated-data folders
separately from source; a source checkout contains neither.
