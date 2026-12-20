"""reference selection for character-locked scene keyframes (plan 026).

every shot of a spoken scene renders as a Kontext edit of ONE reference
image — a cast member's canonical portrait, a prop sheet, or the set
master — so faces, objects and the room cannot drift between cuts.
"""

from mores.scenecast import build_prompt, pick_reference
from types import SimpleNamespace

import pytest


def test_kontext_batch_uses_configured_executable(monkeypatch, tmp_path):
    import runpy
    executable = tmp_path / "mflux-generate-kontext"
    monkeypatch.setenv("MORES_MFLUX_EXECUTABLE", str(executable))
    module = runpy.run_path("scripts/kontext_keyframes.py")
    assert str(module["MFLUX"]) == str(executable)


def test_blueprints_write_to_configured_comfy_installation(monkeypatch, tmp_path):
    import json
    import runpy
    from pathlib import Path
    root = tmp_path / "comfyui"
    monkeypatch.setenv("MORES_COMFYUI_ROOT", str(root))
    written = {}
    # Capture writes so even a regression cannot touch a real ComfyUI install.
    monkeypatch.setattr(Path, "write_text", lambda path, text, **kw: written.update({path: json.loads(text)}))
    monkeypatch.setattr(Path, "mkdir", lambda *args, **kw: None)
    runpy.run_path("workflows/build_blueprints.py")
    assert len(written) == 3
    assert all(path.is_relative_to(root / "user/default/workflows") for path in written)
    assert all(graph["nodes"] for graph in written.values())


