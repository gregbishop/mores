# Mores

Watch a settlement grow over generations. Families pass on customs, trade with
neighbors, move away and found new settlements. Click a place on the map to
see what changed there.

## Start a world

You'll need [uv](https://docs.astral.sh/uv/getting-started/installation/) and
Python 3.12 or newer. The viewer runs locally without a database, Docker or an AI model.

```sh
git clone https://github.com/gregbishop/mores.git
cd mores
uv sync --locked
uv run mores serve
```

Open [the viewer](http://127.0.0.1:8765/) and leave the terminal running.
Press **Ctrl+C** in the terminal to stop.

## Try this first

1. Click a large dot. Each dot is a settlement. Its size shows population and
   its color shows the dominant culture.
2. Press **Space** to pause. Use **←** and **→** to step through the years,
   or drag the timeline to revisit a change.
3. Compare the settlement with a neighbor of a different color. Which customs
   do they share? Press **L** to return to the present.

## Keep exploring

- [World workshop](docs/runbooks/world-workshop.md) lets you change the map and starting conditions.
- [Saving and exploring histories](docs/workshop-operations.md) explains how to keep a world for stories.
- [Simulation reference](docs/reference.md) covers the model, settings and command examples.

<details>
<summary>Terminal commands and saved history</summary>

For a quick run without the map, try `uv run mores run --years 100`.
Add `--help` to a command to see its options.

| Goal | Commands |
| --- | --- |
| Set up a world | `mores config`, `mores world`, `mores terrain` |
| Save or resume | `mores checkpoint`, `mores continue` |
| Explore history | `mores db`, `mores query`, `mores ask` |
| Tell a story | `mores languages`, `mores flavor`, `mores narrate`, `mores voice` |
| Create images and maps | `mores images`, `mores render` |

For a run with history, set `MORES_DATABASE_URL` to a dedicated PostgreSQL database first.

```sh
uv run mores db migrate
uv run mores run --years 1000 --log --keep
```

To export a kept run, replace the run ID and vault path in
`uv run mores export-vault --run-id 1 --world river --vault /path/to/vault`.
Use `--section` to organize exports or `--dsn` to select a database.
Files under `worlds/<slug>/generated/<run-id>/` carry `owner: generator`
and appear in `manifest.json`. Keep your own writing in `worlds/<slug>/canon/`.

Optional model services are shared infrastructure. Mores does not start, stop,
load, or unload them.

</details>

[MIT license](LICENSE)
