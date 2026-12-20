# Generated physical worlds

WorldEngine creates the initial geography once. Mores then simulates societies
on that saved world. Weather and trade use its imported terrain; world snapshots
and persisted region records expose geography to story and film consumers.

## Build and generate

From Mores, with the existing local Docker engine available:

```sh
uv run mores world build
uv run mores world generate --out worlds/my-world --seed 42 --width 128 --height 128 --plates 10 --km-per-cell 10
uv run mores world inspect worlds/my-world/world.npz
uv run mores world configure --world worlds/my-world/world.npz --config config/mores.toml --out config/my-world.toml
uv run mores run --config config/my-world.toml --years 50 --checkpoint checkpoints/my-world.mores --snapshot worlds/my-world/year-50.json
```

`build` downloads the pinned source and build dependencies into a container.
`generate` uses the installed image with networking disabled, no published ports,
two CPUs, a 2 GiB memory limit and only the output directory writable. No model
weights or model service are involved. Mores' Python environment is unchanged.

Choose a new output directory for every world and a new config destination.
Existing outputs are refused. `configure` copies the supplied TOML with a new
terrain section; the trait schema and simulation settings remain editable.
The generation seed describes geography; the run seed controls societies and
can intentionally differ. The ordinary default config keeps its current terrain.

For the detailed workshop world, `sh scripts/generate_detailed_world.sh` runs
this same pipeline with a 1024×1024 grid and new destinations. The editable
workflow retains completed output on a retry. It uses the existing pinned image;
there is no additional generator installation. See
[the workshop runbook](world-workshop.md) for the map and simulation controls.

The generated directory contains:

- `world.world`: the original WorldEngine protobuf world.
- `world.npz`: numeric layers and a versioned JSON manifest, readable without
  WorldEngine. Mores checks its SHA-256 against the run's terrain configuration.
- `manifest.json`: a readable copy of the world metadata and bundle checksum.

All upstream layers are retained, including original biome names, relative
elevation, ocean and lake masks, river flow, temperature, precipitation, humidity,
plates, permeability, irrigation and ice where generated. A lake mask remains
present even when a particular world contains no lakes.

WorldEngine's raw river array can contain signed precipitation accumulations.
These original values are preserved. River classification uses positive entries,
matching the pinned generator's renderer; negative lake values remain invalid.

## Scale and climate

`km_per_cell` declares a cartesian map scale. A 128 by 128 world at 10 km per
cell spans 1,280 km each way. Mores still uses its configured world coordinates;
divide the physical span by `world.width` or `world.height` to convert those
coordinates. This is not a geodetic projection or a physical climate calibration.

WorldEngine's height, temperature and precipitation are relative indices, not
metres, degrees Celsius or millimetres. Their raw values and thresholds are
preserved. Mores normalizes height and land humidity for its existing algorithms,
uses imported rivers directly, and excludes oceans and lakes from settlement
placement. Biomes map into the existing coarse terrain kinds while original
biome names remain available in region details and snapshots.

The ready `config/worldengine.toml` enables regional weather: four seasonal
samples use the imported temperature, precipitation, humidity and river locations.
Nearby places share moving wet/dry patterns, coasts soften temperature swings,
and snowmelt contributes to excess runoff. Local droughts, heat and cold change
food capacity; this feeds births, crowding mortality, migration and founding.
See [the regional weather runbook](regional-weather.md) for controls and evidence.

## Resume and verify

```sh
uv run mores continue --checkpoint checkpoints/my-world.mores --years 25 --out checkpoints/my-world-year-75.mores
uv run python scripts/verify_worldengine.py --checkpoint checkpoints/my-world-year-75.mores --out worlds/my-world/verification.json
```

Checkpoints embed both the adapted terrain and original numeric layers. They can
resume without the source bundle, and continuation refuses a different world
identity. The verification script additionally needs the original bundle to
compare the saved checkpoint against an uninterrupted run from its beginning.
It verifies populations, settlements, variants, geography, random state and the
world snapshot, then saves a report without overwriting an earlier one.

For history logging, add the usual `--log --keep` to the initial run. Existing
database continuation commands retain the same geography. The history sink
persists the embedded field even when the source bundle is unavailable.

## Film and story data

`snapshot.world.terrain` identifies the world by checksum and carries scale,
biome names, generator provenance and native units. Each settlement includes a
`geography` object with its region, original biome and climate indices.
With regional weather enabled it also includes `weather`: annual relative
temperature, precipitation, available moisture, local drought/flood indices,
capacity multiplier and four seasonal records. Weather events retain these
facts and the affected settlement/region in narrative history; structural flood
records retain the same details. Ordinary snapshot reads do not advance weather.

The existing `region.detail` JSON stores the world checksum, grid footprint,
original biome names and mean temperature/precipitation indices. Consumers can
read those alongside the normal `settlement_region` relation. The other film
session owns how those facts become scene descriptions and imagery.

## Regression checks

```sh
uv run pytest
uv run python scripts/test_suite.py --database tests/test_worldengine_database.py tests/test_terrain.py tests/test_history.py tests/test_continuation.py
```

The database runner checks the disposable database name and takes its test lock
before running tests. A busy test database is a reason to retry later, never to
remove the lock or run destructive fixtures against the history database.
