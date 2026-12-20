"""Queued MLX commands are offline, bounded, and clean up only their own child."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import signal
import subprocess
import sys
from types import ModuleType

from PIL import Image
import pytest

PATH = Path(__file__).resolve().parents[1] / 'integrations/comfyui/mores-native-film/runner.py'
SPEC = importlib.util.spec_from_file_location('film_queued_runner', PATH)
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


@pytest.mark.parametrize('script', ['fetch-ltx-dev.sh', 'fetch-ltx-lipdub.sh', 'fetch-kokoro.sh'])
def test_owner_fetch_verifies_existing_content_even_when_size_matches(script, tmp_path):
    source = (PATH.parents[3] / 'scripts/models' / script).read_text()
    verifier = re.search(r'^verify\(\) \{\n.*?^\}', source, re.MULTILINE | re.DOTALL)
    assert verifier, 'The owner fetch needs an isolated checksum check for existing and downloaded files'
    # Only this pure checksum function runs, never the owner download script.
    command = ['bash', '-c', verifier.group() + '\nverify "$1" "$2"', 'verify-only']
    artifact = tmp_path / 'synthetic weights with spaces'
    artifact.write_bytes(b'authentic synthetic fixture')
    expected = hashlib.sha256(artifact.read_bytes()).hexdigest()
    assert subprocess.run([*command, str(artifact), expected], capture_output=True, timeout=5).returncode == 0
    artifact.write_bytes(b'corrupted synthetic fixture')
    assert subprocess.run([*command, str(artifact), expected], capture_output=True, timeout=5).returncode != 0
    assert 'uvx ' not in source, 'Owner downloads must not execute an unpinned package helper'


@pytest.mark.parametrize(('script', 'expected'), [
    ('fetch-ltx-dev.sh', 'bd28c73e333581a81c4b3e2213051bfcce989fdb40682d22f062cf8b691455e2'),
    ('fetch-ltx-lipdub.sh', 'fc415b12cb639e78511bc264f85080c2f7b188e334c1d9fade76b310e2bc419c'),
])
def test_owner_ltx_fetch_pins_content(script, expected):
    source = (PATH.parents[3] / 'scripts/models' / script).read_text()
    assert expected in source, 'Pinned upstream LFS metadata must fix the accepted weight bytes'


def test_owner_kokoro_fetch_pins_every_artifact():
    source = (PATH.parents[3] / 'scripts/models/fetch-kokoro.sh').read_text()
    artifacts = re.findall(r'^  "([^|]+)\|(\d+)\|([a-f0-9]*)"', source, re.MULTILINE)
    assert len(artifacts) == 12
    assert all(re.fullmatch('[a-f0-9]{64}', digest) for _, _, digest in artifacts)
    assert artifacts[0][2] == '5abb01e2403b072bf03d04fde160443e209d7a0dad49a423be15196b9b43c17f'


@pytest.fixture(params=['fetch-ltx-dev.sh', 'fetch-ltx-lipdub.sh', 'fetch-kokoro.sh'])
def owner_fetch(request, tmp_path):
    """Run the shell workflow with tiny pins and a transport that cannot connect."""
    name = request.param
    source = (PATH.parents[3] / 'scripts/models' / name).read_text()
    payload = b'authentic synthetic fixture'
    digest = hashlib.sha256(payload).hexdigest()
    # Only pin data changes in the temporary copy; all shell control flow,
    # checksum commands and publication commands are the production code.
    source, substitutions = re.subn(r'\b[a-f0-9]{64}\b', digest, source)
    assert substitutions == (12 if name == 'fetch-kokoro.sh' else 1)
    script = tmp_path / name
    script.write_text(source)
    model_dir = tmp_path / 'synthetic model directory'
    if name == 'fetch-kokoro.sh':
        destinations = [model_dir / 'kokoro' / filename for filename in
                        re.findall(r'^  "([^|]+)\|', source, re.MULTILINE)]
    elif name == 'fetch-ltx-dev.sh':
        destinations = [model_dir / 'ltx-2.3-mlx/transformer-dev.safetensors']
    else:
        destinations = [model_dir / 'ltx-2.3-lipdub-lora/ltx-2.3-22b-ic-lora-dubit-0.9.safetensors']
    bins = tmp_path / 'bin'
    bins.mkdir()
    curl = bins / 'curl'
    curl.write_text('''#!/bin/bash
set -eu
printf 'called\\n' >> "$FETCH_CALLS"
while [[ $# -gt 0 ]]; do
  if [[ "$1" == --output ]]; then
    shift
    printf '%s' "$FETCH_RESPONSE" > "$1"
  fi
  shift
done
exit "$FETCH_EXIT"
''')
    curl.chmod(0o700)
    calls = tmp_path / 'curl-calls'

    def run(response=payload, exit_code=0):
        # Do not inherit credentials or installed model locations. curl is
        # always our stub; shasum, ln and mv are real system commands.
        return subprocess.run(['bash', str(script)], capture_output=True, text=True, timeout=10,
                              env={'PATH': f'{bins}:/usr/bin:/bin',
                                   'MORES_MODEL_DIR': str(model_dir), 'LTX_MODELS': str(model_dir),
                                   'FETCH_CALLS': str(calls), 'FETCH_RESPONSE': response.decode(),
                                   'FETCH_EXIT': str(exit_code)})

    return name, destinations, payload, calls, run


def test_owner_fetch_publishes_only_verified_content(owner_fetch):
    _, destinations, payload, calls, run = owner_fetch
    result = run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(calls.read_text().splitlines()) == len(destinations)
    for destination in destinations:
        assert destination.read_bytes() == payload
        assert not destination.with_name(destination.name + '.partial').exists()


def test_owner_fetch_accepts_existing_verified_files_without_transport(owner_fetch):
    _, destinations, payload, calls, run = owner_fetch
    for destination in destinations:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(payload)
    result = run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert not calls.exists()
    assert all(destination.read_bytes() == payload for destination in destinations)


@pytest.mark.parametrize('exit_code', [0, 22], ids=['checksum-failure', 'interrupted-transfer'])
def test_owner_fetch_failed_transfer_never_publishes(owner_fetch, exit_code):
    _, destinations, _, calls, run = owner_fetch
    result = run(b'corrupt synthetic response', exit_code)
    assert result.returncode != 0
    assert calls.read_text().splitlines() == ['called']
    assert all(not destination.exists() for destination in destinations)


@pytest.mark.parametrize('exit_code', [0, 22], ids=['checksum-failure', 'interrupted-transfer'])
def test_owner_fetch_failed_replacement_preserves_prior_file(owner_fetch, exit_code):
    name, destinations, _, calls, run = owner_fetch
    first = destinations[0]
    first.parent.mkdir(parents=True)
    sentinel = b'preexisting synthetic file'
    first.write_bytes(sentinel)
    result = run(b'corrupt synthetic response', exit_code)
    assert result.returncode != 0
    assert first.read_bytes() == sentinel
    # LTX refuses an invalid existing file before downloading. Kokoro repairs
    # existing files, but must retain them if the replacement fails.
    assert calls.exists() == (name == 'fetch-kokoro.sh')
    assert all(not destination.exists() for destination in destinations[1:])


def test_owner_fetch_existing_mismatch_obeys_replacement_policy(owner_fetch):
    name, destinations, payload, calls, run = owner_fetch
    first = destinations[0]
    first.parent.mkdir(parents=True)
    sentinel = b'preexisting synthetic file'
    first.write_bytes(sentinel)
    result = run()
    if name == 'fetch-kokoro.sh':
        assert result.returncode == 0, result.stdout + result.stderr
        assert all(destination.read_bytes() == payload for destination in destinations)
        assert len(calls.read_text().splitlines()) == len(destinations)
    else:
        assert result.returncode != 0
        assert first.read_bytes() == sentinel
        assert not calls.exists()


def test_local_installation_paths_can_be_configured_without_a_specific_workstation(tmp_path, monkeypatch):
    settings = {
        'MORES_MFLUX_PYTHON': 'MFLUX', 'MORES_KONTEXT_MODEL': 'KONTEXT',
        'MORES_LTX_EXECUTABLE': 'LTX', 'MORES_LTX_MODEL': 'LTX_MODEL',
        'MORES_GEMMA_MODEL': 'GEMMA', 'MORES_CONTROL_LORA': 'CONTROL_LORA',
    }
    for variable in settings:
        monkeypatch.setenv(variable, str(tmp_path / variable.lower()))
    spec = importlib.util.spec_from_file_location('configured_native_film', PATH)
    configured = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(configured)
    for variable, attribute in settings.items():
        assert getattr(configured, attribute) == tmp_path / variable.lower()


class Child:
    pid = 24680
    returncode = None

    def __init__(self, running=False, stubborn=False):
        self.running, self.stubborn = running, stubborn

    def poll(self):
        if not self.running:
            self.returncode = 0
        return self.returncode

    def wait(self, timeout):
        if self.stubborn:
            self.stubborn = False
            raise subprocess.TimeoutExpired('owned child', timeout)
        self.returncode = -15
        return self.returncode


@pytest.fixture
def environment(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, 'require_assets', lambda kind: None, raising=False)
    monkeypatch.setattr(runner, 'memory', lambda: {'pressure': 1, 'available_gib': 60, 'swap_mib': 100}, raising=False)
    monkeypatch.setattr(runner, 'sleep', lambda seconds: None, raising=False)
    picture = tmp_path / 'reference.png'
    Image.new('RGB', (32, 32), 'green').save(picture)
    calls, events = [], []

    def popen(command, **kwargs):
        calls.append((command, kwargs))
        events.append('spawn')
        output = Path(command[command.index('--output') + 1])
        if output.suffix == '.png':
            Image.new('RGB', (512, 288), 'red').save(output)
        else:
            output.write_bytes(b'video fixture')
        return Child()

    monkeypatch.setattr(runner, 'Popen', popen, raising=False)
    monkeypatch.setattr(runner, 'verify_video', lambda path, settings: events.append('verify-video'), raising=False)
    return {'root': tmp_path, 'image': picture.read_bytes(), 'calls': calls, 'events': events}


def execute(env, kind='image', interrupt=lambda: None, **options):
    settings = {'width': 512, 'height': 288, 'seed': 647,
                **({'steps': 12, 'guidance': 2.5} if kind == 'image' else {'frames': 121, 'fps': 24})}
    return runner.run(kind, env['image'], 'Fight prompt; $(literal)', settings, env['root'],
                      interrupt, lambda: env['events'].append('unload'), **options)


@pytest.mark.parametrize('kind', ['image', 'motion'])
def test_fixed_commands_run_offline_and_retain_real_outputs(environment, kind):
    output = execute(environment, kind)
    command, kwargs = environment['calls'][0]
    assert command[0] == str(runner.MFLUX if kind == 'image' else runner.LTX)
    assert '--low-ram' in command
    assert kwargs['start_new_session'] is True
    assert kwargs.get('shell', False) is False
    for key in ['HF_HUB_OFFLINE', 'TRANSFORMERS_OFFLINE', 'HF_HUB_DISABLE_TELEMETRY', 'UV_OFFLINE']:
        assert kwargs['env'][key] == '1'
    assert output.is_file()
    assert output.parent.parent == environment['root'] / 'mores/native-film'
    record = json.loads((output.parent / 'attempt.json').read_text())
    assert record['command'] == command and record['pid'] == Child.pid
    assert record['status'] == 'complete' and record['output_sha256']
    assert (output.parent / 'prompt.txt').read_text() == 'Fight prompt; $(literal)\n'
    assert environment['events'][:2] == ['unload', 'spawn']
    if kind == 'image':
        assert command[1] == str(PATH.with_name('kontext_reference.py'))
        assert command[command.index('--model') + 1] == str(runner.KONTEXT)
        assert command[command.index('--quantize') + 1] == '4'
        assert command[command.index('--mlx-cache-limit-gb') + 1] == '2'
        assert '--metadata' in command
    else:
        assert '--distilled' in command
        assert command[command.index('--model') + 1] == str(runner.LTX_MODEL)
        assert command[command.index('--gemma') + 1] == str(runner.GEMMA)
        assert environment['events'][-1] == 'verify-video'
    again = execute(environment, kind)
    assert again.parent != output.parent


def test_single_image_motion_command_anchors_without_lossy_input_compression(environment):
    output = execute(environment, 'motion')
    command, _ = environment['calls'][0]
    assert command == [str(runner.LTX), 'generate', '--distilled', '--low-ram',
                       '--model', str(runner.LTX_MODEL), '--gemma', str(runner.GEMMA),
                       '--image', str(output.parent / 'input.png'), '0', '1.0', '0',
                       '--prompt', 'Fight prompt; $(literal)',
                       '-W', '512', '-H', '288', '--frames', '121', '--frame-rate', '24',
                       '--seed', '647', '--output', str(output)]
    record = json.loads((output.parent / 'attempt.json').read_text())
    assert 'end_image_sha256' not in record
    assert not (output.parent / 'end-image.png').exists()


def test_motion_endpoint_is_retained_hashed_and_anchored_at_the_last_frame(environment):
    picture = io.BytesIO()
    Image.new('RGB', (32, 32), 'blue').save(picture, format='PNG')
    endpoint = picture.getvalue()
    output = execute(environment, 'motion', end_image=endpoint)
    command, _ = environment['calls'][0]
    image_flags = [index for index, value in enumerate(command) if value == '--image']
    assert len(image_flags) == 2
    first, last = image_flags
    assert command[first + 1:first + 5] == [str(output.parent / 'input.png'), '0', '1.0', '0']
    assert command[last + 1:last + 5] == [str(output.parent / 'end-image.png'), '120', '1.0', '0']
    assert (output.parent / 'end-image.png').read_bytes() == endpoint
    record = json.loads((output.parent / 'attempt.json').read_text())
    assert record['input_sha256'] == hashlib.sha256(environment['image']).hexdigest()
    assert record['end_image_sha256'] == hashlib.sha256(endpoint).hexdigest()
    assert record['command'] == command


@pytest.mark.parametrize('invalid', ['empty', 'broken_png', 'jpeg'])
def test_invalid_endpoint_refuses_before_unload_and_launch(environment, invalid):
    endpoint = b'' if invalid == 'empty' else b'\x89PNG\r\n\x1a\ninvalid'
    if invalid == 'jpeg':
        picture = io.BytesIO()
        Image.new('RGB', (32, 32), 'blue').save(picture, format='JPEG')
        endpoint = picture.getvalue()
    with pytest.raises((OSError, RuntimeError, ValueError)):
        execute(environment, 'motion', end_image=endpoint)
    assert environment['events'] == [] and environment['calls'] == []
    assert not (environment['root'] / 'mores/native-film').exists()


def test_endpoint_is_forbidden_for_image_generation(environment):
    with pytest.raises(ValueError, match='motion'):
        execute(environment, 'image', end_image=environment['image'])
    assert environment['events'] == [] and environment['calls'] == []


def test_control_video_selects_iclora_and_retains_exact_local_input(environment, monkeypatch):
    control = environment['root'] / 'control.mp4'
    control.write_bytes(b'local control fixture')
    monkeypatch.setattr(runner, 'require_control_assets', lambda: None, raising=False)
    monkeypatch.setattr(runner, 'verify_control_video', lambda path, settings: None, raising=False)
    output = execute(environment, 'motion', control_video=control)
    command, kwargs = environment['calls'][0]
    assert command[1] == 'ic-lora' and '--distilled' not in command
    assert command[command.index('--lora') + 1:command.index('--lora') + 3] == [str(runner.CONTROL_LORA), '1.0']
    assert command[command.index('--video-conditioning') + 1:command.index('--video-conditioning') + 3] == [str(output.parent / 'control.mp4'), '1.0']
    assert '--low-ram' in command and kwargs['env']['HF_HUB_OFFLINE'] == '1'
    assert (output.parent / 'control.mp4').read_bytes() == control.read_bytes()
    saved = json.loads((output.parent / 'attempt.json').read_text())
    assert saved['control_video_sha256'] == hashlib.sha256(control.read_bytes()).hexdigest()
    assert saved['control_lora_sha256'] == runner.CONTROL_SHA256
    assert saved['control_refine'] is False
    assert '--upsample-only' not in command and '--refine-steps' not in command


@pytest.mark.parametrize('refine', [False, True])
def test_control_refine_adds_only_fixed_flags_and_retains_effective_choice(environment, monkeypatch, refine):
    control = environment['root'] / 'control.mp4'
    control.write_bytes(b'local control fixture')
    monkeypatch.setattr(runner, 'require_control_assets', lambda: None)
    monkeypatch.setattr(runner, 'verify_control_video', lambda path, settings: None)
    output = execute(environment, 'motion', control_video=control, control_refine=refine)
    command, _ = environment['calls'][0]
    saved = json.loads((output.parent / 'attempt.json').read_text())
    baseline = runner.command('motion', saved['parameters'], output.parent,
                              'Fight prompt; $(literal)', control_video=output.parent / 'control.mp4')
    if refine:
        index = command.index('--upsample-only')
        assert command[index:index + 3] == ['--upsample-only', '--refine-steps', '3']
        assert command[:index] + command[index + 3:] == baseline
    else:
        assert command == baseline
    assert saved['control_refine'] is refine
    assert saved['status'] == 'complete' and saved['command'] == command
    assert saved['control_video_sha256'] == hashlib.sha256(control.read_bytes()).hexdigest()


@pytest.mark.parametrize('kind,refine,has_control,message', [
    ('image', True, False, 'motion'),
    ('image', True, True, 'motion'),
    ('motion', True, False, 'control video'),
    *[('motion', invalid, True, 'boolean') for invalid in [None, 0, 1, 'true', '', [], {}]],
])
def test_invalid_control_refine_fails_before_assets_unload_or_process(
        environment, monkeypatch, kind, refine, has_control, message):
    def forbidden(*args, **kwargs):
        raise AssertionError('invalid refinement reached an external boundary')
    for name in ['require_assets', 'require_control_assets', 'verify_control_video', 'Popen']:
        monkeypatch.setattr(runner, name, forbidden)
    control = environment['root'] / 'control.mp4' if has_control else None
    with pytest.raises(ValueError, match=message):
        execute(environment, kind, control_video=control, control_refine=refine)
    with pytest.raises(ValueError, match=message):
        runner.command(kind, {}, environment['root'], 'prompt',
                       control_video=control, control_refine=refine)
    assert environment['events'] == [] and environment['calls'] == []
    assert not (environment['root'] / 'mores/native-film').exists()


def test_missing_control_adapter_holds_before_model_unload_or_launch(environment, monkeypatch):
    monkeypatch.setattr(runner, 'CONTROL_LORA', environment['root'] / 'missing.safetensors', raising=False)
    with pytest.raises(RuntimeError, match='missing local control weights'):
        execute(environment, 'motion', control_video=environment['root'] / 'control.mp4')
    assert environment['events'] == [] and environment['calls'] == []


def test_changed_control_adapter_is_rejected(tmp_path, monkeypatch):
    path = tmp_path / 'fixture.safetensors'
    path.write_bytes(b'wrong adapter')
    monkeypatch.setattr(runner, 'CONTROL_LORA', path, raising=False)
    with pytest.raises(RuntimeError, match='control adapter hash'):
        runner.require_control_assets()


def test_control_video_is_not_an_image_edit_option(environment):
    with pytest.raises(ValueError, match='motion'):
        execute(environment, 'image', control_video=environment['root'] / 'control.mp4')
    assert environment['events'] == [] and environment['calls'] == []


@pytest.mark.parametrize('change', [dict(nb_frames='96'), dict(avg_frame_rate='25/1'), dict(width=320)])
def test_control_timing_or_aspect_mismatch_is_rejected(tmp_path, monkeypatch, change):
    video = dict(codec_type='video', width=512, height=288, nb_frames='97', avg_frame_rate='24/1')
    video.update(change)
    def run(command, **kwargs):
        return subprocess.CompletedProcess(command, 0, stdout=json.dumps({'streams':[video]}))
    monkeypatch.setattr(runner.subprocess, 'run', run)
    with pytest.raises(RuntimeError, match='control video'):
        runner.verify_control_video(tmp_path / 'control.mp4', dict(width=1024,height=576,frames=97,fps=24))


def test_missing_installed_assets_refuses_before_unload_or_launch(environment, monkeypatch):
    def missing(kind):
        raise RuntimeError('missing local weights; downloads disabled')
    monkeypatch.setattr(runner, 'require_assets', missing, raising=False)
    with pytest.raises(RuntimeError, match='missing local weights'):
        execute(environment)
    assert environment['calls'] == [] and environment['events'] == []


@pytest.mark.parametrize('reason', ['cancel', 'pressure', 'headroom', 'swap'])
def test_cancel_or_memory_guard_stops_only_its_owned_process_group(environment, monkeypatch, reason):
    child, signals = Child(running=True, stubborn=True), []
    monkeypatch.setattr(runner, 'Popen', lambda *args, **kwargs: child, raising=False)
    monkeypatch.setattr(runner, 'killpg', lambda pid, sig: signals.append((pid, sig)), raising=False)
    samples = iter([{'pressure': 1, 'available_gib': 60, 'swap_mib': 100},
                    {'pressure': 2 if reason == 'pressure' else 1,
                     'available_gib': 15 if reason == 'headroom' else 60,
                     'swap_mib': 357 if reason == 'swap' else 100}])
    monkeypatch.setattr(runner, 'memory', lambda: next(samples), raising=False)
    calls = []
    def interrupt():
        calls.append(True)
        if reason == 'cancel' and len(calls) > 1:
            raise RuntimeError('cancelled by queue')
    with pytest.raises(RuntimeError, match='cancelled|memory|swap'):
        execute(environment, interrupt=interrupt)
    assert signals == [(Child.pid, signal.SIGTERM), (Child.pid, signal.SIGKILL)]
    records = list((environment['root'] / 'mores/native-film').glob('*/attempt.json'))
    saved = json.loads(records[0].read_text())
    assert saved['status'] == 'stopped' and saved['reason']
    assert saved['pid'] == Child.pid


def test_zero_exit_without_a_real_output_is_not_success(environment, monkeypatch):
    monkeypatch.setattr(runner, 'Popen', lambda *args, **kwargs: Child(), raising=False)
    with pytest.raises(RuntimeError, match='completed output'):
        execute(environment)
    saved = json.loads(next((environment['root'] / 'mores/native-film').glob('*/attempt.json')).read_text())
    assert saved['status'] == 'stopped' and 'output_sha256' not in saved


def test_unsafe_admission_does_not_spawn(environment, monkeypatch):
    monkeypatch.setattr(runner, 'memory', lambda: {'pressure': 1, 'available_gib': 44, 'swap_mib': 100}, raising=False)
    with pytest.raises(RuntimeError, match='45 GiB'):
        execute(environment)
    assert environment['calls'] == []


@pytest.mark.parametrize('sample,allowed', [
    ({'pressure': 1, 'available_gib': 45, 'swap_mib': 100}, True),
    ({'pressure': 1, 'available_gib': 44.9, 'swap_mib': 100}, False),
    ({'pressure': 2, 'available_gib': 90, 'swap_mib': 100}, False),
    ({'pressure': 4, 'available_gib': 90, 'swap_mib': 100}, False),
])
def test_admission_limits_are_available_without_a_historical_film(sample, allowed):
    if allowed:
        runner.require_headroom(sample)
    else:
        with pytest.raises(RuntimeError, match='generation held'):
            runner.require_headroom(sample)


@pytest.mark.parametrize('sample,expected', [
    ({'pressure': 1, 'available_gib': 16, 'swap_mib': 356}, None),
    ({'pressure': 1, 'available_gib': 15.9, 'swap_mib': 100}, 'available memory'),
    ({'pressure': 1, 'available_gib': 30, 'swap_mib': 356.1}, 'swap grew'),
    ({'pressure': 2, 'available_gib': 60, 'swap_mib': 100}, 'memory pressure'),
    ({'pressure': 1, 'available_gib': 30, 'swap_mib': 50}, None),
])
def test_runtime_limits_use_numeric_memory_samples(sample, expected):
    reason = runner.guard_reason(sample, 100)
    if expected is None:
        assert reason is None
    else:
        assert expected in reason


def test_real_local_child_completes_without_an_archived_film(environment, monkeypatch):
    monkeypatch.setattr(runner, 'Popen', subprocess.Popen)

    def local_command(kind, settings, work, prompt, *args, **kwargs):
        return [sys.executable, '-c',
                'from PIL import Image; import sys; Image.new("RGB", (512, 288)).save(sys.argv[1])',
                str(work / 'output.png')]

    monkeypatch.setattr(runner, 'command', local_command)
    output = execute(environment)
    record = json.loads((output.parent / 'attempt.json').read_text())
    assert record['status'] == 'complete' and record['returncode'] == 0
    assert record['output_sha256'] == hashlib.sha256(output.read_bytes()).hexdigest()


@pytest.mark.parametrize('kind', ['image', 'motion'])
def test_real_asset_validation_rejects_missing_executable_and_incomplete_model(tmp_path, monkeypatch, kind):
    executable = tmp_path / 'installed-tool'
    model = tmp_path / 'local-model'
    model.mkdir()
    monkeypatch.setattr(runner, 'MFLUX' if kind == 'image' else 'LTX', executable)
    monkeypatch.setattr(runner, 'KONTEXT' if kind == 'image' else 'LTX_MODEL', model)
    with pytest.raises(RuntimeError, match='existing executable'):
        runner.require_assets(kind)
    executable.write_text('unused fixture')
    executable.chmod(0o700)
    with pytest.raises(RuntimeError, match='missing local weights'):
        runner.require_assets(kind)


def test_missing_shard_in_a_present_index_is_rejected(tmp_path):
    (tmp_path / 'model.safetensors.index.json').write_text(json.dumps({'weight_map': {'weight': 'missing.safetensors'}}))
    with pytest.raises(RuntimeError, match='missing local weights'):
        runner.require_index(tmp_path, 'model.safetensors.index.json')


def test_gemma_checks_actual_mlx_shards_when_a_legacy_index_names_other_files(tmp_path):
    (tmp_path / 'model.safetensors.index.json').write_text(json.dumps({
        'weight_map': {'weight': 'model-00003-of-00005.safetensors'}}))
    for number in [1, 2]:
        (tmp_path / f'model-{number:05d}-of-00002.safetensors').write_bytes(b'local fixture')
    runner.require_mlx_weights(tmp_path)


@pytest.mark.parametrize('defect', ['none', 'empty', 'missing_part'])
def test_gemma_rejects_missing_empty_or_incomplete_actual_shards(tmp_path, defect):
    if defect != 'none':
        (tmp_path / 'model-00001-of-00002.safetensors').write_bytes(b'' if defect == 'empty' else b'local fixture')
    with pytest.raises(RuntimeError, match='missing local weights|incomplete local MLX shards'):
        runner.require_mlx_weights(tmp_path)


def test_node_registration_loads_without_gpu_imports_and_exposes_only_fixed_inputs(monkeypatch):
    import builtins
    original_import = builtins.__import__
    def guarded_import(name, *args, **kwargs):
        if name.split('.')[0] in {'torch', 'numpy', 'comfy', 'comfy_api', 'folder_paths', 'mlx'}:
            raise AssertionError('GPU/runtime import during registration: ' + name)
        return original_import(name, *args, **kwargs)
    monkeypatch.setattr(builtins, '__import__', guarded_import)
    package = PATH.with_name('__init__.py')
    spec = importlib.util.spec_from_file_location('prepared_native_film', package, submodule_search_locations=[str(package.parent)])
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, 'prepared_native_film', module)
    spec.loader.exec_module(module)
    names = module.NODE_CLASS_MAPPINGS
    assert set(names) == {'MoresMLXKontext', 'MoresMLXLTX'}
    assert set(names['MoresMLXKontext'].INPUT_TYPES()['required']) == {'image', 'prompt', 'width', 'height', 'steps', 'guidance', 'seed'}
    assert set(names['MoresMLXLTX'].INPUT_TYPES()['required']) == {'image', 'motion', 'width', 'height', 'frames', 'fps', 'seed'}
    assert names['MoresMLXLTX'].INPUT_TYPES()['optional'] == {
        'end_image': ('IMAGE',), 'control_video': ('VIDEO',),
        'control_refine': ('BOOLEAN', {'default': False})}
    assert 'optional' not in names['MoresMLXKontext'].INPUT_TYPES()
    assert names['MoresMLXKontext'].RETURN_TYPES == ('IMAGE', 'STRING')
    assert names['MoresMLXLTX'].RETURN_TYPES == ('VIDEO', 'STRING')


def test_ltx_node_forwards_connected_endpoint_to_runner_and_keeps_it_optional(tmp_path, monkeypatch):
    package = PATH.with_name('__init__.py')
    spec = importlib.util.spec_from_file_location('native_film_endpoint', package, submodule_search_locations=[str(package.parent)])
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, 'native_film_endpoint', module)
    spec.loader.exec_module(module)
    for name in ['comfy', 'comfy.model_management', 'folder_paths', 'comfy_api', 'comfy_api.latest',
                 'comfy_api.latest._input_impl', 'comfy_api.latest._input_impl.video_types']:
        monkeypatch.setitem(sys.modules, name, ModuleType(name))
    management = sys.modules['comfy.model_management']
    management.throw_exception_if_processing_interrupted = lambda: None
    sys.modules['folder_paths'].get_output_directory = lambda: str(tmp_path)
    sys.modules['comfy_api.latest._input_impl.video_types'].VideoFromFile = lambda path: ('video', path)
    start, end = object(), object()
    monkeypatch.setattr(module, 'image_png', lambda image: b'start' if image is start else b'end')
    calls = []
    def run(*args, **kwargs):
        calls.append((args, kwargs))
        return tmp_path / 'result.mp4'
    monkeypatch.setattr(module.runner, 'run', run)
    node = module.MoresMLXLTX()
    result = node.generate(start, 'move', 512, 288, 121, 24, 647, end_image=end)
    args, kwargs = calls[0]
    assert args[:3] == ('motion', b'start', 'move')
    assert args[3]['frames'] == 121
    assert kwargs['end_image'] == b'end'
    assert kwargs['control_refine'] is False
    assert result == (('video', str(tmp_path / 'result.mp4')), str(tmp_path / 'result.mp4'))
    node.generate(start, 'move', 512, 288, 121, 24, 647)
    assert calls[1][1]['end_image'] is None
    control = object()
    control_path = tmp_path / 'control.mp4'
    monkeypatch.setattr(module, 'control_video_path', lambda video: control_path if video is control else None)
    node.generate(start, 'move', 512, 288, 97, 24, 647, control_video=control)
    assert calls[2][1]['control_video'] == control_path
    assert calls[2][1]['end_image'] is None
    assert calls[2][1]['control_refine'] is False
    node.generate(start, 'move', 512, 288, 97, 24, 647,
                  control_video=control, control_refine=True)
    assert calls[3][1]['control_refine'] is True
    assert calls[3][1]['control_video'] == control_path


@pytest.mark.parametrize('kind,refine,control,message', [
    ('image', True, object(), 'motion'),
    ('motion', True, None, 'control video'),
    ('motion', 'true', object(), 'boolean'),
])
def test_invalid_node_refinement_stops_before_image_or_video_access(monkeypatch, kind, refine, control, message):
    package = PATH.with_name('__init__.py')
    spec = importlib.util.spec_from_file_location('native_film_refine', package,
                                                 submodule_search_locations=[str(package.parent)])
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, 'native_film_refine', module)
    spec.loader.exec_module(module)
    def forbidden(*args, **kwargs):
        raise AssertionError('invalid refinement reached image or video access')
    monkeypatch.setattr(module, 'image_png', forbidden)
    monkeypatch.setattr(module, 'control_video_path', forbidden)
    with pytest.raises(ValueError, match=message):
        module.execute(kind, object(), 'prompt', {}, control_video=control, control_refine=refine)


@pytest.mark.parametrize('source,trim,allowed', [
    ('/local/control.mp4', (0, 0), True),
    ('/local/control.mp4', (1, 0), False),
    ('/local/control.mp4', (0, 3), False),
    (None, (0, 0), False),
])
def test_control_node_uses_only_untrimmed_file_without_loading_frames(monkeypatch, source, trim, allowed):
    package = PATH.with_name('__init__.py')
    spec = importlib.util.spec_from_file_location('native_film_control', package, submodule_search_locations=[str(package.parent)])
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, 'native_film_control', module)
    spec.loader.exec_module(module)
    for name in ['comfy_api', 'comfy_api.latest', 'comfy_api.latest._input_impl',
                 'comfy_api.latest._input_impl.video_types']:
        monkeypatch.setitem(sys.modules, name, ModuleType(name))
    class Video:
        def get_stream_source(self): return source
        def get_active_trim_window(self): return trim
        def get_components(self): raise AssertionError('must not load all frames')
    sys.modules['comfy_api.latest._input_impl.video_types'].VideoFromFile = Video
    if allowed:
        assert module.control_video_path(Video()) == Path(source)
    else:
        with pytest.raises(ValueError, match='untrimmed LoadVideo'):
            module.control_video_path(Video())
