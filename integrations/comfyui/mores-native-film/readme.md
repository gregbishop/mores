# Mores native film queue nodes

Experimental ComfyUI nodes for already installed MLX Kontext and LTX tools on
Apple silicon macOS. These are optional; the simulator does not depend on ComfyUI.
The extension downloads neither weights nor Python dependencies.

`MoresMLXKontext` generates a still from a reference image. Its local adapter
preserves the reference's proportions, adds grid-alignment padding and bounds
reference pixels by the output pixel budget. Attempts retain the conditioning
image and sizing record. `MoresMLXLTX` generates motion from a still, optionally
with an ending image and an untrimmed control video. `control_refine` adds the
installed LTX refinement stage and requires control video plus the pinned local
Union Control adapter.

## Local installation

Link this directory into your ComfyUI `custom_nodes` directory as
`mores-native-film`, then load the extension using your normal ComfyUI lifecycle.
The repository does not manage or restart that service.

Set these environment variables in the process that starts ComfyUI:

| Variable | Local installation |
| --- | --- |
| `MORES_MFLUX_PYTHON` | Python interpreter with MFLUX installed; defaults to the current interpreter |
| `MORES_KONTEXT_MODEL` | FLUX.1 Kontext model snapshot; defaults to the pinned snapshot in the user's Hugging Face cache |
| `MORES_LTX_EXECUTABLE` | Installed `ltx-2-mlx` command; otherwise discovered on `PATH` |
| `MORES_LTX_MODEL` | LTX model directory; defaults to `~/ltx-models/ltx-2.3-mlx` |
| `MORES_GEMMA_MODEL` | Gemma model directory; defaults to `~/ltx-models/gemma-3-12b-it-4bit` |
| `MORES_CONTROL_LORA` | Union Control adapter; defaults under `~/ltx-models/ltx-2.3-union-control/` |

Model files are checked before execution. Missing weights fail locally. The
optional download helpers under `scripts/models/` are separate manual commands;
external models have their own licenses.

## Execution and evidence

Queued execution releases ComfyUI's parked models before launching its own child.
Admission requires normal macOS memory pressure and at least 45 GiB available.
Execution stops for abnormal pressure, less than 16 GiB available, or swap growth
above 256 MiB. Cancellation stops only the owned child process group.

Attempts retain inputs, prompts, commands, logs, memory samples and hashes beneath
ComfyUI's `output/mores/native-film/`. Subprocess success is insufficient: image
and video outputs are verified. Technical checks do not establish visual quality.
Old film trials and their generated media are not part of the source distribution.

## Tests

```sh
uv run pytest tests/test_fight_reference_geometry.py tests/test_fight_comfy_mlx_node.py
```

These tests require no model weights or running ComfyUI service. They cover the
command and resource boundaries, cancellation, reference sizing and output checks.
A real installation still needs model, node-registration and media verification.
