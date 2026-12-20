# Culture illustrations

The culture-image pass makes a dress illustration, a woven mark and a dwelling
for each founding line. Prompts come from the saved material profile. These are
artistic interpretations alongside the world record, not additional historical
facts. Existing images and prose remain cached.

## Prepare

A local language model is needed only if material profiles are missing:

```sh
uv run mores flavor materials --run-id 6 --roots-only --year 650 --yes
uv run mores images --run-id 6 --out assets/run-6
```

The image command refuses missing material profiles. It writes a manifest and a
separate editable ComfyUI workflow for each image. Open any `line-N-dress.json`,
`line-N-mark.json` or `line-N-dwelling.json` in ComfyUI. Edit the Culture description,
seed, canvas size, model or sampler there; save the graph back to the same file.
The saved graph is the generation source. `workflows/culture-image.json` is the
reusable base graph; generated per-line graphs hold the real recorded prompts.

Profiles use only settlements alive at the requested portrait year and the latest
census at or before that year. Opaque craft labels carry their recorded seed
ancestry and craft tier. The shared age is the lowest tier reached across crafts;
advanced buildings do not imply advanced tools. These descriptions remain visual
interpretations and must be reviewed before generating images.

For a new review, prepare an editable file, adjust its reason and description
fields, then apply it:

```sh
uv run python scripts/review_materials.py --run-id 6 --prepare assets/run-6/new-material-review.json
uv run python scripts/review_materials.py --run-id 6 --review assets/run-6/new-material-review.json
```

Preparation changes no database rows and refuses an existing output file. Applying
a review verifies the original profile hashes and retains the original fields and
generation provenance. A stale review is refused. The saved `material-review.json`
is the already-applied review for this run; it is an audit artifact, not a repeat
generation step. Complete reviews before images: a cached image tied to a different
profile hash is refused rather than silently reused.

## Generate and resume

```sh
uv run mores images --run-id 6 --out assets/run-6 --generate
```

ComfyUI must already be running locally with the selected model installed. The
command validates that model against its node definitions and never fetches
weights. The default model is `sd_xl_base_1.0.safetensors`; it must be installed locally. `--model` chooses another already installed checkpoint for
new graphs. Existing saved graphs remain authoritative.

Each queued prompt ID is saved before waiting. A retry resumes that ID instead
of submitting a duplicate. A busy queue is left alone; retry when its work is
finished. Completed PNG files are content-named, hashed and cached in `flavor_text`
as `culture-image:LINE:KIND`. Repeating a covered pass makes no image requests.
A changed or missing cached file is reported for repair rather than silently
regenerated. Keep the assets directory with the world backups.

Inspect completed images before publication. Clothing, a woven banner and a
dwelling should be recognizable; a completed job alone does not establish visual
quality. Preserve rejected PNGs, their cache records and saved job graphs before
an explicit replacement. Never clear another session's cache or change an active
queued workflow.

Run language and image generation sequentially. Check available memory, system
pressure and swap before and during long jobs; pause this task's work if pressure
rises or swap starts growing. Do not unload unrelated models or clear other jobs.

When a gallery was completed after a continuation was created, reuse it explicitly:

```sh
uv run mores images --run-id 8 --out assets/run-8 --inherit-parent
```

The complete parent gallery must have dated profiles from before the branch.
Asset and profile hashes are checked. Existing different child work is retained
and reported as a conflict. Identical cached entries are reused with their original
source run and generation provenance; no new image requests are made.

## Publish the reading surface

```sh
uv run mores export-vault --run-id 6 --world mores --vault VAULT --section history
```

Use the configured owner vault for VAULT, as described in the non-film runbook.
The history subsection preserves the existing character work. Rendering verifies every image hash, copies it into the wiki's assets, embeds
it in the relevant founding-line page and adds a culture gallery to the index.
Rendering itself never generates an image. Kept-world vault export uses the same
verified bundle and the existing protection for authored canon and hand edits.

Verify the actual published bundle, image/profile/workflow hashes and gallery links:

```sh
uv run python scripts/verify_culture_gallery.py --run-id 6 --publication VAULT/worlds/mores/generated/6/history --out reports/run-6-gallery-verification.json
```

Use run 8 and its corresponding history directory to verify the continuation.
This check is read-only and does not load a model or a simulation checkpoint.

LM Studio is shared infrastructure. Its documented `lms ps` status command was
observed waking the service; use its existing HTTP endpoint for status. Loading,
unloading or starting that shared service requires the owner's explicit go.
