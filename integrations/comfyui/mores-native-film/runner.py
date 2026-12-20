"""Fixed offline film commands and their retained, guarded subprocess attempts."""
from datetime import datetime, timezone
import hashlib
import io
import json
import math
import os
from os import killpg
from pathlib import Path
import re
import shutil
import signal
import subprocess
from subprocess import Popen
import sys
import tempfile
from time import monotonic, sleep

MFLUX = Path(os.environ.get('MORES_MFLUX_PYTHON', sys.executable)).expanduser()
KONTEXT_ENTRY = Path(__file__).with_name('kontext_reference.py')
KONTEXT = Path(os.environ.get('MORES_KONTEXT_MODEL', Path.home() / '.cache/huggingface/hub/models--black-forest-labs--FLUX.1-Kontext-dev/snapshots/24e9dedc4ef646698dc8eb4e18ae2cec3c9fea0d')).expanduser()
LTX = Path(os.environ.get('MORES_LTX_EXECUTABLE', shutil.which('ltx-2-mlx') or 'ltx-2-mlx')).expanduser()
LTX_MODEL = Path(os.environ.get('MORES_LTX_MODEL', Path.home() / 'ltx-models/ltx-2.3-mlx')).expanduser()
GEMMA = Path(os.environ.get('MORES_GEMMA_MODEL', Path.home() / 'ltx-models/gemma-3-12b-it-4bit')).expanduser()
CONTROL_LORA = Path(os.environ.get('MORES_CONTROL_LORA', Path.home() / 'ltx-models/ltx-2.3-union-control/ltx-2.3-22b-ic-lora-union-control-ref0.5.safetensors')).expanduser()
CONTROL_SHA256 = '149e34b148e15f6fea8b0a86e949264f6ed47183a073b30683b5e851a6b9d3f1'
OFFLINE = {name: '1' for name in ('HF_HUB_OFFLINE', 'TRANSFORMERS_OFFLINE', 'HF_HUB_DISABLE_TELEMETRY', 'UV_OFFLINE')}


def require_headroom(sample):
    """Admit heavy work only at normal pressure with 45 GiB available."""
    if sample['pressure'] != 1 or sample['available_gib'] < 45:
        raise RuntimeError('generation held: normal memory pressure and at least 45 GiB available are required')


def guard_reason(sample, baseline_swap_mib):
    """Keep the existing runtime limits local to the retained film runner."""
    if sample['pressure'] != 1:
        return f"memory pressure level {sample['pressure']}"
    if sample['available_gib'] < 16:
        return f"available memory {sample['available_gib']:g} GiB is below 16 GiB"
    growth = sample['swap_mib'] - baseline_swap_mib
    if growth > 256:
        return f'swap grew by {growth:.2f} MiB'
    return None


def require_files(root, names):
    for name in names:
        path = root / name
        if not path.is_file() or path.stat().st_size == 0:
            raise RuntimeError('missing local weights or model files; downloads disabled: ' + str(path))


def require_index(root, index):
    require_files(root, [index])
    names = set(json.loads((root / index).read_text())['weight_map'].values())
    if not names or any(Path(name).name != name for name in names):
        raise RuntimeError('invalid local model shard index')
    require_files(root, names)


def require_mlx_weights(root):
    """mlx_lm.load_model reads model*.safetensors, not the optional HF index."""
    files = sorted(root.glob('model*.safetensors'))
    if not files:
        raise RuntimeError('missing local weights; downloads disabled: ' + str(root))
    require_files(root, [path.name for path in files])
    numbered = {}
    for path in files:
        match = re.fullmatch(r'model-(\d+)-of-(\d+)\.safetensors', path.name)
        if match:
            part, total = map(int, match.groups())
            numbered.setdefault(total, set()).add(part)
    for total, parts in numbered.items():
        if total < 1 or parts != set(range(1, total + 1)):
            raise RuntimeError('incomplete local MLX shards: ' + str(root))


