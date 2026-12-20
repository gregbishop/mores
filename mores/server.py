"""headless sim + websocket stream.

the simulation does not know a browser exists. it produces world state; this
module ships that state to whoever asked for it. the canvas in web/ is one
client among possible others.

protocol, server -> client:
    {"type": "hello",   "world": …, "schema": …, "run": …, "latest": year}
    {"type": "vocabulary", "variants": […]}    bootstrap an expired history window
    {"type": "backlog", "frames": [frame, …]}     replayed history, in order
    {"type": "frame",   "frame": frame}           live, one per emitted year
    {"type": "control", "paused": bool, "rate": years_per_second}

protocol, client -> server:
    {"type": "control", "paused": bool, "rate": float}   either key optional

history lives on the server so a client that joins late still gets the whole
run; the client mirrors it so scrubbing is instant and needs no round trip.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections import deque
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import state
from .config import Config
from .engine import Simulation
from .history import NullSink

# websocket implementations cap a single frame — the default is 1 MiB, and a
# long run's backlog is far bigger than that. chunk by encoded SIZE, not by
# frame count: how many years fit in a chunk depends on how many settlements
# are alive, which changes over a run.
BACKLOG_BYTES = 256_000
BACKLOG_MAX_FRAMES = 200


def backlog_chunks(frames: list[dict]) -> list[list[dict]]:
    chunks: list[list[dict]] = []
    current: list[dict] = []
    size = 0
    for frame in frames:
        encoded = len(json.dumps(frame, separators=(",", ":")))
        if current and (size + encoded > BACKLOG_BYTES or len(current) >= BACKLOG_MAX_FRAMES):
            chunks.append(current)
            current = []
            size = 0
        current.append(frame)
        size += encoded
    if current:
        chunks.append(current)
    return chunks


class Runner:
    """owns the simulation, the history buffer, and the connected clients."""

    def __init__(self, cfg: Config, sink=None) -> None:
        self.cfg = cfg
        self.sim = Simulation(cfg)
        self.sink = sink if sink is not None else NullSink()
        self.resolved = state._structure_indices(self.sim)
        # per-dimension high-water mark of variants already sent
        self._marks = [0] * self.sim.schema.n
        self.history: deque[dict] = deque(maxlen=cfg.stream.history_years)
        self.clients: set[WebSocket] = set()
        self.paused = False
        self.rate = cfg.stream.years_per_second
        self._resume = asyncio.Event()
        self._resume.set()
        self._task: asyncio.Task | None = None
        self._pending_advance: asyncio.Future | None = None
        # year 0 — the world before anything happens. it carries the seed
        # vocabulary, so a client has every variant it needs from the first frame.
        self.history.append(self._frame(None))

    # -- lifecycle -----------------------------------------------------

    def start(self) -> None:
        self.sink.begin(self.sim)
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        if self._pending_advance is not None:
            # Cancelling the event-loop task cannot cancel its worker thread.
            # Drain the tick before the sink captures its final state.
            await self._pending_advance
        # a run that is watched is still a run: close its history cleanly
        with contextlib.suppress(Exception):
            self.sink.finish(self.sim)

    async def _loop(self) -> None:
        loop = asyncio.get_running_loop()
        per_frame = self.cfg.stream.years_per_frame
        while True:
            await self._resume.wait()
            # stepping is numpy-heavy; keep it off the event loop
            self._pending_advance = loop.run_in_executor(None, self._advance, per_frame)
            events = await asyncio.shield(self._pending_advance)
            payload = self._frame(events)
            self.history.append(payload)
            await self.broadcast({"type": "frame", "frame": payload})
            await asyncio.sleep(per_frame / max(self.rate, 1e-6))

    def _advance(self, years: int):
        """run `years` ticks, merging their events into one emitted frame.

        the sink sees each year individually — history is per-year regardless of
        how coarsely the stream is sampled.
        """
        merged = None
        for _ in range(years):
            events = self.sim.step()
            self.sink.record(self.sim, events)
            if merged is None:
                merged = events
            else:
                merged.births += events.births
                merged.deaths += events.deaths
                merged.foundings.extend(events.foundings)
                merged.conquests.extend(events.conquests)
                merged.extinctions.extend(events.extinctions)
                merged.eras.extend(events.eras)
                merged.alliances.extend(events.alliances)
                merged.alliance_ends.extend(events.alliance_ends)
                merged.secessions.extend(events.secessions)
                merged.routes.extend(events.routes)
                merged.disease.extend(events.disease)
                merged.weather.extend(events.weather)
                merged.born.extend(events.born)
                merged.died.extend(events.died)
                merged.copied.extend(events.copied)
        return merged

    def _frame(self, events) -> dict:
        """build a frame and advance the variant high-water mark.

        the mark has to move here, not in state.frame — a frame that reported
        new variants but left the mark alone would resend them every year, and
        one that moved it without the caller noticing would drop them.
        """
        payload = state.frame(self.sim, events, self.resolved, self._marks)
        self._marks = payload.pop("variant_marks")
        return payload

    # -- clients -------------------------------------------------------

    def hello(self) -> dict:
        return {
            "type": "hello",
            "world": state.world_payload(self.sim),
            "schema": state.schema_payload(self.sim),
            "run": {
                "label": self.cfg.run.label,
                "seed": self.cfg.run.seed,
                "years_per_frame": self.cfg.stream.years_per_frame,
                "history_years": self.cfg.stream.history_years,
            },
            "paused": self.paused,
            "rate": self.rate,
            "latest": self.sim.year,
        }

    def backlog_vocabulary(self) -> list[dict]:
        """Restore visible customs and colour ancestry when their birth frames expired."""
        if not self.history or self.history[0]['year'] == 0:
            return []
        needed = [set() for _ in range(self.sim.schema.n)]
        for recorded in self.history:
            for settlement in recorded['settlements']:
                for dimension, variant in enumerate(settlement['traits']):
                    needed[dimension].add(variant)
        for dimension, values in enumerate(needed):
            pending = list(values)
            while pending:
                parent = self.sim.variants.parent(dimension, pending.pop())
                if parent >= 0 and parent not in values:
                    values.add(parent)
                    pending.append(parent)
        return [self.sim.variants.payload(d, variant)
                for d, values in enumerate(needed) for variant in sorted(values)]

    async def broadcast(self, message: dict) -> None:
        if not self.clients:
            return
        dead = []
        for client in list(self.clients):
            try:
                await client.send_json(message)
            except Exception:
                dead.append(client)
        for client in dead:
            self.clients.discard(client)

    def apply_control(self, message: dict) -> dict:
        if "paused" in message:
            self.paused = bool(message["paused"])
            if self.paused:
                self._resume.clear()
            else:
                self._resume.set()
        if "rate" in message:
            try:
                self.rate = max(0.05, min(500.0, float(message["rate"])))
            except (TypeError, ValueError):
                pass
        return {"type": "control", "paused": self.paused, "rate": self.rate}


def web_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "web"


def create_app(cfg: Config, sink=None, *, start_paused=False, workshop_root=None) -> FastAPI:
    runner = Runner(cfg, sink)
    if start_paused:
        runner.apply_control({"paused": True})

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        runner.start()
        try:
            yield
        finally:
            await runner.stop()

    app = FastAPI(title="mores", lifespan=lifespan)
    app.state.runner = runner

    from .worldui import create_router, _trusted_host, _trusted_origin
    root = Path(workshop_root) if workshop_root is not None else Path(__file__).resolve().parent.parent
    app.include_router(create_router(root, cfg))

    @app.get("/api/config", dependencies=[Depends(_trusted_host)])
    async def api_config() -> JSONResponse:
        return JSONResponse(cfg.describe())

    @app.websocket("/ws")
    async def stream(ws: WebSocket) -> None:
        try:
            _trusted_host(ws)
            _trusted_origin(ws)
        except HTTPException:
            await ws.close(code=1008)
            return
        await ws.accept()
        await ws.send_json(runner.hello())

        for chunk in backlog_chunks(runner.backlog_vocabulary()):
            await ws.send_json({"type": "vocabulary", "variants": chunk})

        for chunk in backlog_chunks(list(runner.history)):
            await ws.send_json({"type": "backlog", "frames": chunk})

        runner.clients.add(ws)
        try:
            while True:
                message = await ws.receive_json()
                if message.get("type") == "control":
                    await runner.broadcast(runner.apply_control(message))
        except (WebSocketDisconnect, RuntimeError, ValueError):
            pass
        finally:
            runner.clients.discard(ws)

    directory = web_dir()
    if directory.is_dir():
        app.mount("/", StaticFiles(directory=str(directory), html=True), name="web")

    return app
