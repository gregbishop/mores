# Workshop operations

The World workshop lets you prepare geography, save its conditions and run
history without keeping a browser open. Open the workshop using the address in
the [workshop runbook](runbooks/world-workshop.md).

**Simulation viewer** opens a separate simulation. It does not follow the
workshop's draft or saved run. Use the workshop's run controls and result map
for the world you are building here.

**Living landscape** settings add simulated plants, wildlife, pollinators,
fish, crops, livestock and food stores. Living map layers show their stated
units; future climate previews keep land use at its starting year. **Inspect
living landscape** on a run result, or **Living landscape** in Saved work,
opens a separate map of recorded years and settlement food details while
preserving the draft. **Why it happened** beneath history events and Autopilot
source events opens recorded mechanisms, people, places and exact linked records.
See the [living-world guide](runbooks/living-world.md) for the units, evidence
limits and browser verification workflow.

New templates also enable **Settlement responses** and **Regional species and
crop threats**. The same historical landscape view shows saved response choices,
food transfers and their costs, named species and crop losses. Rationing keeps
unmet nutritional need visible. Shortage-related conflict explanations identify
the recorded instigator and follow only exact saved shortage links. Older worlds
retain their original settings and show only the evidence they actually saved.

**People & obligations** adds a separate saved-census reader for named households,
homecomings, grain aid and debt, leadership claims, shared projects and occupation.
New drafts enable these rules; loading older conditions preserves their original
settings. Exact-source buttons open recorded evidence while the working draft
stays intact. See the [people and obligations guide](runbooks/people-and-obligations.md)
for settings, units, compatibility and the read-only CLI workflow.

**Relationships & memories** within that reader shows named friends, rivals,
partners and the events they remember. The **Relationships** settings control
their formation, fading and influence on real decisions. See the
[personal relationships guide](runbooks/personal-relationships.md) for the saved
study workflow and the distinction between personal blame and recorded fact.

## Autopilot: a world through to its stories

Set the people, culture and regional climate rules in the sidebar, then choose
**Let Autopilot take it from here**. Name the history, set its duration and choose
new geography or the currently selected saved world. New geography defaults to
1,024 × 1,024 cells. The plan retains the complete loaded settings, including
traits and controls outside the sidebar.

**Start Autopilot** saves the plan and runs geography → simulation → verified
history → story report in the background. It uses the local generator and history
database; selecting stories does not require a model. The browser can close while
it works. A single Autopilot runs at a time, and manual launch controls pause while
it owns the workflow. Draft editing and map previews remain available.

The default limits are eight hours and four GiB of saved data. These are totals
across the complete Autopilot, including retries, rather than fresh allowances on
each Resume. Saved data includes its file sizes and database column values.
Database measurements are sampled every ten seconds, so work between samples
and the checkpoint needed to pause may exceed the data limit. Database row
overhead, indexes, backups and filesystem metadata need additional space. Reaching
a limit pauses work at a safe saved boundary.
Time is checked between annual steps and stage operations. A step or checkpoint
already being written finishes before pausing, so the final elapsed time can
exceed the chosen limit; these controls are cooperative limits, not hard quotas.
**Pause & save** requests the same orderly pause. Wait for **Paused**
before treating that request as complete.

Use the **Autopilot** button or its progress banner to return. **Saved Autopilot
runs** lists earlier plans, and **Refresh** picks up changes from another session.
The page address retains the selected plan, so a bookmark or reload restores its
progress. **Resume Autopilot** uses the original conditions and saved stages. Its
total time and saved-data limits can be increased in the Resume form. A machine
interruption may require restarting an unfinished geography attempt; completed
geography and recorded history are reused.

When complete, **Read story report** shows measured population, settlement and
cultural changes, followed by ranked connected story candidates. Each candidate
has its year range, selection reasons, film-preparation status and **Read the
source events** with exact run/event references. Quiet histories may produce no
candidate; the report states that without inventing drama. Story selection has
an editable maximum of 1–20 candidates and a 1–200-year window.

**Download report** saves the same factual report as Markdown. **Open world &
history** opens the owned simulation in the workshop. A candidate marked ready
for film preparation still needs the named preparation stages; Autopilot does
not generate a script, voice track or movie.

## Create geography