def require_assets(kind):
    executable = MFLUX if kind == 'image' else LTX
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise RuntimeError('existing executable is required: ' + str(executable))
    if kind == 'image':
        require_files(KONTEXT_ENTRY.parent, [KONTEXT_ENTRY.name])
        require_files(KONTEXT, ['model_index.json', 'flux1-kontext-dev.safetensors', 'ae.safetensors',
                               'text_encoder/config.json', 'text_encoder/model.safetensors',
                               'text_encoder_2/config.json', 'transformer/config.json',
                               'vae/config.json', 'vae/diffusion_pytorch_model.safetensors',
                               'tokenizer/merges.txt', 'tokenizer/vocab.json', 'tokenizer/tokenizer_config.json',
                               'tokenizer_2/tokenizer.json', 'tokenizer_2/spiece.model', 'tokenizer_2/tokenizer_config.json'])
        require_index(KONTEXT / 'text_encoder_2', 'model.safetensors.index.json')
        require_index(KONTEXT / 'transformer', 'diffusion_pytorch_model.safetensors.index.json')
    else:
        require_files(LTX_MODEL, ['config.json', 'embedded_config.json', 'split_model.json',
                                 'transformer-distilled-1.1.safetensors', 'connector.safetensors',
                                 'vae_encoder.safetensors', 'vae_decoder.safetensors',
                                 'audio_vae.safetensors', 'vocoder.safetensors',
                                 'spatial_upscaler_x2_v1_1.safetensors', 'spatial_upscaler_x2_v1_1_config.json'])
        require_files(GEMMA, ['config.json', 'tokenizer.json', 'tokenizer_config.json'])
        # Quantization can leave the original five-shard index beside the actual
        # two-shard MLX pack. Match the installed loader's glob, not that index.
        require_mlx_weights(GEMMA)


def memory():
    import psutil
    pressure = int(subprocess.check_output(['/usr/sbin/sysctl', '-n', 'kern.memorystatus_vm_pressure_level'], text=True))
    swap = subprocess.check_output(['/usr/sbin/sysctl', '-n', 'vm.swapusage'], text=True)
    used, unit = re.search(r'used = ([0-9.]+)([MGT])', swap).groups()
    return {'pressure': pressure, 'available_gib': psutil.virtual_memory().available / 2**30,
            'swap_mib': float(used) * {'M': 1, 'G': 1024, 'T': 1024**2}[unit]}


def validate(kind, prompt, settings):
    if kind not in {'image', 'motion'} or not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 65536:
        raise ValueError('requires an image or motion job with a nonempty bounded prompt')
    rules = {'width': (256, 1280, 16 if kind == 'image' else 32),
             'height': (256, 1280 if kind == 'image' else 768, 16 if kind == 'image' else 32),
             'seed': (0, 2**32 - 1, 1)}
    rules.update({'steps': (1, 50, 1)} if kind == 'image' else {'frames': (9, 241, 1), 'fps': (8, 30, 1)})
    expected = set(rules) | ({'guidance'} if kind == 'image' else set())
    if set(settings) != expected:
        raise ValueError('unexpected or missing node parameters')
    for name, (minimum, maximum, multiple) in rules.items():
        value = settings[name]
        if type(value) is not int or not minimum <= value <= maximum or value % multiple:
            raise ValueError('invalid node parameter: ' + name)
    if kind == 'image':
        value = settings['guidance']
        if not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 10:
            raise ValueError('invalid guidance')
    elif settings['frames'] % 8 != 1:
        raise ValueError('LTX frames must be 8n+1')


def validate_control_refine(kind, control_refine, control_video):
    if type(control_refine) is not bool:
        raise ValueError('control_refine must be a boolean')
    if control_refine and kind != 'motion':
        raise ValueError('control refinement is supported only for motion generation')
    if control_refine and control_video is None:
        raise ValueError('control refinement requires a control video')


def require_control_assets():
    if not CONTROL_LORA.is_file():
        raise RuntimeError('missing local control weights; downloads disabled')
    with CONTROL_LORA.open('rb') as source:
        if hashlib.file_digest(source, 'sha256').hexdigest() != CONTROL_SHA256:
            raise RuntimeError('control adapter hash differs from the pinned model')


