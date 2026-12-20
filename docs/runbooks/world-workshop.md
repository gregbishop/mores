# World workshop

The workshop is Mores' world setup screen: choose saved geography, inspect its
global map, adjust conditions and run a bounded history in the background.
With Mores running locally, open [Mores](http://127.0.0.1:8766). **Stories** in the top
bar opens the [saved story reader](http://127.0.0.1:8766/stories.html)
in another tab, preserving the Workshop draft. Choose a completed world, search by
recorded person/place/event, and follow a story's chronological turning points.
Homecoming outcomes separate actual returns, settling elsewhere and deaths;
unfinished goals remain unresolved. **Why it happened** opens the existing exact
event explanation, and each story has a bookmarkable address. The same reader is
linked from completed Autopilot reports. Reading does not start or continue a run.

Open **World workshop** from the viewer, or open `world.html` at the same Mores
address. The viewer's existing world has its own playback controls. See
[workshop operations](../workshop-operations.md) for geography creation, the saved
work library, stopping/resuming, continued histories and keeping story records.
**Autopilot** combines geography generation, simulation, keeping history and
connected story selection in one saved background plan. See the
[Autopilot operation guide](../workshop-operations.md#autopilot-a-world-through-to-its-stories)
for limits, progress, pause/resume and the story report.

For named places, competing memories, civic factions, festivals, selective
breeding and returns to abandoned sites, see [Community & traditions](living-cultures.md).

Start the application using its existing local development contract:

```sh
uv run mores serve --config config/worldengine-detailed.toml --port 8766 --paused
```

`--paused` keeps the viewer at its initial year while you work on setup. It does
not pause a separately launched workshop run. Preparing maps and running workshop
histories require neither a language model nor a database. **Keep for stories**
records and verifies the saved history in the configured Mores database; that
operation requires the database and still does not use a language model.
Autopilot includes this recording stage and therefore requires the configured
database as well as the existing generator image when creating new geography.
Its saved-data budget counts owned file sizes and database column values. The
ten-second database sampling interval and final checkpoint may exceed the selected
threshold; database row overhead, indexes, backups and filesystem metadata are
outside that count.

The Workshop and simulation viewer share the same application and saved-work
directories; the viewer remains
a separate simulation, not the Workshop draft or selected saved run.

The detailed configuration selects the saved 1024×1024 WorldEngine geography.
The original 128×128 world remains in **Starting geography**, and its original
configuration is still `config/worldengine.toml`. Use the detailed generation
workflow below before launching the detailed configuration on a fresh checkout.

## Set up a world

1. Choose **Starting geography** from the saved WorldEngine worlds, or use
   **Create new geography** to generate another world in the background.
2. Use **Map layer** to inspect terrain, biomes, temperature, rainfall, moisture
   or food capacity. Drag to pan, scroll to zoom, or use the map's buttons.
3. Edit the grouped settings. They are a working draft until saved or used for a
   run. **Update preview** samples the draft's climate at the selected year;
   this does not advance a society or change a saved world.
4. **Save settings** creates a new complete TOML configuration and offers a
   download. Existing files are preserved. The source trait definitions and
   settings outside this screen remain in the configuration.
5. Set the run duration and choose **Start new run**. This begins at year 0 and
   continues when the browser closes. Its progress and saved result appear in
   the workshop. Use a saved run's **Continue history** action to extend that
   existing history instead.

The map is the saved numerical geography, with sampled weather over it. Climate
values are relative indices, not measured Celsius or rainfall. Preview settlements
show seeded starting locations. Completed results and saved paused-run snapshots
represent the evolved society at their stated year. See
[regional weather](regional-weather.md) for model details.

Enabled **Living landscape** adds real vegetation, animal feeding groups,
crops, pasture, livestock and food reserves on its own bounded ecological grid.
The map's living layers state their units and year. Climate previews retain
starting-year ecology; run-result maps use only the saved ecological snapshot.
**Living landscape** in Saved work and **Inspect living landscape** beneath a
run result open a separate recorded-year map without changing the draft.
**Why it happened** from history or Autopilot source events opens an exact
recorded explanation with people, places, mechanism measurements and evidence
limits. See [living landscape and explanations](living-world.md) for operations
and the read-only fresh-browser verifier.

New templates enable **Settlement responses** and **Regional species and crop
threats**. Their recorded food exchanges, costly decisions, species and harvest
losses appear in the living landscape view. Food pressure can contribute to war;
Why distinguishes the actual instigator from the outcome and links the saved
shortage only when explicitly recorded. These optional additions remain disabled
for earlier configurations that did not request them.

Terrain, biome boundaries, coastlines and rivers retain the source world's native
resolution. Weather previews have a separately declared sampling grid, up to
128×128; this keeps year and settings changes responsive without reducing the
geography. Zoom reveals actual source detail. A low-resolution saved world does
not gain additional geographic detail from zooming.

**Simulation viewer** opens the older, separate simulation screen. It does not
open the workshop's draft or completed run. Use **Open this run’s settings & map**
within the workshop to inspect its saved result.

## Saved work

Configurations go under `config/worlds/`. Each workshop run has a separate
directory under `worlds/workshop-runs/`, containing its complete configuration,
progress record, final snapshot, resumable checkpoint, annual events and narrative
events. These artifacts support inspection and later story work without requiring
the browser to remain open.

Open **Saved work** to search runs, complete settings and geography. Loading a
saved configuration preserves its trait definitions and other settings outside
the sidebar through later preview, save and new-run actions.

The UI accepts saved world identifiers and validated settings, not arbitrary
input/output paths. It runs one background simulation at a time and restricts
browser mutations to the local application origin.

Use **Open this run’s settings & map** to return to a completed run. Its map uses
the run's dimensions and final-year climate; it does not mix a newer draft with
older settlement positions. Downloads include its checkpoint, yearly events,
story events and final world snapshot.

Selecting a run updates the page address with its identity. Bookmark that address
to reopen the same run, saved settings and map. An unavailable linked run reports
the problem while leaving the starting draft and **Saved work** usable.

**Stop & save** pauses a run after its checkpoint is saved; **Resume run**
continues that same job. **Continue history** creates a child from saved state
without changing its parent. These actions use the saved run's conditions.

**Create new geography** uses the installed pinned WorldEngine image and keeps
its generation job running after the browser closes. Choose **Use this world**
when it finishes. The command workflow in
[the world generation runbook](worldengine.md) remains available for hand-edited
generation scripts; both workflows retain saved geography for the workshop.

Completed runs offer **Keep for stories**. Its progress becomes **Kept** only
after deterministic database history replay verifies against the saved world.
Retry resumes the same owned history record. **Read history** opens factual
event pages, with **Load earlier events** for older records.

## Generate detailed geography

```sh
sh scripts/generate_detailed_world.sh
```

This hand-editable workflow generates a new 1024×1024 world using the existing
pinned WorldEngine container and saves `config/worldengine-detailed.toml`. It
reuses completed artifacts on a retry and refuses to overwrite another world.
Use new output and configuration names when changing its generation parameters.
It needs the existing generator image from the world generation runbook.

The detailed world has 64 times as many terrain cells as the original, at
1.25 km per cell across the same declared 1,280 km span. Generating the same seed
at another resolution creates new geography; it does not enlarge the original
coastline or change existing histories.

## Browser verification

Verify the Stories reader with the existing cached Playwright environment:

```sh
python scripts/verify_stories_ui.py --fixture --out reports/stories-fixture
python scripts/verify_stories_ui.py --url http://127.0.0.1:8766/stories.html --out reports/stories-live
```

The fixture mode intercepts requests using local assets and synthetic histories.
The live mode reads the saved homecoming example, verifies its eight-event story,
14 actual returns and 10 unresolved deaths, checks exact sources, bookmarks,
search, desktop/mobile layout and preservation of a Workshop draft. Neither mode
starts, resumes or saves a history. The live Workshop check may generate an
ephemeral settings preview. Do not run it against a different selected story and
claim the homecoming example was verified.

The checked-in browser workflow uses a fresh browser, creates uniquely named
settings and a three-year run, checks downloads/reload, and saves desktop/mobile
screenshots under `reports/world-workshop/browser/`.

```sh
UV_OFFLINE=1 uvx --from playwright python scripts/verify_world_workshop.py --url http://localhost:8766/world.html --min-geography-side 1024 --out reports/world-map-quality/browser
```

This uses the existing cached Playwright tool and browser. It does not inspect
the owner's open tabs or install a browser/model as part of the workflow.
The check verifies native resolution, one geography download across climate
previews, a real background run, and desktop/zoomed/mobile screenshots at device
scale 2. Use `--world worldengine-seed-17/world.npz --min-geography-side 128`
to verify the original source instead.

The full workshop check creates its own detailed geography, saves and reopens
settings, stops a 300-year run at a checkpoint, resumes it, continues three years,
and keeps that child for timeline/reload/mobile checks. It requires the installed
generator image and configured database, and saves evidence under
`reports/workshop-completion/browser/`.

```sh
UV_OFFLINE=1 uvx --from playwright python scripts/verify_workshop_workflow.py --url http://localhost:8766/world.html
```

After an interruption, `--reuse-geography` reuses the report's generated world;
`--resume-child` resumes verification of its existing child without rerunning the
parent. `--final-check` checks direct run links and creates one further three-year
continuation from that verified child.

The Autopilot check creates a uniquely named geography and 80-year history,
pauses actual simulation progress, reloads and resumes the same plan, then verifies
the kept-history report, cited candidates, Markdown download and desktop/mobile
layout. It does not operate the owner's existing browser tabs. Generated data is
retained under the normal workshop destinations, and evidence is saved under
`reports/autopilot-verification/browser/`.

```sh
UV_OFFLINE=1 uvx --from playwright python scripts/verify_autopilot.py --url http://localhost:8766/world.html
```

Use `--autopilot saved-autopilot-id` after an interrupted verification to reuse
that plan. Add `--read-only` to verify an already completed report without starting
or resuming work. `--size 256` selects an explicitly smaller verification world;
the default check uses the same native 1,024-cell detail as the UI.

The separate recovery drill creates its own QA worlds, deliberately terminates
only its newly launched coordinator while generation continues, then verifies
reuse of that same generation attempt. A second plan exercises real storage and
time pauses and increased-budget Resume. Run it while no other Autopilot is active:

```sh
uv run python scripts/verify_autopilot_recovery.py
```

It tolerates a workshop reload while detached work continues. If the verifier
itself is interrupted after the time-limit test, `--finish` checks the saved
budget plan's completion without creating or resuming any world.

`scripts/verify_autopilot_evidence.py` reads completed plan IDs and checks their
actual checkpoint, verified kept database history, report citations and prior
artifact fingerprints. Its `--before` JSON is the explicit preservation baseline;
its default evidence location is `reports/autopilot-verification/destination.json`.