1. Choose **Create new geography** under **Starting geography**.
2. Give the world a name, choose its geography seed and detail, and adjust scale
   or tectonic plates if needed. The displayed span describes the chosen scale.
3. Choose **Create geography**. Progress remains available through the banner
   while you work elsewhere or close the browser.
4. When it is ready, choose **Use this world** to open its map and prepare its
   people and climate. Generation does not start a society automatically.

Geography uses the installed, pinned local WorldEngine Docker image. This
operation does not pull an image, download model weights or contact a model
service. A missing image is reported as a setup error; the existing
[WorldEngine runbook](runbooks/worldengine.md) covers installing the generator.

A retry creates a new generation and keeps the failed attempt's partial output.
Existing worlds and their histories remain available in **Saved work**.

## Save and reopen conditions

Edit the sidebar, then choose **Save settings** to create a complete TOML file.
The download is useful for hand editing and command workflows. The original
saved file is preserved.

Open **Saved work**, select **Settings**, and search for the configuration you
want. **Load settings** restores its geography and editable controls. It also
retains the original trait definitions and other settings that have no sidebar
control. Later preview, save and new-run actions keep that source configuration
while applying your edits.

**Saved work** also lists runs and geography. Search covers the full returned
library; **Show more** reveals additional matches. **Refresh** picks up work
created by another local session. If the source geography has been removed,
loading its settings reports that the geography is unavailable.

## Start, stop and resume a run

**Start new run** begins at year 0 using the current draft. It creates its own
saved settings and output directory. The worker runs independently of the
browser, and the workshop shows its progress when reopened.

To pause a running history:

1. Open it through **Saved work → Runs → View run**.
2. Choose **Stop & save**. The status changes to **Stopping** while the worker
   writes a checkpoint.
3. Wait for **Paused** before treating the stop as complete.

**Resume run** continues the same job from its saved state toward its existing
target year. It does not use unrelated changes in the sidebar. An interrupted
or failed job can offer Resume when a usable checkpoint is available. A closed
browser does not stop a worker; a stopped process or machine interruption can.

The UI shows only actions supported by the selected job. Error messages stay
beside the action so you can retry after resolving the cause. The saved run's
checkpoint carries its world data, allowing run controls to continue using that
state even when the original map bundle is unavailable.

## Continue a history into a new chapter

Open a saved run and choose **Continue history**. Enter the number of
**Additional years**, optionally name the new chapter, and choose
**Continue from saved year**.

Continuation uses the parent's checkpoint and conditions. It creates a child
run and preserves the earlier run. For example, continuing year 125 for another
25 years gives the child an absolute target of year 150. The duration control
accepts up to 5,000 additional years, within the total supported history limit.

Sidebar edits belong to new runs. To inspect a saved result's conditions and
people, use **Open this run’s settings & map**. The result map uses that run's
dimensions and saved year; the ordinary climate preview does not advance its
population.

## Keep history for stories

After a run completes, choose **Keep for stories** in its run panel. This records
the deterministic history in Mores' history database and verifies the replay
against the saved world before marking it **Kept**. No language model is needed
for this operation.

The recording continues in the background. If it is interrupted or fails,
**Retry keeping history** resumes the owned history record; retrying does not
create a separate duplicate history. A verified run remains associated with
the same kept database run.

Choose **Read history** after verification to browse factual events. Use event
type and **Search loaded events** to narrow the currently loaded record.
**Load earlier events** reaches older pages, and the count states how much of
the history is loaded. Event references remain attached to their source record.

The saved snapshot, checkpoint, yearly events and story events remain available
as downloads in the run panel. Keeping history prepares it for later story and
film work; it does not generate a movie.

## Operation reference

The browser calls the same local operations listed here. Capability metadata
keeps newer controls hidden when opening an older running server.

