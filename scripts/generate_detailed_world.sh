#!/bin/sh
# Generate real geography in the existing pinned, network-isolated container.
# Edit these values together; use new destinations for a different world.
set -eu
cd "$(dirname "$0")/.."
world_output=worlds/worldengine-seed-17-detailed
world_config=config/worldengine-detailed.toml
world_seed=17
world_side=1024
world_plates=10
world_km_per_cell=1.25

if [ ! -f "$world_output/world.npz" ]; then
    uv run --no-sync mores world generate --out "$world_output" \
        --seed "$world_seed" --width "$world_side" --height "$world_side" \
        --plates "$world_plates" --km-per-cell "$world_km_per_cell"
fi
uv run --no-sync mores world inspect "$world_output/world.npz"
if [ ! -f "$world_config" ]; then
    uv run --no-sync mores world configure --world "$world_output/world.npz" \
        --config config/worldengine.toml --out "$world_config"
fi
uv run --no-sync mores config --config "$world_config"