def verify_control_video(path, settings):
    result = subprocess.run(['ffprobe', '-v', 'error', '-show_streams', '-of', 'json', str(path)],
                            capture_output=True, text=True, check=True, timeout=60)
    video = next(stream for stream in json.loads(result.stdout)['streams'] if stream['codec_type'] == 'video')
    if (video['avg_frame_rate'] != str(settings['fps']) + '/1'
            or int(video.get('nb_frames', 0)) != settings['frames']
            or video['width'] * settings['height'] != video['height'] * settings['width']
            or video['width'] > settings['width'] or video['height'] > settings['height']):
        raise RuntimeError('control video must match the frame count, rate and aspect of the requested motion')
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(path), '-map', '0:v:0', '-f', 'null', '-'],
                   capture_output=True, text=True, check=True, timeout=60)


def command(kind, settings, work, prompt, end_image=None, control_video=None, control_refine=False):
    validate_control_refine(kind, control_refine, control_video)
    source, output = work / 'input.png', work / ('output.png' if kind == 'image' else 'output.mp4')
    if kind == 'image':
        return [str(MFLUX), str(KONTEXT_ENTRY), '--model', str(KONTEXT), '--image-path', str(source),
                '--prompt-file', str(work / 'prompt.txt'), '--width', str(settings['width']),
                '--height', str(settings['height']), '--steps', str(settings['steps']), '--quantize', '4',
                '--low-ram', '--mlx-cache-limit-gb', '2', '--guidance', str(settings['guidance']),
                '--seed', str(settings['seed']), '--metadata', '--output', str(output)]
    # CRF 0 skips LTX's lossy H.264 round trip before anchor preprocessing.
    images = ['--image', str(source), '0', '1.0', '0']
    if end_image is not None:
        images.extend(['--image', str(end_image), str(settings['frames'] - 1), '1.0', '0'])
    mode = ['generate', '--distilled'] if control_video is None else [
        'ic-lora', '--lora', str(CONTROL_LORA), '1.0', '--video-conditioning', str(control_video), '1.0']
    if control_refine:
        mode.extend(['--upsample-only', '--refine-steps', '3'])
    return [str(LTX), *mode, '--low-ram', '--model', str(LTX_MODEL), '--gemma', str(GEMMA),
            *images, '--prompt', prompt, '-W', str(settings['width']), '-H', str(settings['height']),
            '--frames', str(settings['frames']), '--frame-rate', str(settings['fps']),
            '--seed', str(settings['seed']), '--output', str(output)]


def verify_png(content, size=None):
    from PIL import Image
    with Image.open(io.BytesIO(content)) as image:
        if image.format != 'PNG' or (size and image.size != size):
            raise RuntimeError('image output has the wrong format or dimensions')
        image.verify()
    with Image.open(io.BytesIO(content)) as image:
        image.load()


def verify_video(path, settings):
    result = subprocess.run(['ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(path)],
                            capture_output=True, text=True, check=True, timeout=60)
    probe = json.loads(result.stdout)
    streams = probe['streams']
    if not {'video', 'audio'} <= {stream['codec_type'] for stream in streams}:
        raise RuntimeError('LTX output requires picture and scene audio')
    video = next(stream for stream in streams if stream['codec_type'] == 'video')
    if (video['width'], video['height']) != (settings['width'], settings['height']):
        raise RuntimeError('LTX output dimensions differ')
    if float(probe['format']['duration']) < (settings['frames'] - 1) / settings['fps']:
        raise RuntimeError('LTX output is shorter than the requested shot')
    return probe


def save(path, record):
    temporary = path.with_suffix('.partial')
    temporary.write_text(json.dumps(record, indent=2) + '\n')
    temporary.replace(path)


def stop_child(process):
    if process.poll() is not None:
        return
    try:
        killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        try:
            killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=10)


