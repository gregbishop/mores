"""Local weather facts survive the real history and continuation boundary."""
from mores import checkpoint
from mores.engine import Simulation, YearEvents
from mores.history import PostgresSink
from .test_terrain import conn, DSN
from .test_regional_weather import regional_config


def test_local_weather_is_queryable_with_seasonal_evidence(conn, tmp_path):
    cfg, source = regional_config(tmp_path)
    sim = Simulation(cfg)
    sink = PostgresSink(DSN, cfg, keep=True)
    try:
        sink.begin(sim)
        sim.year = 1
        sim.events = YearEvents(year=1)
        weather = sim.weather_at(sim.st.x[:sim.st.n], sim.st.y[:sim.st.n])
        sim.events.weather = [
            dict(type='drought', year=1, settlement=0, index=-.8,
                 region_id=weather[0]['region_id'], weather=weather[0]),
            dict(type='flood', year=1, settlement=1, index=.9, killed=0,
                 region_id=weather[1]['region_id'], weather=weather[1]),
        ]
        sink.record(sim, sim.events)
        sink.finish(sim)
        rows = conn.execute(
            "select type,settlement_id,participants,detail from narrative_event "
            "where run_id=%s and trigger='weather' order by type", (sink.run_id,),
        ).fetchall()
        assert [(r[0], r[1], r[2]) for r in rows] == [('drought', 0, [0]), ('flood', 1, [1])]
        assert rows[0][3]['weather'] == weather[0]
        assert rows[1][3]['weather'] == weather[1]
        flood = conn.execute(
            "select detail from settlement_event where run_id=%s and kind='flood'",
            (sink.run_id,),
        ).fetchone()[0]
        assert flood['weather'] == weather[1]
        payload = conn.execute('select payload from run_checkpoint where run_id=%s',
                               (sink.run_id,)).fetchone()[0]
        source.unlink()
        restored, _, _ = checkpoint.loads(bytes(payload))
        assert checkpoint.encode(sim.step()) == checkpoint.encode(restored.step())
    finally:
        sink.close()