| Operation | Local API |
| --- | --- |
| List saved runs, settings and geography | `GET /api/workshop/library` |
| Load complete saved settings | `GET /api/workshop/configs/{id}/settings` |
| Preview draft climate | `POST /api/workshop/preview` |
| Save complete settings | `POST /api/workshop/save` |
| Start a new history | `POST /api/workshop/run` |
| Check a run | `GET /api/workshop/jobs/{id}` |
| Stop with a checkpoint | `POST /api/workshop/jobs/{id}/stop` |
| Resume the same job | `POST /api/workshop/jobs/{id}/resume` |
| Create a continued child | `POST /api/workshop/jobs/{id}/continue` |
| Generate geography | `POST /api/workshop/generate` |
| List/check geography jobs | `GET /api/workshop/generations`, `GET /api/workshop/generations/{id}` |
| Keep verified story history | `POST /api/workshop/jobs/{id}/keep` |
| Check history recording | `GET /api/workshop/jobs/{id}/history-status` |
| Read verified event pages | `GET /api/workshop/jobs/{id}/history?offset=0&limit=100` |
| Start / list Autopilot plans | `POST /api/workshop/autopilot`, `GET /api/workshop/autopilot` |
| Read Autopilot progress | `GET /api/workshop/autopilot/{id}` |
| Pause / resume Autopilot | `POST /api/workshop/autopilot/{id}/pause`, `POST /api/workshop/autopilot/{id}/resume` |
| Read / download a story report | `GET /api/workshop/autopilot/{id}/report`, `GET /api/workshop/autopilot/{id}/report.md` |

Loaded drafts carry `config_id` through preview, save and new-run requests so
the complete source settings survive. A continuation request carries only its
additional years and optional name; the parent's saved configuration remains
authoritative.

## Command workflow

Run the standard-library helper from the project directory. It uses
the running Workshop application and prints JSON; generation, simulation and
history recording continue after the command returns. `--help` lists commands.
For another local Workshop instance, put `--url` before the command. Remote
addresses, credentials in URLs and redirects are rejected. Requests bypass
shell proxy settings.

For Autopilot, edit `config/autopilot-example.json` into a new named input file
with the desired world rules, geography, duration, limits and story-selection
settings. Start it with that explicit file:

```sh
uv run python scripts/workshop.py autopilot-start --spec config/autopilot-example.json
uv run python scripts/workshop.py autopilots
uv run python scripts/workshop.py autopilot autopilot-id
```

The application saves the frozen `plan.json` and complete `config.toml` under
`reports/autopilot/{id}/`. Edit the input specification for a future run; do not
change frozen rules midway through the saved history. Use the returned Autopilot
ID for orderly pause, Resume and the JSON report:

```sh
uv run python scripts/workshop.py autopilot-pause autopilot-id
uv run python scripts/workshop.py autopilot-resume autopilot-id --max-minutes 600 --max-storage-mb 8192
uv run python scripts/workshop.py autopilot-report autopilot-id
```

Resume permits increased total limits. It preserves the elapsed usage, geography,
simulation and history ownership already recorded by the same plan.

Read the library, then inspect a saved setup using its returned ID:

```sh
python3 scripts/workshop.py library
python3 scripts/workshop.py settings saved-setup-id
```

Create geography and check the returned generation ID until its status is
complete. The completed record supplies the world ID for a simulation:

```sh
python3 scripts/workshop.py generate --name "Northern coast" --seed 17 --size 1024 --plates 10 --scale 10
python3 scripts/workshop.py generation generation-id
```

Start a 100-year study with that world ID. Add `--config-id saved-setup-id` to
retain the complete conditions of an existing setup. Repeated `--setting`
arguments accept the same editable settings as the sidebar, with JSON values:

```sh
python3 scripts/workshop.py run --world world-id/world.npz --name "Northern coast study" --years 100 --setting weather.regional=true --setting weather.amplitude=0.4
python3 scripts/workshop.py job run-id
```

Use the run ID returned by `run`. Stop saves the current year; wait for
`paused` before resuming. A continuation creates a new run ID and retains the
completed parent's people and conditions:

```sh
python3 scripts/workshop.py stop run-id
python3 scripts/workshop.py job run-id
python3 scripts/workshop.py resume run-id
python3 scripts/workshop.py continue completed-run-id --years 100 --name "The second age"
```

Keep a completed run for story work, then read its verified facts. Polling the
status is safe; repeating `keep` after an interruption resumes the same record.
`history` returns `next_offset` when earlier events remain:

```sh
python3 scripts/workshop.py keep completed-run-id
python3 scripts/workshop.py history-status completed-run-id
python3 scripts/workshop.py history completed-run-id
python3 scripts/workshop.py history completed-run-id --offset 100 --limit 100
```
