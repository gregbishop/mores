"""the websocket protocol. runs in-process against the asgi app — no sockets."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from mores import state
from mores.engine import Simulation
from mores.server import create_app

from .conftest import tiny_config
from .test_state import VIEW_WORDS, _keys


@pytest.fixture
def app_config():
    cfg = tiny_config(5, 6, 7)
    return replace(cfg, stream=replace(cfg.stream, years_per_second=200.0, history_years=50))


@pytest.mark.parametrize('headers', [
    {'Origin': 'https://attacker.example'},
    {'Host': 'attacker.example', 'Origin': 'http://attacker.example'},
    {'Sec-Fetch-Site': 'cross-site'},
])
def test_cross_site_websocket_cannot_read_or_control_the_simulation(app_config, headers):
    app = create_app(app_config, start_paused=True)
    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect) as refused:
            with client.websocket_connect('/ws', headers=headers):
                pytest.fail('Untrusted socket was accepted')
        assert refused.value.code == 1008
        assert app.state.runner.paused
        assert app.state.runner.rate == app_config.stream.years_per_second
        assert not app.state.runner.clients


@pytest.mark.parametrize('host,origin,configured', [
    ('testserver', 'http://testserver', None),
    ('127.0.0.1:8765', 'http://127.0.0.1:8765', None),
    ('mores.example.test', 'https://mores.example.test', 'https://mores.example.test'),
])
def test_same_site_websocket_can_control_the_simulation(app_config, monkeypatch, host, origin, configured):
    if configured:
        monkeypatch.setenv('MORES_WORKSHOP_ORIGIN', configured)
    else:
        monkeypatch.delenv('MORES_WORKSHOP_ORIGIN', raising=False)
    app = create_app(app_config, start_paused=True)
    with TestClient(app) as client, client.websocket_connect('/ws', headers={'Host': host, 'Origin': origin}) as ws:
        assert ws.receive_json()['type'] == 'hello'
        assert ws.receive_json()['type'] == 'backlog'
        ws.send_json({'type': 'control', 'rate': 2})
        assert ws.receive_json() == {'type': 'control', 'paused': True, 'rate': 2.0}


def test_configuration_rejects_untrusted_host(app_config):
    with TestClient(create_app(app_config, start_paused=True)) as client:
        assert client.get('/api/config', headers={'Host': 'attacker.example'}).status_code == 403
        assert client.get('/api/config').status_code == 200


def test_hello_describes_the_world_and_the_trait_set(app_config):
    with TestClient(create_app(app_config)) as client, client.websocket_connect("/ws") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello"
        assert hello["world"]["width"] == app_config.world.width
        assert [len(d["values"]) for d in hello["schema"]["dimensions"]] == [5, 6, 7]
        assert hello["schema"]["fingerprint"] == app_config.traits.fingerprint()
        assert hello["rate"] == app_config.stream.years_per_second


def test_a_late_client_is_sent_the_backlog_before_live_frames(app_config):
    with TestClient(create_app(app_config)) as client:
        with client.websocket_connect("/ws") as first:
            first.receive_json()
            # let the runner produce some history
            for _ in range(6):
                message = first.receive_json()
                if message["type"] == "frame":
                    break
        with client.websocket_connect("/ws") as second:
            second.receive_json()
            backlog = second.receive_json()
            assert backlog["type"] == "backlog"
            years = [f["year"] for f in backlog["frames"]]
            assert years == sorted(years)
            assert years[0] == 0


def test_frames_carry_world_state_and_events_only(app_config):
    with TestClient(create_app(app_config)) as client, client.websocket_connect("/ws") as ws:
        ws.receive_json()
        frame = None
        for _ in range(12):
            message = ws.receive_json()
            if message["type"] == "frame":
                frame = message["frame"]
                break
        assert frame is not None
        # `variants` carries any trait variants minted since the last frame:
        # with open-ended novelty the vocabulary grows during a run and a
        # client cannot render one it has never been told about
        assert set(frame) == {"year", "settlements", "events", "variants", "names"}
        assert all(frame['names'][str(place['id'])] == place['name'] for place in frame['settlements'])
        assert set(frame["events"]) == {
            "births",
            "deaths",
            "foundings",
            "conquests",
            "extinctions",
            "alliances",
            "alliance_ends",
            "secessions",
            "eras",
        }
        leaked = _keys(frame) & VIEW_WORDS
        assert not leaked, sorted(leaked)


def test_control_messages_pause_and_change_rate(app_config):
    with TestClient(create_app(app_config)) as client, client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "control", "paused": True, "rate": 12.0})
        for _ in range(20):
            message = ws.receive_json()
            if message["type"] == "control":
                assert message["paused"] is True
                assert message["rate"] == 12.0
                break
        else:
            pytest.fail("no control acknowledgement")


def test_rate_is_clamped_to_something_sane(app_config):
    app = create_app(app_config)
    runner = app.state.runner
    assert runner.apply_control({"rate": 1e9})["rate"] == 500.0
    assert runner.apply_control({"rate": -4})["rate"] == 0.05
    assert runner.apply_control({"rate": "nonsense"})["rate"] == 0.05


def test_backlog_chunks_stay_under_the_websocket_frame_limit():
    """a long run's history is far bigger than the 1 MiB default frame cap.

    regression: chunking by frame count blew the limit once a run had a few
    hundred years of 60-settlement frames, and the connection was closed with
    1009 'message too big'. the in-process test client never hits that cap, so
    this asserts on the encoded size directly.
    """
    from mores.server import BACKLOG_BYTES, backlog_chunks

    sim = Simulation(tiny_config(6, 6, 6, 6, 6, 6, 6))
    frames = []
    for _ in range(400):
        events = sim.step()
        frames.append(state.frame(sim, events))

    chunks = backlog_chunks(frames)
    assert chunks, "no chunks produced"
    assert sum(len(c) for c in chunks) == len(frames)
    assert [f for c in chunks for f in c] == frames  # order preserved
    for chunk in chunks:
        encoded = len(json.dumps({"type": "backlog", "frames": chunk}))
        assert encoded < 1_000_000, f"chunk of {len(chunk)} frames is {encoded} bytes"
        assert encoded < BACKLOG_BYTES * 2


def test_history_is_bounded(app_config):
    app = create_app(app_config)
    assert app.state.runner.history.maxlen == 50


def test_config_endpoint_reports_the_active_trait_set(app_config):
    with TestClient(create_app(app_config)) as client:
        body = client.get("/api/config").json()
        assert body["trait_fingerprint"] == app_config.traits.fingerprint()
        assert body["culture.mutation_rate"] == app_config.culture.mutation_rate


def test_the_growing_trait_vocabulary_reaches_clients(app_config):
    """open-ended novelty mints variants mid-run. a client that only ever saw
    the seed schema could not name or colour them."""
    with TestClient(create_app(app_config)) as client, client.websocket_connect("/ws") as ws:
        ws.receive_json()
        seen = {}
        minted = []
        for _ in range(40):
            message = ws.receive_json()
            frames = (
                message["frames"] if message["type"] == "backlog"
                else [message["frame"]] if message["type"] == "frame"
                else []
            )
            for f in frames:
                for v in f.get("variants", []):
                    key = (v["dimension"], v["id"])
                    assert key not in seen, "a variant was sent twice"
                    seen[key] = v
                    if v["parent"] >= 0:
                        minted.append(v)
        assert seen, "no variants were ever sent"
        # seeds arrive with no parent; minted ones point at what they came from
        assert any(v["parent"] < 0 for v in seen.values())
        for v in minted:
            assert (v["dimension"], v["parent"]) in seen, "a variant outran its parent"
            assert v["born"] >= 0


def test_a_batched_frame_retains_every_era_change_and_its_original_year(monkeypatch):
    from mores.config import EraCfg
    from mores.engine import YearEvents
    from .test_advancement import crafted_sim, raise_dominant_tier

    cfg = crafted_sim(eras=(EraCfg("mudbrick age", "mudbrick"), EraCfg("age of kilns", "kilns"))).cfg
    runner = create_app(cfg).state.runner
    sim = runner.sim
    sim._refresh_eras()

    def change_craft():
        sim.year += 1
        sim.events = YearEvents(year=sim.year)
        # Rise, fall, rise: even a round trip within one emitted frame must survive.
        for dimension in (0, 1):
            raise_dominant_tier(sim, settlement=0, dimension=dimension, tier=sim.year % 2)
        sim._refresh_eras()
        return sim.events

    monkeypatch.setattr(sim, "step", change_craft)
    emitted = runner._frame(runner._advance(3))
    changes = emitted["events"]["eras"]
    assert [(e["year"], e["from"], e["to"]) for e in changes] == [(1, 0, 1), (2, 1, 0), (3, 0, 1)]
    assert [e["to_name"] for e in changes] == ["age of kilns", "mudbrick age", "age of kilns"]
    assert emitted["settlements"][0]["era"]["name"] == "age of kilns"


def test_earned_ages_and_losses_reach_a_late_viewer_through_the_websocket():
    from .preview_eras import preview_app

    with TestClient(preview_app()) as client, client.websocket_connect("/ws") as ws:
        hello = ws.receive_json()
        assert hello["paused"] is True
        backlog = ws.receive_json()
        assert backlog["type"] == "backlog"
        assert [f["year"] for f in backlog["frames"]] == [0, 12, 24, 36]
        assert [f["settlements"][0]["era"]["name"] for f in backlog["frames"]] == [
            "mudbrick age", "age of kilns", "mudbrick age", "age of kilns",
        ]
        loss = backlog["frames"][2]["events"]["eras"][0]
        assert (loss["year"], loss["from_name"], loss["to_name"]) == (24, "age of kilns", "mudbrick age")


def test_reconnect_restores_customs_and_their_ancestors_after_older_frames_expire():
    from .preview_eras import preview_app
    from .test_advancement import raise_dominant_tier
    app = preview_app()
    runner = app.state.runner
    value = raise_dominant_tier(runner.sim, settlement=0, dimension=0, tier=2)
    retained = runner._frame(None)
    retained['variants'] = []  # the invention predates the retained display window
    runner.history.clear()
    runner.history.append(retained)
    with TestClient(app) as client, client.websocket_connect('/ws') as ws:
        ws.receive_json()
        learned = {}
        while True:
            message = ws.receive_json()
            if message['type'] == 'backlog':
                assert len(message['frames']) == 1
                break
            assert message['type'] == 'vocabulary'
            for definition in message['variants']:
                learned[(definition['dimension'], definition['id'])] = definition
        definition = learned.get(('toolcraft', value))
        assert definition is not None
        assert ('toolcraft', definition['parent']) in learned


def test_later_political_events_survive_a_multi_year_frame(app_config, monkeypatch):
    from mores.engine import YearEvents

    runner = create_app(app_config).state.runner
    events = iter([
        YearEvents(year=1),
        YearEvents(year=2, alliances=[{"year": 2, "a": 0, "b": 1}]),
        YearEvents(year=3, alliance_ends=[{"year": 3, "a": 0, "b": 1}],
                   secessions=[{"year": 3, "settlement": 2, "from": 1}]),
    ])
    monkeypatch.setattr(runner.sim, "step", lambda: next(events))
    merged = runner._frame(runner._advance(3))["events"]
    assert merged["alliances"] == [{"year": 2, "a": 0, "b": 1}]
    assert merged["alliance_ends"] == [{"year": 3, "a": 0, "b": 1}]
    assert merged["secessions"] == [{"year": 3, "settlement": 2, "from": 1}]