def test_scene_graph_uses_configured_comfy_installation(monkeypatch, tmp_path):
    import json
    import runpy
    import sys
    from pathlib import Path
    root = tmp_path / "comfyui"
    root.mkdir()
    film = tmp_path / "film"
    film.mkdir()
    (film / "film.json").write_text(json.dumps({"title": "Fixture scene", "scene_refs": {
        "cast": {}, "set": {"ref": "set.png", "same": "same room"}}}))
    (film / "storyboard.json").write_text(json.dumps({"acts": []}))
    (film / "set.png").write_bytes(b"fixture image")
    monkeypatch.setenv("MORES_COMFYUI_ROOT", str(root))
    monkeypatch.setattr(sys, "argv", ["build_scene.py", str(film)])
    mkdir = Path.mkdir

    def safe_mkdir(path, *args, **kwargs):
        assert path.is_relative_to(tmp_path), "must not write to a real installation"
        return mkdir(path, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", safe_mkdir)
    runpy.run_path("workflows/build_scene.py")
    assert list((root / "user/default/workflows/mores/scenes").glob("*.json"))
    assert list((root / "input").glob("*.png"))

CAST = {
    "VLUTHU": {
        "ref": "cast/vluthu.png",
        "same": "this exact same woman, identical face and robe,",
        "desc": "a stern woman in her 40s in a rust-red robe",
        "short": "the lady",
    },
    "STURAFI": {
        "ref": "cast/sturafi.png",
        "same": "this exact same man, identical face, beard and armor,",
        "desc": "a broad grey-bearded man in silver armor",
        "short": "the lord",
    },
}
PROPS = {"tablet": {"ref": "cast/tablet.png",
                    "same": "this exact same clay tablet,"}}
SET = {"ref": "cast/hall.png", "same": "this exact same hall,"}


def _pick(scene, line=""):
    return pick_reference(scene, line, CAST, PROPS, SET)


def test_first_mentioned_wins_even_over_the_speaker():
    # a reaction shot: the speaker is off-screen, the frame belongs to
    # whoever the prose names first
    scene = "Close-up on STURAFI's face as he watches VLUTHU examine it."
    assert _pick(scene, "VLUTHU: Regret does not rebuild walls.") \
        is CAST["STURAFI"]


def test_prop_named_first_beats_a_cast_mention():
    scene = "Close-up on the clay pact-tablet, bearing STURAFI's ring-seal."
    assert _pick(scene, "VLUTHU: Fifteen more followed.") is PROPS["tablet"]


def test_cast_named_first_beats_a_later_prop_word():
    scene = "VLUTHU's hand hovers over the tablet."
    assert _pick(scene, "NARRATOR: She hesitated.") is CAST["VLUTHU"]


PAIR = {"ref": "cast/pair.png", "same": "these exact two people, now:"}


def test_two_shot_uses_the_pair_sheet_when_given():
    # single-reference conditioning locks one face and lets the other
    # drift; a stitched two-portrait sheet locks both
    scene = "Close-up on STURAFI's face as he watches VLUTHU."
    assert pick_reference(scene, "", CAST, PROPS, SET, pair=PAIR) is PAIR


def test_pair_sheet_never_steals_a_single_character_shot():
    scene = "Close on VLUTHU's face."
    assert pick_reference(scene, "", CAST, PROPS, SET, pair=PAIR) \
        is CAST["VLUTHU"]


def test_wide_two_shot_uses_the_set():
    scene = "Wide shot: VLUTHU and STURAFI stand opposite each other."
    assert _pick(scene, "VLUTHU: Then let it hold.") is SET


def test_wide_single_character_keeps_the_character():
    scene = "Wide shot: VLUTHU stands at the window."
    assert _pick(scene, "NARRATOR: Eleven years passed.") is CAST["VLUTHU"]


def test_prop_shot_uses_the_prop_sheet():
    scene = "Close-up on the clay pact-tablet, red wax pristine."
    assert _pick(scene, "NARRATOR: The seal held.") is PROPS["tablet"]


def test_empty_shot_falls_back_to_the_set():
    scene = "Dusk light slants through the great window."
    assert _pick(scene, "NARRATOR: The hall smelled of pine.") is SET


def test_prompt_substitutes_subject_and_others():
    scene = "VLUTHU's face hardens as STURAFI approaches."
    prompt = build_prompt(scene, CAST["VLUTHU"], CAST, "Cinematic still.")
    assert "VLUTHU" not in prompt and "STURAFI" not in prompt
    assert "this exact same woman, identical face and robe," in prompt
    assert "a broad grey-bearded man in silver armor" in prompt
    assert prompt.endswith("Cinematic still.")


def test_prop_subject_shrinks_cast_to_epithets():
    # a full description inside a prop shot gets PAINTED onto the prop
    # (sturafi's portrait rendered into his wax seal) — names shrink to
    # epithets there instead
    scene = "Close-up on the tablet, bearing STURAFI's ring-seal."
    prompt = build_prompt(scene, PROPS["tablet"], CAST, "Tail.",
                          minor_cast=True)
    assert "the lord's ring-seal" in prompt
    assert "grey-bearded" not in prompt


def test_prompt_handles_possessives_and_set_subject():
    scene = "Wide shot: VLUTHU's braid swings as she turns."
    prompt = build_prompt(scene, SET, CAST, "Tail.")
    assert prompt.startswith("this exact same hall,")
    assert "a stern woman in her 40s in a rust-red robe's braid" in prompt


@pytest.mark.parametrize('script,folder', [
    ('qc_keyframes.py', 'keyframes'), ('ground_motion.py', 'keyframes'),
    ('keyframes.py', 'keyframes'), ('collect_keyframes.py', 'keyframes'),
    ('motion_clips.py', 'clips'), ('kontext_keyframes.py', 'keyframes'),
    ('ltx_clips.py', 'clips'), ('assemble_documentary.py', 'segments'),
    ('lipdub_scene.py', 'lipdub'), ('../workflows/build_scene.py', None),
])
@pytest.mark.parametrize('hazard', ['traversal', 'file-symlink', 'directory-symlink'])
def test_film_stages_reject_unsafe_artifacts_before_side_effects(monkeypatch, tmp_path, script, folder, hazard):
    import json
    from pathlib import Path
    import runpy
    import subprocess
    import sys
    import urllib.request

    if folder is None and hazard != 'traversal':
        pytest.skip('Workflow output is in an explicitly selected ComfyUI root, checked separately')
    film = tmp_path / 'film'
    film.mkdir()
    for directory in ('keyframes', 'clips', 'segments', 'lipdub', 'clips-mute', 'audio'):
        (film / directory).mkdir()
    outside = tmp_path / 'outside.png'
    outside.write_bytes(b'outside sentinel')
    name = '../../outside' if hazard == 'traversal' else 'unsafe'
    suffix = '-v.mp4' if folder == 'segments' else '.dubbed-from' if folder == 'lipdub' else '.png' if folder == 'keyframes' else '.mp4'
    if hazard == 'file-symlink':
        (film / folder / (name + suffix)).symlink_to(outside)
    elif hazard == 'directory-symlink':
        (film / folder).rmdir()
        (film / folder).symlink_to(tmp_path, target_is_directory=True)
    verdict = {'verdict': 'fail', 'problems': [{'kind': 'mismatch', 'detail': 'synthetic'}]}
    shots = [{'name': n, 'scene': 'Synthetic river', 'motion': 'Still water',
              'line': 'Synthetic narration', 'start': 0, 'seconds': 1, 'qc': verdict}
             for n in ('safe-first', name)]
    board = film / 'storyboard.json'
    board.write_text(json.dumps({'acts': [{'index': 0, 'seconds': 2, 'shots': shots}]}))
    original_board = board.read_bytes()
    safe = film / 'keyframes/safe-first.png'
    safe.write_bytes(b'safe sentinel')
    (film / 'reference.png').write_bytes(b'synthetic reference')
    manifest = film / 'film.json'
    manifest.write_text(json.dumps({'title': 'Synthetic film', 'scene_refs': {
        'cast': {}, 'set': {'ref': 'reference.png', 'description': 'A river'}},
        'lipsync': {name: 'Synthetic speaker'}}))
    def forbidden(*args, **kwargs):
        pytest.fail('Unsafe artifact reached a service or renderer')
    monkeypatch.setattr(urllib.request.OpenerDirector, 'open', forbidden)
    monkeypatch.setattr(subprocess, 'run', forbidden)
    args = [script, '--film-dir', str(film)]
    if script in ('keyframes.py', 'motion_clips.py'):
        args += ['--run-id', '1', '--shots', str(board)]
    elif script == 'assemble_documentary.py':
        args += ['--run-id', '1', '--storyboard', str(board)]
    elif script in ('kontext_keyframes.py', 'lipdub_scene.py'):
        args += ['--film', str(manifest)]
    elif script == 'qc_keyframes.py':
        args += ['--reroll']
    elif folder is None:
        comfy = tmp_path / 'comfy'
        comfy.mkdir()
        monkeypatch.setenv('MORES_COMFYUI_ROOT', str(comfy))
        args = [script, str(film)]
    monkeypatch.setattr(sys, 'argv', args)
    with pytest.raises(ValueError, match='artifact'):
        module = runpy.run_path(str(Path('scripts') / script))
        if folder is not None:
            module['main']()
    assert outside.read_bytes() == b'outside sentinel'
    assert safe.read_bytes() == b'safe sentinel'
    assert board.read_bytes() == original_board


def test_motion_collection_rejects_saved_queue_name_before_network(monkeypatch, tmp_path):
    import json
    import runpy
    import sys
    import urllib.request

    (tmp_path / 'keyframes').mkdir()
    (tmp_path / 'keyframes/section-00.png').write_bytes(b'synthetic frame')
    (tmp_path / 'queue.json').write_text(json.dumps({'../../outside': 'synthetic-prompt'}))
    monkeypatch.setattr(sys, 'argv', ['motion_clips.py', '--run-id', '1', '--film-dir', str(tmp_path), '--collect-only'])
    monkeypatch.setattr(urllib.request.OpenerDirector, 'open', lambda *a, **k: pytest.fail('unsafe queue reached network'))
    with pytest.raises(ValueError, match='artifact'):
        runpy.run_path('scripts/motion_clips.py')['main']()


@pytest.mark.parametrize('hazard', ['sheet-file', 'input-directory', 'workflow-file', 'workflow-directory'])
def test_scene_workflow_rejects_redirected_destinations_before_copy(monkeypatch, tmp_path, hazard):
    import json
    import runpy
    import sys

    root, film, outside = (tmp_path / name for name in ('comfy', 'film', 'outside'))
    root.mkdir()
    film.mkdir()
    outside.mkdir()
    victim = outside / 'sentinel'
    victim.write_bytes(b'sentinel')
    (film / 'reference.png').write_bytes(b'synthetic reference')
    (film / 'film.json').write_text(json.dumps({'title': 'Synthetic film', 'scene_refs': {
        'cast': {}, 'set': {'ref': 'reference.png', 'same': 'same river'}}}))
    (film / 'storyboard.json').write_text(json.dumps({'acts': []}))
    if hazard == 'sheet-file':
        (root / 'input').mkdir()
        (root / 'input/synthetic-film--sheet-reference.png').symlink_to(victim)
    elif hazard == 'input-directory':
        (root / 'input').symlink_to(outside, target_is_directory=True)
    elif hazard == 'workflow-file':
        target = root / 'user/default/workflows/mores/scenes/synthetic-film.json'
        target.parent.mkdir(parents=True)
        target.symlink_to(victim)
    else:
        (root / 'user').symlink_to(outside, target_is_directory=True)
    monkeypatch.setenv('MORES_COMFYUI_ROOT', str(root))
    monkeypatch.setattr(sys, 'argv', ['build_scene.py', str(film)])
    with pytest.raises(ValueError, match='artifact'):
        runpy.run_path('workflows/build_scene.py')
    assert victim.read_bytes() == b'sentinel'
    assert sorted(p.name for p in outside.iterdir()) == ['sentinel']


@pytest.mark.parametrize('name', ['act1-shot00-river', "Owner's opening (2)"])
def test_qc_rerolls_safe_names_inside_the_film(monkeypatch, tmp_path, name):
    import json
    import runpy
    import sys
    import urllib.request

    frames = tmp_path / 'keyframes'
    frames.mkdir()
    image = frames / f'{name}.png'
    image.write_bytes(b'synthetic keyframe')
    board = tmp_path / 'storyboard.json'
    board.write_text(json.dumps({'acts': [{'shots': [{'name': name, 'qc': {
        'verdict': 'fail', 'problems': [{'kind': 'mismatch', 'detail': 'synthetic'}]}}]}]}))
    monkeypatch.setattr(sys, 'argv', ['qc_keyframes.py', '--film-dir', str(tmp_path), '--reroll'])
    monkeypatch.setattr(urllib.request.OpenerDirector, 'open', lambda *a, **k: pytest.fail('stored verdict needs no service'))
    assert runpy.run_path('scripts/qc_keyframes.py')['main']() == 0
    assert not image.exists()
    shot = json.loads(board.read_text())['acts'][0]['shots'][0]
    assert shot['qc_attempts'] == 1 and 'qc' not in shot


@pytest.mark.parametrize('storyboard,target', [
    (True, 'segments/act-00.txt'), (True, 'segments/act-00.mp4'),
    (True, 'segments/acts.txt'), (True, 'documentary.mp4'),
    (True, 'documentary-scored.mp4'), (False, 'segments/section-00.mp4'),
    (False, 'segments/concat.txt'), (False, 'documentary.mp4'),
    (False, 'documentary-scored.mp4'), (False, 'segments'),
])
def test_assembly_rejects_every_redirected_output_before_rendering(monkeypatch, tmp_path, storyboard, target):
    import json
    import runpy
    import subprocess
    import sys
    import wave

    film = tmp_path / 'selected film'
    for folder in ('keyframes', 'clips', 'segments', 'audio'):
        (film / folder).mkdir(parents=True)
    (film / 'keyframes/section-00.png').write_bytes(b'synthetic frame')
    with wave.open(str(film / 'audio/section-00.wav'), 'wb') as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(b'\0\0' * 8)
    board = film / 'storyboard.json'
    board.write_text(json.dumps({'acts': [{'index': 0, 'seconds': 1, 'shots': [
        {'name': 'section-00', 'scene': 'Synthetic river', 'seconds': 1},
    ]}]}))
    outside = tmp_path / 'outside'
    outside.mkdir()
    sentinel = outside / 'sentinel'
    sentinel.write_bytes(b'owner sentinel')
    link = film / target
    if target == 'segments':
        link.rmdir()
        link.symlink_to(outside, target_is_directory=True)
    else:
        link.symlink_to(sentinel)
    args = ['assemble_documentary.py', '--run-id', '1', '--film-dir', str(film),
            '--audio-dir', str(film / 'audio'), '--music', str(film / 'audio/section-00.wav')]
    if storyboard:
        args += ['--storyboard', str(board)]
    monkeypatch.setattr(sys, 'argv', args)
    monkeypatch.setattr(subprocess, 'run', lambda *a, **k: pytest.fail('unsafe output reached renderer'))
    with pytest.raises(ValueError, match='artifact'):
        runpy.run_path('scripts/assemble_documentary.py')['main']()
    assert sentinel.read_bytes() == b'owner sentinel'
    assert sorted(path.name for path in outside.iterdir()) == ['sentinel']


@pytest.mark.parametrize('script,metadata', [('qc_keyframes.py', 'storyboard.json'),
    ('ground_motion.py', 'storyboard.json'), ('motion_clips.py', 'queue.json')])
def test_mutable_film_metadata_refuses_symlinks_before_reading(monkeypatch, tmp_path, script, metadata):
    import json
    from pathlib import Path
    import runpy
    import sys
    import urllib.request

    film = tmp_path / 'film'
    (film / 'keyframes').mkdir(parents=True)
    (film / 'keyframes/section-00.png').write_bytes(b'synthetic frame')
    outside = tmp_path / 'outside.json'
    payload = ({'section-00': 'synthetic-prompt'} if metadata == 'queue.json' else
               {'acts': [{'shots': [{'name': 'section-00', 'scene': 'Synthetic river',
                'motion': 'Still water', 'qc': {'verdict': 'fail', 'problems': [
                    {'kind': 'mismatch', 'detail': 'synthetic'}]}}]}]})
    outside.write_text(json.dumps(payload))
    original = outside.read_bytes()
    link = film / metadata
    link.symlink_to(outside)
    read_text = Path.read_text
    def guarded_read(path, *args, **kwargs):
        assert path != link, 'redirected metadata was read before validation'
        return read_text(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'read_text', guarded_read)
    monkeypatch.setattr(urllib.request.OpenerDirector, 'open', lambda *a, **k: pytest.fail('unsafe metadata reached network'))
    args = [script, '--film-dir', str(film)]
    if script == 'motion_clips.py':
        args += ['--run-id', '1', '--collect-only']
    elif script == 'qc_keyframes.py':
        args += ['--reroll']
    monkeypatch.setattr(sys, 'argv', args)
    with pytest.raises(ValueError, match='artifact'):
        runpy.run_path('scripts/' + script)['main']()
    assert outside.read_bytes() == original
    assert (film / 'keyframes/section-00.png').read_bytes() == b'synthetic frame'


def test_assembly_concat_accepts_apostrophes_in_manual_names_and_selected_root(monkeypatch, tmp_path):
    import json
    import runpy
    import shutil
    import subprocess
    from types import SimpleNamespace
    import wave

    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        pytest.skip('local FFmpeg executable is unavailable')
    film = tmp_path / "Owner's selected film"
    for folder in ('clips', 'audio'):
        (film / folder).mkdir(parents=True)
    name = "Owner's opening (2)"
    clip = film / 'clips' / f'{name}.mp4'
    # FFmpeg probes the tiny WAV by content; no video render or model runs.
    with wave.open(str(clip), 'wb') as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(b'\0\0' * 8)
    shutil.copyfile(clip, film / 'audio/section-00.wav')
    board = film / 'storyboard.json'
    board.write_text(json.dumps({'acts': [{'index': 0, 'seconds': .001, 'shots': [
        {'name': name, 'seconds': .001},
    ]}]}))
    assemble = runpy.run_path('scripts/assemble_documentary.py')['_assemble_full_motion']
    monkeypatch.setitem(assemble.__globals__, '_normalize_clip',
                        lambda source, out, *a, **k: shutil.copyfile(source, out))
    run = subprocess.run
    lists = []
    def concatenate(command, **kwargs):
        listing = command[command.index('-i') + 1]
        result = run([ffmpeg, '-v', 'error', '-f', 'concat', '-safe', '0', '-i', listing,
                      '-f', 'null', '-'], capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, result.stderr
        lists.append(listing)
        shutil.copyfile(clip, command[-1])
        return result
    monkeypatch.setattr(subprocess, 'run', concatenate)
    args = SimpleNamespace(storyboard=str(board), dry_run=False, music=None, title=None)
    assert assemble(args, film, film / 'audio') == 0
    assert len(lists) == 2
    assert (film / 'documentary.mp4').read_bytes() == clip.read_bytes()


@pytest.mark.parametrize("script,kind", [
    ("keyframes.py", "post"), ("keyframes.py", "upload"),
    ("keyframes.py", "history"), ("keyframes.py", "fetch"),
    ("motion_clips.py", "post"), ("motion_clips.py", "upload"),
    ("motion_clips.py", "history"), ("motion_clips.py", "fetch"),
])
def test_media_http_helpers_bound_each_request(monkeypatch, tmp_path, script, kind):
    import io
    import json
    import math
    import runpy
    import urllib.request

    requests = []
    def guarded_open(request, *, timeout=None):
        assert isinstance(timeout, (int, float)) and math.isfinite(timeout) and 0 < timeout <= 60
        requests.append(request.full_url if hasattr(request, "full_url") else request)
        body = {"post": {"prompt_id": "fixture"}, "upload": {"name": "saved.png"},
                "history": {"fixture": {"outputs": {}}}}
        return io.BytesIO(json.dumps(body[kind]).encode() if kind != "fetch" else b"synthetic media")

    monkeypatch.setattr(urllib.request, "build_opener", lambda *handlers: SimpleNamespace(open=guarded_open))
    module = runpy.run_path("scripts/" + script)
    if kind == "post":
        function = module["_post" if script == "keyframes.py" else "_post_json"]
        assert function("/prompt", {"prompt": {}}) == {"prompt_id": "fixture"}
    elif kind == "upload":
        source = tmp_path / "image.png"
        source.write_bytes(b"synthetic image")
        function = module["_upload_image" if script == "keyframes.py" else "_upload"]
        assert function(source) == "saved.png"
    elif kind == "history":
        assert module["_history"]("fixture") == {"outputs": {}}
    else:
        target = tmp_path / "output.bin"
        function = module["_fetch_image" if script == "keyframes.py" else "_fetch_output"]
        function({"outputs": {"1": {"images": [{"filename": "result.png"}]}}}, target)
        assert target.read_bytes() == b"synthetic media"
    assert len(requests) == 1


@pytest.mark.parametrize("script", ["keyframes.py", "motion_clips.py"])
def test_media_history_reader_times_out_on_a_stalled_local_http_server(monkeypatch, script):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import runpy
    from threading import Event, Thread
    import urllib.request

    entered, release = Event(), Event()
    class StalledResponse(BaseHTTPRequestHandler):
        def do_GET(self):
            entered.set()
            release.wait(2)
        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), StalledResponse) as server:
        worker = Thread(target=lambda: server.serve_forever(poll_interval=.01), daemon=True)
        worker.start()
        transport = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        def open_local(request, *, timeout=None):
            assert isinstance(timeout, (int, float)) and 0 < timeout <= 60
            # Keep the real socket/read timeout short for this disposable server.
            return transport.open(request, timeout=min(timeout, .05))
        monkeypatch.setattr(urllib.request, "build_opener", lambda *handlers: SimpleNamespace(open=open_local))
        history = runpy.run_path("scripts/" + script)["_history"]
        history.__globals__["COMFY"] = f"http://127.0.0.1:{server.server_port}"
        try:
            with pytest.raises(TimeoutError):
                history("fixture")
            assert entered.is_set()
        finally:
            release.set()
            server.shutdown()
            worker.join(timeout=1)


