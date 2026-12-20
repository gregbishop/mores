"""A portrait reference must keep human proportions in a wide Kontext shot."""
import importlib.util
import json
from pathlib import Path

from PIL import Image, ImageDraw
import pytest


PATH = Path(__file__).resolve().parents[1] / 'integrations/comfyui/mores-native-film/kontext_reference.py'


def adapter():
    spec = importlib.util.spec_from_file_location('fight_reference_geometry', PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_portrait_square_stays_square_when_conditioning_a_wide_shot(tmp_path):
    source = tmp_path / 'input.png'
    picture = Image.new('RGB', (768, 1024), 'black')
    ImageDraw.Draw(picture).rectangle((256, 384, 511, 639), fill='white')
    picture.save(source)
    original = source.read_bytes()
    output, record = adapter().prepare_reference(source, 1024, 576)
    with Image.open(output) as prepared:
        bounds = prepared.point(lambda value: 255 if value > 200 else 0).getbbox()
        assert abs((bounds[2] - bounds[0]) - (bounds[3] - bounds[1])) <= 1
        assert prepared.width < prepared.height
        assert prepared.width % 16 == prepared.height % 16 == 0
        assert prepared.width * prepared.height <= 1024 * 576
    assert source.read_bytes() == original
    assert record['source_size'] == [768, 1024]
    assert record['output_size'] == [1024, 576]
    assert record['operation'] == 'contain-and-pad-reference; independent conditioning dimensions'
    assert json.loads(output.with_suffix('.json').read_text()) == record


def test_matching_dimensions_retain_exact_pixels(tmp_path):
    source = tmp_path / 'input.png'
    picture = Image.new('RGB', (512, 288), 'green')
    ImageDraw.Draw(picture).rectangle((123, 45, 223, 145), fill='red')
    picture.save(source)
    output, _ = adapter().prepare_reference(source, 512, 288)
    with Image.open(output) as prepared:
        assert prepared.size == picture.size
        assert prepared.tobytes() == picture.tobytes()


@pytest.mark.parametrize('size', [(1536, 1024), (32, 2048), (2048, 32)])
def test_reference_stays_inside_the_existing_pixel_budget(tmp_path, size):
    source = tmp_path / 'input.png'
    Image.new('RGB', size, 'green').save(source)
    output, _ = adapter().prepare_reference(source, 768, 448)
    with Image.open(output) as prepared:
        assert prepared.width * prepared.height <= 768 * 448
        assert prepared.width % 16 == prepared.height % 16 == 0


def test_cli_uses_reference_dimensions_for_encoding_and_restores_adapter(tmp_path):
    source = tmp_path / 'input.png'
    Image.new('RGB', (768, 1024), 'green').save(source)
    calls = []

    class Kontext:
        @staticmethod
        def create_image_conditioning_latents(**kwargs):
            calls.append(kwargs)
            with Image.open(kwargs['image_path']) as image:
                assert image.size == (kwargs['width'], kwargs['height'])
                assert image.width < image.height
            return 'latents', 'matching-position-ids'

    original = Kontext.create_image_conditioning_latents

    def cli():
        assert Kontext.create_image_conditioning_latents(
            vae='vae', width=1024, height=576, image_path=source, tiling_config='tiles'
        ) == ('latents', 'matching-position-ids')
        raise RuntimeError('finish fixture')

    with pytest.raises(RuntimeError, match='finish fixture'):
        adapter().run_with_reference_geometry(cli, Kontext)
    assert Kontext.create_image_conditioning_latents is original
    assert calls[0]['vae'] == 'vae' and calls[0]['tiling_config'] == 'tiles'
    assert calls[0]['image_path'] != source
