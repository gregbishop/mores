# Regional weather

Use `config/worldengine.toml` for a new run on the saved WorldEngine world.
Regional weather is enabled there. To generate a different world with the same
weather settings, use it as the `mores world configure --config` template.

```sh
uv run mores run --config config/worldengine.toml --years 100 --checkpoint checkpoints/regional-year-100.mores --snapshot worlds/regional-year-100.json
uv run mores continue --checkpoint checkpoints/regional-year-100.mores --years 100 --out checkpoints/regional-year-200.mores
```

Use new explicit output names. To add regional weather to an existing saved
elevation or WorldEngine run, the hand-editable change file starts a continuation
with new weather conditions while preserving the original world:

```sh
uv run mores continue --checkpoint checkpoints/worldengine-seed-17-year-75.mores --changes config/continuations/regional-weather.toml --years 25 --out checkpoints/worldengine-regional-year-100.mores
```

Old configs without `regional` retain their earlier weather model. A condition
change resets weather episode tracking so old global droughts do not turn into
invented local histories. Exact resumes retain ongoing local droughts and floods.

## What changes in the world

Each annual tick samples four seasons. WorldEngine supplies the baseline climate;
seeded moving patterns make nearby places tend to share weather while distant
places can have different years. The regional seed never consumes the population
random stream. Imported temperature already includes elevation cooling; it is
not cooled a second time. Plain elevation worlds derive temperature from latitude
and elevation, and precipitation from their moisture map.

The model includes coastal moderation, seasonal snow and local melt, river water
availability, soil permeability in runoff, and heat/cold/dryness stress. Food
capacity means the number of people the land supports; Mores has no separate
food inventory. This capacity changes births, crowding mortality and migrants'
destination preferences. Founders score candidate sites by current local capacity.

Drought onset and recovery are tracked per settlement. River floods kill the
configured share once at each crossing; setting losses to zero preserves the
weather record. Normal seasonal thaw is part of the expected local runoff, so
spring does not automatically count as a new flood every year.

## Controls

All controls are in `[weather]` in the TOML:

| Control | Meaning |
| --- | --- |
| `enabled` | Enable weather effects; required for regional mode. |
| `regional` | Use local seasons; defaults false for historical replay. |
| `regional_variability` | Blend shared and local wet/dry patterns, from 0 to 1. |
| `seasonal_amplitude` | Seasonal temperature/rain index swing, from 0 to 1. |
| `spatial_scale` | Weather pattern size as a fraction of the longest world side, greater than 0 and at most 1. |
| `period_years` | Dominant multi-year weather cycle; at least 2. |
| `amplitude` | Strength of annual weather variation and capacity effects. |
| `drought_threshold` | Local water-balance index at which drought begins. |
| `flood_threshold` | Excess-runoff index at which a river settlement floods. |
| `flood_losses` | Share of a flooded settlement's people killed at onset. |

## Saved evidence and film inputs

Snapshots include a `weather` object per settlement and the model identifier in
`world.weather`. Frames also include weather events. The annual record contains
temperature, precipitation, moisture, water balance, flood potential and capacity;
each of its four seasons includes temperature, rain, snow, melt and moisture.

Season names follow the northern calendar. Southern conditions have the reversed
seasonal forcing: the record named `summer` is the southern cold season. This
keeps the four time slots aligned across the world.

Narrative drought/flood events carry the settlement, region and full seasonal
record. They use the existing history queries and story selection boundaries.
Floods additionally retain the details in their structural settlement event.
The film pipeline can read this evidence; its renderer is maintained separately.

These are relative simulation indices, **not Celsius or measured rainfall**.
Native WorldEngine precipitation is mapped from [-1, 1] to [0, 1]; temperature
is bounded to [0, 1], and imported humidity uses the terrain's normalized scale.
Drought/flood scores are bounded to [-1, 1], capacity to [0.4, 1.6]. Weather is
a stylized model, not a calibrated atmospheric forecast. Snow uses a repeating
seasonal reservoir, not persistent glaciers or routed upstream catchment flow.

## Reproduce verification

The runnable artifact below simulates a bounded world, saves a midpoint, resumes
it alongside uninterrupted execution, compares every later event and narrative,
then compares the complete final checkpoint. It refuses an existing destination.

```sh
uv run python scripts/verify_regional_weather.py --config config/worldengine.toml --years 200 --split-at 100 --out worlds/worldengine-seed-17/regional-weather
```

It writes midpoint/final checkpoints, the final snapshot, `weather-events.json`,
`verification.json`, and a readable `weather-summary.md`. Choose another output
directory to repeat it. Offline source-bundle continuation is covered by tests.

```sh
uv run pytest tests/test_regional_weather.py tests/test_regional_weather_model.py tests/test_regional_weather_narrative.py tests/test_weather.py tests/test_checkpoint.py
uv run python scripts/test_suite.py --database -rs --tb=short
```

The ordinary `uv run pytest` disables database tests when its test database URL
is absent. The guarded runner enables them against the disposable database,
refusing concurrent use. Production history is never used by destructive tests.