@pytest.mark.parametrize('name', ['fixture', "Owner's opening (2)"])
def test_keyframe_collector_bounds_history_and_image_requests(monkeypatch, tmp_path, name):
    import io
    import json
    import runpy
    import sys
    import urllib.request

    (tmp_path / "keyframes").mkdir()
    (tmp_path / "storyboard.json").write_text(json.dumps({"acts": [{"shots": [{"name": name}]}]}))
    requests = []
    def guarded_open(url, *, timeout=None):
        assert isinstance(timeout, (int, float)) and 0 < timeout <= 60
        requests.append(url)
        if "/history?" in url:
            return io.BytesIO(json.dumps({"fixture": {"outputs": {
                "1": {"images": [{"filename": f"mores-doc-{name}_0001.png"}]}}}}).encode())
        assert "/view?" in url
        return io.BytesIO(b"collected fixture")

    monkeypatch.setattr(urllib.request, "build_opener", lambda *handlers: SimpleNamespace(open=guarded_open))
    monkeypatch.setattr(sys, "argv", ["collect_keyframes.py", "--film-dir", str(tmp_path)])
    assert runpy.run_path("scripts/collect_keyframes.py")["main"]() == 0
    assert len(requests) == 2
    assert (tmp_path / 'keyframes' / f'{name}.png').read_bytes() == b"collected fixture"


