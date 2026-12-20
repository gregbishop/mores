# Experimental scene pipeline

The simulation, history viewer and story reader work without this pipeline.
Film tools are optional local experiments. No model weights, completed films or
historical scene folders are bundled with the source.

## Inputs and retained tools

A scene uses a `film.json` manifest, a `storyboard.json`, and local cast, prop and
set references. Scene references keep character and location identity consistent
across shots. Paths in a film manifest refer to files in that scene's own folder.

The retained scripts cover these stages:

| Stage | Script |
| --- | --- |
| Build a storyboard | `scripts/storyboard.py` |
| Select character and set references | `mores/scenecast.py` |
| Generate reference-based stills | `scripts/kontext_keyframes.py` |
| Review and reroll keyframes | `scripts/qc_keyframes.py` |
| Generate local motion | `scripts/ltx_clips.py` |
| Generate scene dialogue | `scripts/voice_scene.py` |
| Apply local lip dubbing | `scripts/lipdub_scene.py` |
| Assemble media | `scripts/assemble_documentary.py` |

Use each script's `--help` for its input contract. Optional tools include FFmpeg,
Kokoro, MFLUX and LTX; these are not installed by the default `uv sync`. MLX tools
require Apple silicon. The old remote Windows lip-sync helper and shared-service
session/restart scripts have been retired from the source.

## Configure local paths

For the batch Kontext script, set `MORES_MFLUX_EXECUTABLE` to an installed
`mflux-generate-kontext` command, or make that command available on `PATH`.
For graph builders, set `MORES_COMFYUI_ROOT` to the ComfyUI installation directory.
The builders write graphs and copy inputs into that directory; they do not queue
renders. See [workflows](../../workflows/README.md).

The optional [native ComfyUI integration](../../integrations/comfyui/mores-native-film/readme.md)
has its own environment variables for installed tools and model locations. It
runs jobs offline and retains per-attempt evidence and resource samples.

Model-fetch scripts under `scripts/models/` are explicit manual operations and
verify pinned artifacts. `fetch-flux-kontext.sh` accepts `MORES_HF_EXECUTABLE` and
`MORES_MFLUX_PYTHON` for the local Hugging Face CLI and Python environment.
Models and external tools have licenses separate from Mores' MIT license.

## Review and test

Retain failed attempts and review actual stills, motion and sound before selecting
media for a film. A successful command is only a technical result. Generated
files belong under ignored `renders/` or another local output directory.

```sh
uv run pytest tests/test_scenecast.py tests/test_fight_reference_geometry.py tests/test_fight_comfy_mlx_node.py
```

Tests use synthetic inputs and need no models. The ordinary `uv run pytest`
command includes these checks without depending on any historical film files.
