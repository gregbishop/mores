# Home, food and connections

Displaced households can weigh three intentions: returning home, adequate food,
and being near real family or recorded positive personal ties. They can wait,
return, or accept a safe new home after the existing patience period. **Stories**
shows the alternatives and the cost of a recorded choice. **Why it happened**,
the household census, and native settlement Markdown retain the same evidence.

Open [Mores Stories](http://127.0.0.1:8766/stories.html). The saved
example for this increment is **Home or a new life**. Existing saved worlds retain
their recorded rules. New Workshop drafts enable competing goals.

## Editable priorities

- `life.competing_goals_enabled`: default false in explicit and historical configs;
  requires personal lives, households, and persistent homecoming goals. Turning
  it on for an existing checkpoint starts now and preserves the earlier history.
- `life.goal_home_weight`: default 0.35, grows up to twice that value over the
  existing homecoming patience period.
- `life.goal_food_weight`: default 2.0, multiplied by one plus the fraction of
  children in the travelling party. Adequacy above annual need adds no food score.
- `life.goal_connection_weight`: default 1.5. The comparison uses at most 64 actual
  directed connections to living people outside the party. Parent/child links have
  strength 1; positive recorded relationship scores supply other connections.
  Co-residence does not create kinship. Several links may refer to one person.
- All three base weights are finite values from 0 to 5. They are model preferences,
  not measured motives, responsibility percentages, or survival predictions.

Food adequacy is the latest annual food-support ratio times the population fed in
that calculation, divided by population after arrival. Missing ecology produces an
explicitly unknown estimate and a neutral food score. This conservative comparison
does not forecast a new harvest or promise food; actual movements use the existing
conserved grain, livestock and wealth transfer. Existing travel, occupancy,
occupation, recovery, and bounded funded-work restrictions still apply. Waiting at
an unsafe host leaves emergency refuge available.

The `tradeoff` event detail holds both alternatives, the observations, weights,
connections, preferred choice, actual choice and costs. Its same-state comparison
uses the homecoming timer before a funded-work release check; it is not a whole
alternate history. When funded work actually prevents a preferred return, that
constraint is recorded separately. The older `ordinary` comparison still refers
to the ordinary household return timer. Repeated unchanged decisions do not add
events merely because observed contacts or estimates changed.

For recorded choices with both places available, observed food at both places and
no funded-work constraint, readers also explain whether food changed the preferred
place. They separately compare the extra food priority for children with the base
food priority, using the party size recorded in that decision. A strong food
advantage can accompany a preference already determined by home and connections;
the explanation distinguishes those cases. These comparisons hold the recorded
circumstances fixed and do not predict an alternative history or a survival benefit.
They are derived while reading and do not change saved decisions or simulation state.

## Reproduce a controlled comparison

From Mores, using its locked existing environment:

```sh
uv run --no-sync python scripts/verify_competing_goals_study.py --out reports/competing-study-new --seeds 8,11,12 --years 120 --max-seconds 300
```

The editable profile is `config/scenarios/competing-goals.toml`. Both arms have
persistent homecoming goals; only competing priorities differ. Each of the three
seeds runs for 120 years. The study checks annual resource balances, source links,
state validity and exact next-year checkpoint resumes. It saves each configuration,
journal, checkpoint and proof, with a five-minute budget. Resume the identical
command with `--resume` after a budget pause; changed inputs or implementation are
refused. These are controlled stress histories with no injected outcomes.

Each proof's `priority_effects` counts eligible recorded comparisons, preferences
changed by food and preferences changed by children's extra food priority. Its
`comparisons` list retains the exact event keys and years with the shared reader
explanations. These counts exclude unavailable alternatives, unobserved food and
funded-work constraints. Repeated unchanged decisions are not re-emitted, so the
counts describe recorded comparisons rather than every annual decision.

The September 16 calibration retained home weight 0.35 and food weight 2.0,
and raised connection weight from 0.8 to 1.5. At 0.8, six stress seeds and three
recovery cases did not change a choice. At 1.5, 120-year paired histories gave:

| Seed | Homecoming-only / competing population | Changed priority decisions | Starvation deaths, old / new |
| --- | --- | --- | --- |
| 8 | 405 / 405 | 0 | 31 / 31 |
| 11 | 416 / 464 | 4 | 0 / 0 |
| 12 | 401 / 400 | 6 | 35 / 34 |

These are small controlled samples, not evidence of a general survival benefit.
Natural changes in these cases were connection-driven; food-driven waits and
children tipping a decision are covered by focused behavior tests. Broader natural
food tradeoffs remain calibration work. An initial rejected study emitted extra
unchanged wait events, shifting other episode identifiers; unchanged decisions now
retain their event identity. The rejected evidence and later calibrations remain
saved separately in the dated Samantha audit.

The September 23 extension covered eight seeds (8 and 13–19), both modes and 120
years per history. Of 49 eligible recorded comparisons, food tipped one preference
and children's extra food priority tipped none. Seed 13 had a food-priority label
where connections already favored staying; seed 16 had an actual food-driven delay
at year 81, followed by return in year 82. The published **Food before home** example
uses seed 16 and the same model settings. Its ending records 19 returned and three
lost before resolution. These results still do not establish a survival benefit;
natural child-driven changes remain unobserved in this sample.

## Publish a separate saved example

With the local Workshop running and its history database configured:

```sh
uv run python scripts/prepare_homecoming.py --name 'Home or a new life' --seed 11 --years 120 --profile config/scenarios/competing-goals.toml --out config/worlds/competing-goals.toml
uv run python scripts/workshop.py autopilot-start --spec config/autopilot-competing-goals.json
```

Select an evaluated seed before preparing a new example. Preparation refuses to
overwrite a saved setup. The editable Autopilot specification caps execution at
eight minutes and storage at 256 MiB. It uses the existing saved geography, runs
the simulation, replays and verifies Keep, and saves its story report. It does not
call a model or generate media. Follow the returned ID using `autopilot <id>` and
`autopilot-report <id>` through the same controller.

## Verification and recovery

Use the available full native suite and Node checks in the
[homecoming runbook](homecoming-goals.md). The cached Playwright environment runs
`scripts/verify_competing_goals_ui.py --fixture --out <directory>` for synthetic
panels or `--world <saved-id> --out <directory>` for the actual HTTPS destination.
It verifies desktop/mobile layout, exact event/run references in Why, and reopening
the saved bookmark. It blocks non-read browser requests.

Export saved facts using `uv run mores render --run-id <id>
--out renders/<new-name>`. Back up the history database and generated-data folders
separately from source.
