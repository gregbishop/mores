"""A paused, model-free display fixture; never reads or writes a saved world.

Run from the project root: uv run python -m tests.preview_eras
"""
from dataclasses import replace

import uvicorn

from mores.config import EraCfg
from mores.engine import YearEvents
from mores.server import create_app

from .test_advancement import crafted_sim, raise_dominant_tier


def preview_app():
    cfg = crafted_sim(eras=(
        EraCfg("mudbrick age", "mudbrick"),
        EraCfg("age of kilns", "kilns"),
    )).cfg
    cfg = replace(cfg, run=replace(cfg.run, label="era display preview — synthetic history"))
    app = create_app(cfg)
    runner = app.state.runner
    runner.apply_control({"paused": True})
    sim = runner.sim
    sim._refresh_eras()
    for year, tier in ((12, 1), (24, 0), (36, 1)):
        sim.year = year
        sim.events = YearEvents(year=year)
        for dimension in (0, 1):
            raise_dominant_tier(sim, settlement=0, dimension=dimension, tier=tier)
        sim._refresh_eras()
        runner.history.append(runner._frame(sim.events))
    for recorded in list(runner.history)[2:]:
        recorded["settlements"].append({**recorded["settlements"][0], "id": 777, "x": 4, "y": 4, "founded": 24, "parent": 0})
    for recorded in runner.history:
        a, b = recorded['settlements'][:2]
        recorded['routes'] = []
        a['health'] = {'infected': 3 if recorded['year'] == 36 else 0, 'immune': 9}
        a['trades'] = recorded['year']
        if recorded['year'] in (12, 36):
            recorded['routes'] = [{'a': a['id'], 'b': b['id'], 'cost': 10,
                'points': [[a['x'], a['y']], [(a['x'] + b['x']) / 2 + 2, (a['y'] + b['y']) / 2], [b['x'], b['y']]]}]
    return app


if __name__ == "__main__":
    uvicorn.run(preview_app(), host="127.0.0.1", port=8766)