def test_saved_workflow_queue_bounds_submission_and_polling(monkeypatch, tmp_path):
    import io
    import json
    import runpy
    import sys
    import time
    import urllib.request

    workflow = tmp_path / "workflow.json"
    workflow.write_text(json.dumps({"nodes": [], "links": []}))
    requests = []
    def guarded_open(request, *, timeout=None):
        assert isinstance(timeout, (int, float)) and 0 < timeout <= 60
        url = request.full_url if hasattr(request, "full_url") else request
        requests.append(url)
        body = ({} if url.endswith("/object_info") else {"prompt_id": "fixture"}
                if url.endswith("/prompt") else {"fixture": {"status": {"completed": True}}})
        return io.BytesIO(json.dumps(body).encode())

    monkeypatch.setattr(urllib.request, "build_opener", lambda *handlers: SimpleNamespace(open=guarded_open))
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    monkeypatch.setattr(sys, "argv", ["comfy_queue.py", str(workflow), "--timeout", "30"])
    with pytest.raises(SystemExit) as stopped:
        runpy.run_path("scripts/comfy_queue.py")
    assert stopped.value.code == 0
    assert [url.rsplit("/", 1)[-1] for url in requests] == ["object_info", "prompt", "fixture"]


def _synthetic_comfy_frontend(monkeypatch):
    from contextlib import nullcontext
    import sys
    from types import ModuleType, SimpleNamespace

    expressions = []
    def evaluate(expression, *args):
        expressions.append(expression)
        return {"status": 200, "body": '{"prompt_id":"fixture"}', "nodes": 1}
    page = SimpleNamespace(evaluate=evaluate, goto=lambda *a, **k: None,
                           wait_for_function=lambda *a, **k: None, wait_for_timeout=lambda *a: None)
    browser = SimpleNamespace(new_page=lambda: page, close=lambda: None)
    package, api = ModuleType("playwright"), ModuleType("playwright.sync_api")
    api.sync_playwright = lambda: nullcontext(SimpleNamespace(chromium=SimpleNamespace(launch=lambda: browser)))
    monkeypatch.setitem(sys.modules, "playwright", package)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", api)
    return expressions


