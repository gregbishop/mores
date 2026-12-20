"""Prepared private queue nodes; installing this directory is a separate operation."""
import io
from pathlib import Path

from . import runner


def image_png(image):
    import numpy as np
    from PIL import Image

    if len(image.shape) != 4 or image.shape[0] != 1 or image.shape[-1] not in (3, 4):
        raise ValueError('native film nodes require exactly one RGB or RGBA input image')
    array = (image[0].detach().cpu().numpy().clip(0, 1) * 255).astype(np.uint8)
    source = io.BytesIO()
    Image.fromarray(array).convert('RGB').save(source, format='PNG')
    return source.getvalue()


def control_video_path(video):
    from comfy_api.latest._input_impl.video_types import VideoFromFile
    if not isinstance(video, VideoFromFile):
        raise ValueError('control video must be an untrimmed LoadVideo file')
    source = video.get_stream_source()
    if not isinstance(source, str) or video.get_active_trim_window() != (0.0, 0.0):
        raise ValueError('control video must be an untrimmed LoadVideo file')
    return Path(source)


def execute(kind, image, prompt, settings, end_image=None, control_video=None, control_refine=False):
    runner.validate_control_refine(kind, control_refine, control_video)
    source = image_png(image)
    endpoint = image_png(end_image) if end_image is not None else None
    control = control_video_path(control_video) if control_video is not None else None
    import comfy.model_management as mm
    import folder_paths

    def unload():
        mm.unload_all_models()
        mm.soft_empty_cache(force=True)

    return runner.run(kind, source, prompt, settings, folder_paths.get_output_directory(),
                      mm.throw_exception_if_processing_interrupted, unload,
                      end_image=endpoint, control_video=control, control_refine=control_refine)


class MoresMLXKontext:
    CATEGORY = 'mores/native film'
    RETURN_TYPES = ('IMAGE', 'STRING')
    RETURN_NAMES = ('image', 'path')
    FUNCTION = 'generate'

    @classmethod
    def INPUT_TYPES(cls):
        return {'required': {
            'image': ('IMAGE',),
            'prompt': ('STRING', {'multiline': True, 'default': ''}),
            'width': ('INT', {'default': 768, 'min': 256, 'max': 1280, 'step': 16}),
            'height': ('INT', {'default': 448, 'min': 256, 'max': 1280, 'step': 16}),
            'steps': ('INT', {'default': 16, 'min': 1, 'max': 50}),
            'guidance': ('FLOAT', {'default': 2.5, 'min': 0, 'max': 10, 'step': 0.1}),
            'seed': ('INT', {'default': 647, 'min': 0, 'max': 2**32 - 1}),
        }}

    def generate(self, image, prompt, width, height, steps, guidance, seed):
        output = execute('image', image, prompt, {'width': width, 'height': height, 'steps': steps,
                                                'guidance': guidance, 'seed': seed})
        import numpy as np
        import torch
        from PIL import Image
        with Image.open(output) as picture:
            array = np.asarray(picture.convert('RGB'), dtype=np.float32) / 255
        return torch.from_numpy(array).unsqueeze(0), str(output)


class MoresMLXLTX:
    CATEGORY = 'mores/native film'
    RETURN_TYPES = ('VIDEO', 'STRING')
    RETURN_NAMES = ('video', 'path')
    FUNCTION = 'generate'

    @classmethod
    def INPUT_TYPES(cls):
        return {'required': {
            'image': ('IMAGE',),
            'motion': ('STRING', {'multiline': True, 'default': ''}),
            'width': ('INT', {'default': 1280, 'min': 256, 'max': 1280, 'step': 32}),
            'height': ('INT', {'default': 704, 'min': 256, 'max': 768, 'step': 32}),
            'frames': ('INT', {'default': 169, 'min': 9, 'max': 241, 'step': 8}),
            'fps': ('INT', {'default': 24, 'min': 8, 'max': 30}),
            'seed': ('INT', {'default': 647, 'min': 0, 'max': 2**32 - 1}),
        }, 'optional': {'end_image': ('IMAGE',), 'control_video': ('VIDEO',),
                        'control_refine': ('BOOLEAN', {'default': False})}}

    def generate(self, image, motion, width, height, frames, fps, seed, end_image=None,
                 control_video=None, control_refine=False):
        output = execute('motion', image, motion, {'width': width, 'height': height, 'frames': frames,
                                                 'fps': fps, 'seed': seed}, end_image=end_image,
                         control_video=control_video, control_refine=control_refine)
        from comfy_api.latest._input_impl.video_types import VideoFromFile
        return VideoFromFile(str(output)), str(output)


NODE_CLASS_MAPPINGS = {'MoresMLXKontext': MoresMLXKontext, 'MoresMLXLTX': MoresMLXLTX}
NODE_DISPLAY_NAME_MAPPINGS = {'MoresMLXKontext': 'Mores: offline low-RAM Kontext',
                             'MoresMLXLTX': 'Mores: offline low-RAM LTX'}
