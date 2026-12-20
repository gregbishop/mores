# ComfyUI workflow templates

Editable graphs expose individual film stages and their settings. The retained
`cast-sheet-kontext.json` template performs a Kontext edit of a reference image
with an optional, initially bypassed LoRA. Its model files must already exist in
your ComfyUI installation.

The graph builders need an explicit local destination:

```sh
export MORES_COMFYUI_ROOT=/path/to/comfyui
uv run python workflows/build_blueprints.py
uv run python workflows/build_scene.py /path/to/scene
```

`build_blueprints.py` writes three example graphs under
`user/default/workflows/Apocrypha/`. `build_scene.py` reads a scene's `film.json`
and `storyboard.json`, copies its reference assets into ComfyUI's `input/` and
writes a graph under `user/default/workflows/mores/scenes/`. Spoken shots also
need FFmpeg to extract their line audio.

These scripts write working copies; they do not render, install models or restart
ComfyUI. Scene graphs may require separately installed MLX motion and lip-dub nodes.
See the [scene runbook](../docs/runbooks/scene-pipeline.md) and the optional
[native film nodes](../integrations/comfyui/mores-native-film/readme.md).