def run(kind, image, prompt, settings, output_root, check_interrupt, unload_models, *, end_image=None,
        control_video=None, control_refine=False):
    """Called only by an executing queue node; callbacks never target another job."""
    validate_control_refine(kind, control_refine, control_video)
    validate(kind, prompt, settings)
    if control_video is not None:
        if kind != 'motion':
            raise ValueError('control video is supported only for motion generation')
        require_control_assets()
        control_video = Path(control_video)
        verify_control_video(control_video, settings)
    if end_image is not None:
        if kind != 'motion':
            raise ValueError('an end image is supported only for motion generation')
        verify_png(end_image)
    require_assets(kind)
    verify_png(image)
    check_interrupt()
    parent = Path(output_root) / 'mores/native-film'
    parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=kind + '-' + datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-'), dir=parent))
    (work / 'input.png').write_bytes(image)
    (work / 'prompt.txt').write_text(prompt + '\n')
    endpoint = work / 'end-image.png' if end_image is not None else None
    if endpoint is not None:
        endpoint.write_bytes(end_image)
    control = None
    control_sha = None
    if control_video is not None:
        with control_video.open('rb') as source:
            control_sha = hashlib.file_digest(source, 'sha256').hexdigest()
        control = work / 'control.mp4'
        shutil.copy2(control_video, control)
        with control.open('rb') as source:
            if hashlib.file_digest(source, 'sha256').hexdigest() != control_sha:
                raise RuntimeError('control video changed while retaining the input')
    args = command(kind, settings, work, prompt, endpoint, control, control_refine=control_refine)
    output = Path(args[-1])
    ledger = work / 'attempt.json'
    record = {'kind': kind, 'status': 'prepared', 'command': args, 'parameters': settings,
              'control_refine': control_refine,
              'input_sha256': hashlib.sha256(image).hexdigest(), 'offline_environment': OFFLINE,
              'started_at': datetime.now(timezone.utc).isoformat(), 'visual_review': 'pending'}
    if end_image is not None:
        record['end_image_sha256'] = hashlib.sha256(end_image).hexdigest()
    if control is not None:
        record.update(control_video_sha256=control_sha, control_lora_sha256=CONTROL_SHA256)
    save(ledger, record)
    process = None
    try:
        unload_models()
        before = memory()
        record['memory_before'] = before
        save(ledger, record)
        require_headroom(before)
        with (work / 'model.log').open('xb') as log:
            process = Popen(args, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                            env={**os.environ, **OFFLINE, 'PYTHONUNBUFFERED': '1'})
        record.update(pid=process.pid, status='running')
        save(ledger, record)
        deadline = monotonic() + 3600
        while process.poll() is None:
            check_interrupt()
            row = memory()
            record['last_memory'] = row
            save(ledger, record)
            with (work / 'memory.jsonl').open('a') as stream:
                stream.write(json.dumps({'at': datetime.now(timezone.utc).isoformat(), **row}) + '\n')
            reason = guard_reason(row, before['swap_mib'])
            if reason:
                raise RuntimeError(reason)
            if monotonic() >= deadline:
                raise RuntimeError('native film attempt exceeded its one-hour limit')
            sleep(1)
        check_interrupt()
        if process.returncode != 0 or not output.is_file() or not output.stat().st_size:
            raise RuntimeError('model did not produce a completed output; inspect the retained model.log')
        if kind == 'image':
            verify_png(output.read_bytes(), (settings['width'], settings['height']))
        else:
            record['probe'] = verify_video(output, settings)
        with output.open('rb') as stream:
            record['output_sha256'] = hashlib.file_digest(stream, 'sha256').hexdigest()
        record.update(status='complete', returncode=process.returncode, finished_at=datetime.now(timezone.utc).isoformat())
        save(ledger, record)
        return output
    except BaseException as error:
        if process is not None:
            stop_child(process)
        record.update(status='stopped', reason=str(error), returncode=process.returncode if process else None,
                      finished_at=datetime.now(timezone.utc).isoformat())
        save(ledger, record)
        raise