@pytest.mark.parametrize('script', ['keyframes.py', 'motion_clips.py', 'collect_keyframes.py',
                                   'comfy_queue.py', 'comfy_queue_ui.py',
                                   'ground_motion.py', 'qc_keyframes.py'])
def test_media_clients_reach_only_the_local_http_boundary_with_proxy_environment(monkeypatch, tmp_path, script):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import json
    import runpy
    import sys
    from threading import Thread
    import time
    import urllib.request

    requests = []
    class LocalService(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_POST(self):
            requests.append((self.path, self.rfile.read(int(self.headers['Content-Length']))))
            self.respond({'choices': [{'message': {'content': '{"verdict":"pass"}'}}]}
                         if self.path.endswith('/chat/completions') else {'prompt_id': 'fixture'})
        def do_GET(self):
            requests.append((self.path, b''))
            if self.path.startswith('/history'):
                self.respond({'fixture': {'status': {'completed': True, 'status_str': 'success'},
                    'outputs': {'1': {'images': [{'filename': 'mores-doc-fixture_0001.png'}]}}}})
            else:
                self.respond({})
        def respond(self, value):
            body = json.dumps(value).encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    for name in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy'):
        monkeypatch.setenv(name, 'http://127.0.0.1:1')
    for name in ('NO_PROXY', 'no_proxy'):
        monkeypatch.setenv(name, '')
    monkeypatch.setattr(urllib.request, '_opener', None)
    monkeypatch.setattr(time, 'sleep', lambda seconds: None)
    with ThreadingHTTPServer(('127.0.0.1', 0), LocalService) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        endpoint = f'http://127.0.0.1:{server.server_port}'
        try:
            if script in ('keyframes.py', 'motion_clips.py'):
                history = runpy.run_path('scripts/' + script)['_history']
                history.__globals__['COMFY'] = endpoint
                assert history('fixture')['status']['completed']
            elif script in ('ground_motion.py', 'qc_keyframes.py'):
                image = tmp_path / 'synthetic-image.png'
                image.write_bytes(b'synthetic image bytes')
                function = runpy.run_path('scripts/' + script)['ground' if script == 'ground_motion.py' else 'judge']
                function.__globals__['ENDPOINT'] = endpoint + '/v1/chat/completions'
                result = function(image, 'synthetic scene', 'synthetic direction')
                assert result == ('{"verdict":"pass"}' if script == 'ground_motion.py' else {'verdict': 'pass', 'problems': []})
                assert b'data:image/png;base64,' in requests[0][1]
            elif script == 'collect_keyframes.py':
                (tmp_path / 'keyframes').mkdir()
                (tmp_path / 'storyboard.json').write_text(json.dumps({'acts': [{'shots': [{'name': 'fixture'}]}]}))
                monkeypatch.setattr(sys, 'argv', [script, '--film-dir', str(tmp_path)])
                main = runpy.run_path('scripts/' + script)['main']
                main.__globals__['COMFY'] = endpoint
                assert main() == 0
                assert (tmp_path / 'keyframes/fixture.png').is_file()
            else:
                workflow = tmp_path / 'workflow.json'
                workflow.write_text(json.dumps({'nodes': [], 'links': []}))
                args = [script, str(workflow), '--url', endpoint, '--timeout', '2']
                if script == 'comfy_queue_ui.py':
                    _synthetic_comfy_frontend(monkeypatch)
                    args.append('--wait')
                monkeypatch.setattr(sys, 'argv', args)
                with pytest.raises(SystemExit) as stopped:
                    runpy.run_path('scripts/' + script)
                assert stopped.value.code == 0
            assert requests and all(path.startswith('/') for path, _ in requests)
        finally:
            server.shutdown()
            worker.join(timeout=2)


@pytest.mark.parametrize("completed", [True, False])
def test_frontend_queue_wait_is_bounded(monkeypatch, tmp_path, completed):
    import io
    import json
    import runpy
    import sys
    import time
    import urllib.request

    _synthetic_comfy_frontend(monkeypatch)
    workflow = tmp_path / "workflow.json"
    workflow.write_text("{}")
    clock, requests = [0.], []
    def sleep(seconds):
        clock[0] += seconds
        assert clock[0] <= 2, "waiting exceeded its overall budget"
    def guarded_open(url, *, timeout=None):
        assert isinstance(timeout, (int, float)) and 0 < timeout <= 2 - clock[0]
        requests.append(url)
        clock[0] += .25
        body = {"fixture": {"status": {"status_str": "success"}, "outputs": {}}} if completed else {}
        return io.BytesIO(json.dumps(body).encode())

    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "sleep", sleep)
    monkeypatch.setattr(urllib.request, "build_opener", lambda *handlers: SimpleNamespace(open=guarded_open))
    monkeypatch.setattr(sys, "argv", ["comfy_queue_ui.py", str(workflow), "--wait", "--timeout", "2"])
    with pytest.raises(SystemExit) as stopped:
        runpy.run_path("scripts/comfy_queue_ui.py")
    assert stopped.value.code == (0 if completed else 1)
    assert requests
    assert clock[0] <= 2


