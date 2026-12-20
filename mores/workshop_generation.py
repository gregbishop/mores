"""Bounded local WorldEngine jobs with private staging and atomic publication.

The installed pinned container generates geography without network access. Its
detached worker outlives the browser and server; partial files never enter the
world catalog. Retrying creates a separate job and preserves failed artifacts.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool

from . import worldgen

JOB_ROOT = "reports/workshop-generations"
CONTAINER_LABEL = "mores.workshop-generation"
SIZES = (128, 256, 512, 1024)
ACTIVE = {"queued", "running"}
DEFAULTS = {"name": "New world", "seed": 17, "size": 1024, "plates": 10, "km_per_cell": 10.0}


class GenerationError(ValueError):
    pass


class GenerationPaused(Exception):
    """The coordinator stopped this stage at a recoverable boundary."""


def _support():
    # Routes are installed by worldui, so helpers are loaded lazily.
    from . import worldui
    return worldui


def parameters(body):
    if not isinstance(body, dict) or set(body) - DEFAULTS.keys():
        raise HTTPException(422, "Unknown world generation fields")
    values = {**DEFAULTS, **body}
    label = values["name"]
    if not isinstance(label, str) or not label.strip() or len(label) > 80 or any(ord(c) < 32 for c in label):
        raise HTTPException(422, "Use a world name of 1–80 characters")
    for key, low, high in (("seed", 0, 2**32 - 1), ("plates", 2, 50)):
        if type(values[key]) is not int or not low <= values[key] <= high:
            raise HTTPException(422, f"Invalid generation {key}")
    if type(values["size"]) is not int or values["size"] not in SIZES:
        raise HTTPException(422, "Choose 128, 256, 512 or 1024 geography cells per side")
    scale = values["km_per_cell"]
    if type(scale) not in (int, float) or not .001 <= scale <= 1000 or not math.isfinite(scale):
        raise HTTPException(422, "Map scale must be between 0.001 and 1,000 km per cell")
    return {**values, "name": label.strip()}


def _docker_read(command):
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        raise HTTPException(503, "The local Docker generator is unavailable. No world was started.") from None


def _require_image():
    result = _docker_read(["docker", "image", "inspect", "--format={{.Id}}", worldgen.IMAGE])
    if result.returncode:
        raise HTTPException(503, "The pinned WorldEngine image is unavailable. The workshop cannot download or build it.")


def _active_containers():
    # Include ordinary CLI generation with the same pinned image, as well as
    # an orphaned workshop container whose supervising process was interrupted.
    result = _docker_read(["docker", "ps", "--filter", f"ancestor={worldgen.IMAGE}", "--format", "{{.Names}}"])
    if result.returncode:
        raise HTTPException(503, "Could not check the local generator. No world was started.")
    return result.stdout.splitlines()


def _worker_owner(directory):
    """A recycled PID cannot claim ownership of a different generation."""
    try:
        with (directory / ".worker.lock").open("r+") as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return stream.read(128).strip()
            fcntl.flock(stream, fcntl.LOCK_UN)
    except FileNotFoundError:
        pass
    return None


def _owned_output_mount(value, *, output=None, directory=None):
    """The container may write only the expected private generation attempt."""
    mounts = [mount for mount in value.get('Mounts', []) if mount.get('Destination') == '/output']
    if len(mounts) != 1 or mounts[0].get('Type') != 'bind' or not mounts[0].get('RW'):
        return False
    try:
        source = Path(mounts[0]['Source'])
        if not source.is_absolute() or not source.is_dir() or source.is_symlink():
            return False
        if output is not None:
            return source.resolve() == Path(output).resolve()
        return (directory is not None and source.name.startswith('attempt-')
                and source.parent.resolve() == Path(directory).resolve())
    except (KeyError, TypeError, OSError, RuntimeError):
        return False


def _stop_owned_container(name, process=None, *, output=None, directory=None):
    """Stop one proven container ID; never act on a broad image/name filter."""
    # Docker can need a moment to create the container after launching its CLI.
    for attempt in range(4):
        try:
            result = subprocess.run(['docker', 'inspect', '--type=container', '--format={{json .}}', name],
                                    capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            raise GenerationError('Could not verify the generation container identity to pause it.') from None
        if result.returncode == 0:
            break
        if process is None:
            message = getattr(result, 'stderr', '').lower()
            if 'no such object' in message or 'no such container' in message:
                return False  # The orphan finished between listing and inspection.
            raise GenerationError('Could not inspect the surviving generation to pause it.')
        if process.poll() is not None:
            return  # The owned Docker command has already finished.
        if attempt < 3:
            time.sleep(1)
    else:
        raise GenerationError('Could not verify the generation container identity to pause it.')
    try:
        value = json.loads(result.stdout)
        config = value['Config']
        container_id = value['Id']
        matches = (value.get('Name') == '/' + name and config.get('Image') == worldgen.IMAGE
                   and CONTAINER_LABEL in (config.get('Labels') or {})
                   and isinstance(container_id, str) and len(container_id) == 64
                   and all(c in '0123456789abcdef' for c in container_id))
        if output is not None or directory is not None:
            matches = matches and _owned_output_mount(value, output=output, directory=directory)
    except (KeyError, TypeError, ValueError):
        matches = False
    if not matches:
        if process is None:
            return False  # A foreign container is never part of this pause.
        raise GenerationError('The generation container identity changed; it was not stopped.')
    try:
        stopped = subprocess.run(['docker', 'stop', '--time', '10', container_id],
                                 capture_output=True, text=True, timeout=15)
        if stopped.returncode:
            raise GenerationError('The owned generation container could not be paused.')
        if process is not None:
            process.wait(timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        raise GenerationError('The owned generation container did not finish pausing.') from None
    return True


def _run_container(values, output, name, log, *, guard=None):
    command = [
        "docker", "run", "--rm", "--pull=never", "--name", name,
        "--label", CONTAINER_LABEL, "--network=none", "--read-only",
        "--cap-drop=ALL", "--security-opt=no-new-privileges", "--cpus=2", "--memory=2g",
        "--user", f"{os.getuid()}:{os.getgid()}", "--tmpfs", "/tmp:rw,nosuid,nodev,size=64m",
        "--env", "PYTHONUNBUFFERED=1", "--mount", f"type=bind,src={output},dst=/output",
        worldgen.IMAGE, "--seed", str(values["seed"]), "--width", str(values["size"]),
        "--height", str(values["size"]), "--plates", str(values["plates"]),
        "--km-per-cell", str(values["km_per_cell"]),
    ]
    try:
        if guard is None:
            result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        else:
            result = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
            while result.poll() is None:
                time.sleep(1)
                if result.poll() is not None:
                    break
                if not guard():
                    _stop_owned_container(name, result, output=output)
                    raise GenerationPaused()
    except OSError:
        raise GenerationError("Could not start the local WorldEngine container.") from None
    if result.returncode:
        raise GenerationError(f"WorldEngine container exited with code {result.returncode}. Partial output is retained; retry creates a new world.")


def _stage(directory, fallback):
    """Report completed generator stages without exposing paths or raw logs."""
    try:
        with (directory / "generator.log").open("rb") as stream:
            stream.seek(0, 2)
            stream.seek(max(0, stream.tell() - 16384))
            lines = stream.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return fallback
    markers = (("Saved native world", "Checking generated geography"),
               ("biome", "Finishing biomes and saving geography"),
               ("humidity", "Building biomes"), ("irrigation", "Calculating humidity"),
               ("watermap", "Calculating irrigation"), ("erosion", "Tracing water and rivers"),
               ("precipitation", "Eroding terrain and forming rivers"),
               ("temperature", "Calculating rainfall"), ("oceans initialized", "Calculating climate"),
               ("elevation noise added", "Forming oceans and coastlines"),
               ("plates.generate_plates_simulation() complete", "Building land elevations"),
               ("Generating ", "Simulating tectonic plates"))
    for line in reversed(lines):
        for marker, description in markers:
            if marker in line:
                return description
    return fallback


class Generations:
    def __init__(self, root):
        self.root = Path(root).resolve()

    def job(self, ident):
        support = _support()
        directory = support._artifact(self.root, JOB_ROOT, ident)
        try:
            value = support._read_json(directory / "status.json")
        except (OSError, ValueError):
            raise HTTPException(404, "No such generation job") from None
        alive = support._pid_alive(value.get("pid"))
        owns_worker = value.get("status") != "running" or _worker_owner(directory.parent) == ident
        if value.get("status") in ACTIVE and (not alive or not owns_worker):
            value = {**value, "status": "interrupted", "stage": "Generation worker stopped",
                     "error": "The worker stopped. Partial output is retained; retry creates a separate world."}
        elif value.get("status") == "running" and value.get("stage") == "Generating geography":
            value = {**value, "stage": _stage(directory, value["stage"])}
        return {key: item for key, item in value.items() if key not in {"pid", "verified_sha256"}}

    def jobs(self):
        support = _support()
        directory = support._inside(self.root, self.root / JOB_ROOT)
        if not directory.is_dir():
            return []
        result = []
        for child in directory.iterdir():
            if not child.is_dir() or not support.ID_PATTERN.fullmatch(child.name):
                continue
            try:
                result.append(self.job(child.name))
            except HTTPException:
                continue
        return sorted(result, key=lambda job: job.get("created_at", ""), reverse=True)

    def start(self, body):
        values = parameters(body)
        from .workshop_autopilot import active_pipeline
        if active_pipeline(self.root):
            raise HTTPException(409, 'An Autopilot run owns the current work. Pause it or wait for it to finish before starting another generation.')
        _require_image()
        support = _support()
        directory = support._directory(self.root, JOB_ROOT)
        with support._lock(directory / ".launch.lock"):
            if any(job["status"] in ACTIVE for job in self.jobs()) or _active_containers():
                raise HTTPException(409, "A geography generation is already running. Wait for it to finish.")
            with support._lock(directory / ".worker.lock"):
                pass
            ident = support._unique(values["name"])
            jobdir = directory / ident
            jobdir.mkdir(mode=0o700)
            progress = {"id": ident, "label": values["name"], "parameters": values,
                        "status": "queued", "stage": "Waiting for the local generator",
                        "created_at": support._now(), "updated_at": support._now(), "pid": os.getpid()}
            support._write_json(jobdir / "status.json", progress)
            command = [sys.executable, "-m", "mores.workshop_generation", "--run-job", ident, "--root", str(self.root)]
            caffeinate = shutil.which("caffeinate") if sys.platform == "darwin" else None
            if caffeinate:
                command = [caffeinate, "-i", *command]
            environment = os.environ.copy()
            environment["PYTHONPATH"] = str(Path(__file__).resolve().parent.parent)
            environment["PYTHONUNBUFFERED"] = "1"
            try:
                with (jobdir / "worker.log").open("a") as log:
                    process = subprocess.Popen(command, cwd=self.root, env=environment,
                        stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                        start_new_session=True, close_fds=True)
                # Child waits on this launch lock, preventing a stale queued
                # write from overwriting its first running/completed update.
                support._write_json(jobdir / "status.json", {**progress, "pid": process.pid})
            except OSError:
                support._write_json(jobdir / "status.json", {**progress, "status": "failed",
                    "stage": "Worker could not start", "error": "Could not start the generation worker."})
                raise HTTPException(500, "Could not start the generation worker") from None
            return self.job(ident)


def _validate_output(output, values):
    metadata, _ = worldgen.read_bundle(output / "world.npz")
    expected = {"seed": values["seed"], "width": values["size"], "height": values["size"],
                "plates": values["plates"], "km_per_cell": values["km_per_cell"], "revision": worldgen.REVISION}
    if any(metadata.get(key) != value for key, value in expected.items()):
        raise GenerationError("Generated geography does not match the requested world parameters.")
    native = output / "world.world"
    if not native.is_file():
        raise GenerationError("The generated native world is missing.")
    with native.open("rb") as stream:
        native_digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if native_digest != metadata.get("source_world_sha256"):
        raise GenerationError("The generated native world failed its source checksum check.")
    try:
        manifest = json.loads((output / "manifest.json").read_text())
    except (OSError, ValueError):
        raise GenerationError("The generated world manifest is missing or invalid.") from None
    if manifest.get("sha256") != metadata["sha256"]:
        raise GenerationError("The generated world manifest does not match its geography.")
    return metadata


def _publish(output, destination, *, resume=False):
    """Only the final exclusive link makes a world visible to the catalog."""
    destination.mkdir(mode=0o700, exist_ok=resume)
    for name in ("world.world", "manifest.json", "world.npz"):
        target = destination / name
        if resume and target.exists():
            if target.is_symlink() or not target.is_file():
                raise GenerationError('Published world artifacts changed; they were preserved.')
            with target.open('rb') as existing, (output / name).open('rb') as source:
                if hashlib.file_digest(existing, 'sha256').digest() != hashlib.file_digest(source, 'sha256').digest():
                    raise GenerationError('Published world artifacts changed; they were preserved.')
        else:
            os.link(output / name, target)
    # Both directories share the repository filesystem. Exclusive hard links
    # are atomic, preserve native artifacts, and can never overwrite a world.
    descriptor = os.open(destination, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def run_job(root, ident, *, guard=None):
    support = _support()
    root = Path(root).resolve()
    directory = support._artifact(root, JOB_ROOT, ident)
    status_path = directory / "status.json"
    # Ownership is acquired before touching status, including on failed replay.
    with support._lock(directory.parent / ".worker.lock"):
        (directory.parent / ".worker.lock").write_text(ident)
        with support._lock(directory.parent / ".launch.lock", blocking=True):
            progress = support._read_json(status_path)
            if progress["status"] == "complete":
                return 0
            progress.update(status="running", stage="Preparing local generator", pid=os.getpid(), updated_at=support._now())
            progress.pop("error", None)
            support._write_json(status_path, progress)
        started = time.monotonic()
        # An earlier coordinator may have stopped while Docker kept writing.
        # A fresh attempt has its own Popen supervisor; only pre-existing
        # attempts can belong to an orphan that this invocation must reconcile.
        orphan_possible = guard is not None and any(directory.glob('attempt-*'))
        name = 'mores-generation-' + ident

        def check_guard():
            if guard is not None and not guard():
                if orphan_possible:
                    _stop_owned_container(name, directory=directory)
                raise GenerationPaused()

        def reusable_attempt(values, expected_sha=None):
            for attempt in sorted(directory.glob('attempt-*'), reverse=True):
                check_guard()
                if not attempt.is_dir() or attempt.is_symlink():
                    continue
                try:
                    candidate = _validate_output(attempt, values)
                    if expected_sha is not None and candidate['sha256'] != expected_sha:
                        continue
                    return attempt
                except (GenerationError, worldgen.WorldError, OSError):
                    continue
            return None

        try:
            check_guard()
            values = parameters(progress["parameters"])
            worlds = support._directory(root, "worlds")
            destination = support._inside(worlds, worlds / ident)
            partial_publication = False
            if destination.exists():
                expected = progress.get("verified_sha256")
                if expected:
                    if guard is not None and not (destination / 'world.npz').exists():
                        partial_publication = True
                    else:
                        metadata = _validate_output(destination, values)
                        if metadata["sha256"] == expected:
                            progress.update(status="complete", stage="World ready", world=ident + "/world.npz", updated_at=support._now())
                            support._write_json(status_path, progress)
                            return 0
                if not partial_publication:
                    raise GenerationError("A world already occupies this destination. It was preserved; retry creates a new world.")
            output = None
            if guard is not None:
                # A pause or lost coordinator can leave a fully saved native
                # world. Validate its identity before spending another attempt.
                output = reusable_attempt(values, progress['verified_sha256'] if partial_publication else None)
            if output is None:
                if partial_publication:
                    raise GenerationError('The interrupted publication has no matching validated source. Existing artifacts were preserved.')
                _require_image()
                active = _active_containers()
                if guard is None and active:
                    raise GenerationError("Another geography container is still running. Retry after it finishes.")
                while active:
                    stage = 'Recovering existing geography generation' if name in active else 'Waiting for an existing geography generation'
                    if progress.get('stage') != stage:
                        progress.update(stage=stage, updated_at=support._now())
                        support._write_json(status_path, progress)
                    check_guard()
                    time.sleep(1)
                    active = _active_containers()
                check_guard()
                if guard is not None:
                    # The container that survived the coordinator may have
                    # finished the attempt while this worker was waiting.
                    output = reusable_attempt(values)
            if output is None:
                output = directory / ("attempt-" + uuid.uuid4().hex)
                output.mkdir(mode=0o700)
                progress.update(stage="Generating geography", updated_at=support._now())
                support._write_json(status_path, progress)
                with (directory / "generator.log").open("a") as log:
                    if guard is None:
                        _run_container(values, output, "mores-generation-" + ident, log)
                    else:
                        _run_container(values, output, "mores-generation-" + ident, log, guard=guard)
            check_guard()
            progress.update(stage="Validating generated world", updated_at=support._now())
            support._write_json(status_path, progress)
            metadata = _validate_output(output, values)
            progress.update(stage="Publishing world", verified_sha256=metadata["sha256"], updated_at=support._now())
            support._write_json(status_path, progress)
            if partial_publication:
                _publish(output, destination, resume=True)
            else:
                _publish(output, destination)
            progress.update(status="complete", stage="World ready", world=ident + "/world.npz",
                            elapsed_seconds=round(time.monotonic() - started, 2), updated_at=support._now())
            support._write_json(status_path, progress)
            return 0
        except GenerationPaused:
            progress.update(status="paused", stage="Generation paused; partial output retained",
                            elapsed_seconds=round(time.monotonic() - started, 2), updated_at=support._now())
            support._write_json(status_path, progress)
            return 2
        except Exception as exc:
            if isinstance(exc, GenerationError):
                message = str(exc)
            elif isinstance(exc, worldgen.WorldError):
                message = "The generated geography failed validation. Partial output is retained; retry creates a new world."
            elif isinstance(exc, HTTPException):
                message = str(exc.detail)
            else:
                message = f"Generation worker failed ({type(exc).__name__}). Partial output is retained; retry creates a new world."
            progress.update(status="failed", stage="Generation failed", error=message, updated_at=support._now())
            support._write_json(status_path, progress)
            return 1


def install_routes(router, workshop):
    service = Generations(workshop.root)

    @router.post("/generate")
    async def start(request: Request):
        return await run_in_threadpool(service.start, await _support()._body(request))

    @router.get("/generations")
    def jobs():
        return {"generations": service.jobs()[:30]}

    @router.get("/generations/{ident}")
    def job(ident: str):
        return service.job(ident)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-job", required=True)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    arguments = parser.parse_args()
    raise SystemExit(run_job(arguments.root, arguments.run_job))
