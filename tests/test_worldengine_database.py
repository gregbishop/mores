"""Imported map data reaches the same persisted regions the film layer reads."""
from dataclasses import replace

from mores import checkpoint, terrain
from mores.engine import Simulation
from mores.history import PostgresSink
from .test_terrain import conn, DSN  # declared disposable-database fixture
from .test_worldengine import imported_cfg


def test_history_uses_embedded_geography_when_source_is_offline(conn, tmp_path):
    cfg, source, _ = imported_cfg(tmp_path)
    cfg = replace(cfg, weather=replace(cfg.weather, enabled=True))
    sim = Simulation(cfg)
    source.unlink()
    sink = PostgresSink(DSN, cfg, keep=True)
    try:
        sink.begin(sim)
        for _ in range(3):
            sink.record(sim, sim.step())
        sink.finish(sim)
        regions = conn.execute('select detail from region where run_id=%s', (sink.run_id,)).fetchall()
        assert regions and all(row[0]['world_sha256'] == cfg.terrain.world_sha256 for row in regions)
        assert all('mean_temperature_index' in row[0] for row in regions)
        assert len(terrain.regions_for(conn, sink.run_id)) == sim.st.n
        saved = conn.execute('select payload from run_checkpoint where run_id=%s', (sink.run_id,)).fetchone()[0]
        restored, _, _ = checkpoint.loads(bytes(saved))
        assert checkpoint.encode(sim.step()) == checkpoint.encode(restored.step())
    finally:
        sink.close()