def test_frontend_submission_aborts_a_stalled_fetch(monkeypatch, tmp_path):
    import json
    import runpy
    import shutil
    import subprocess
    import sys

    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required to execute the browser submission expression")
    expressions = _synthetic_comfy_frontend(monkeypatch)
    workflow = tmp_path / "workflow.json"
    workflow.write_text("{}")
    monkeypatch.setattr(sys, "argv", ["comfy_queue_ui.py", str(workflow)])
    runpy.run_path("scripts/comfy_queue_ui.py")
    script = '''
        const nativeTimeout = AbortSignal.timeout.bind(AbortSignal);
        AbortSignal.timeout = ms => {
            if (!Number.isFinite(ms) || ms <= 0 || ms > 60000) throw Error('Invalid request timeout');
            return nativeTimeout(15);
        };
        globalThis.window = {app: {graphToPrompt: async () => ({output: {}})}};
        globalThis.fetch = (url, options) => new Promise((resolve, reject) => {
            options.signal?.addEventListener('abort', () => reject(options.signal.reason), {once:true});
        });
        const keepAlive = setTimeout(() => {}, 2000);
        try { await (eval(EXPRESSION))(); process.exitCode = 1; }
        catch (error) { if (error.name !== 'TimeoutError') throw error; console.log('aborted'); }
        finally { clearTimeout(keepAlive); }
    '''.replace("EXPRESSION", json.dumps("(" + expressions[-1] + ")"))
    result = subprocess.run([node, "--input-type=module", "-e", script],
                            capture_output=True, text=True, check=True, timeout=1)
    assert result.stdout.strip() == "aborted"
