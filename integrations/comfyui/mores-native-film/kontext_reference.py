"""Run the installed Kontext CLI with independent, undistorted reference latents."""
import hashlib
import json
import math
from pathlib import Path

from PIL import Image, ImageOps


def prepare_reference(source, width, height):
    """Keep the whole reference and bound its latent area by the output area."""
    source = Path(source)
    output = source.with_name('reference-conditioning.png')
    with Image.open(source) as picture:
        picture = ImageOps.exif_transpose(picture).convert('RGB')
        source_size = picture.size
        scale = min(1, math.sqrt(width * height / (picture.width * picture.height)))
        ref_width = max(16, int(picture.width * scale) // 16 * 16)
        ref_height = max(16, int(picture.height * scale) // 16 * 16)
        while ref_width * ref_height > width * height:
            if ref_width >= ref_height:
                ref_width -= 16
            else:
                ref_height -= 16
        fitted = ImageOps.contain(picture, (ref_width, ref_height), Image.Resampling.LANCZOS)
        canvas = Image.new('RGB', (ref_width, ref_height), (128, 128, 128))
        offset = ((ref_width - fitted.width) // 2, (ref_height - fitted.height) // 2)
        canvas.paste(fitted, offset)
        record = {
            'source_size': list(source_size), 'output_size': [width, height],
            'conditioning_size': [ref_width, ref_height], 'content_size': list(fitted.size),
            'content_offset': list(offset),
            'operation': 'contain-and-pad-reference; independent conditioning dimensions',
            'source_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
        }
        with output.open('xb') as stream:
            canvas.save(stream, format='PNG')
    record['conditioning_sha256'] = hashlib.sha256(output.read_bytes()).hexdigest()
    with output.with_suffix('.json').open('x') as stream:
        stream.write(json.dumps(record, indent=2) + '\n')
    return output, record


def run_with_reference_geometry(cli_main, kontext_util):
    # The installed CLI ties reference dimensions to the requested output. Its
    # conditioning utility already supports independent sizes and position IDs.
    # Adapt only this subprocess invocation; leave installed model files intact.
    original = kontext_util.create_image_conditioning_latents

    def conditioning(vae, height, width, image_path, tiling_config=None):
        prepared, record = prepare_reference(image_path, width, height)
        ref_width, ref_height = record['conditioning_size']
        print(f'Reference geometry: {record["source_size"]} -> {record["content_size"]}; '
              f'conditioning {ref_width}x{ref_height}; output {width}x{height}', flush=True)
        return original(vae=vae, height=ref_height, width=ref_width,
                        image_path=prepared, tiling_config=tiling_config)

    kontext_util.create_image_conditioning_latents = staticmethod(conditioning)
    try:
        return cli_main()
    finally:
        kontext_util.create_image_conditioning_latents = staticmethod(original)


if __name__ == '__main__':
    from mflux.models.flux.cli.flux_generate_kontext import main
    from mflux.models.flux.variants.kontext.kontext_util import KontextUtil
    run_with_reference_geometry(main, KontextUtil)
