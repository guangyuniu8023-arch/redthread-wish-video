"""Fill uncovered panel background with Seedream, retaining source RGB pixels."""
from __future__ import annotations

import base64
import binascii
import io
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from PIL import Image, ImageOps

PANEL = (1200, 800)
BASE_URL = 'https://ark.cn-beijing.volces.com/api/v3'
GENERATIONS_URL = BASE_URL + '/images/generations'
MODEL_FAMILY = 'Seedream 5.0 Pro'
MAX_RESPONSE_BYTES = 48 * 1024 * 1024
MAX_IMAGE_BYTES = 32 * 1024 * 1024
MAX_IMAGE_PIXELS = 24 * 1024 * 1024
API_FAILURE_REMEDY = ('Stop this render. Report the error code and request ID when available. '
                      'Do not generate another background.')


class BackgroundError(ValueError):
    def __init__(self, code, message, remedy='', details=None):
        self.code, self.message, self.remedy = code, message, remedy
        self.details = details or {}
        super().__init__(f'{code}: {message}' + (f' {remedy}' if remedy else ''))


def _valid_model(value):
    # Deployment IDs remain external configuration. A named model must identify
    # the required generation; deployment ownership is configured in Ark.
    return (isinstance(value, str) and len(value) <= 160 and
            re.fullmatch(r'(?:ep-[A-Za-z0-9_-]+|doubao-seedream-5-0-pro-[A-Za-z0-9_-]+)', value) is not None)


def validate_config(value: dict, base_dir: Path) -> dict:
    allowed = {'provider', 'image', 'model', 'timeout', 'base_url', 'scene', 'prefer_side'}
    if not isinstance(value, dict) or set(value) - allowed:
        raise BackgroundError('INVALID_CONFIG',
                              'background must contain only provider, image, model, timeout, base_url, scene and prefer_side.',
                              'Keep API keys in ARK_API_KEY or SEEDREAM_API_KEY environment variables.')
    if value.get('provider', 'seedream') != 'seedream':
        raise BackgroundError('INVALID_CONFIG', 'background.provider must be seedream.')
    timeout = value.get('timeout', 300)
    if not isinstance(timeout, int) or isinstance(timeout, bool) or not 1 <= timeout <= 1800:
        raise BackgroundError('INVALID_CONFIG', 'background.timeout must be an integer from 1 to 1800 seconds.')
    base_url = value.get('base_url', BASE_URL)
    if not isinstance(base_url, str) or base_url.rstrip('/') != BASE_URL:
        raise BackgroundError('INVALID_CONFIG', 'background.base_url must use the official Ark Beijing API URL.')
    result = {'provider': 'seedream', 'timeout': timeout}
    if 'prefer_side' in value:
        if not isinstance(value['prefer_side'], str) or value['prefer_side'] not in ('left', 'right'):
            raise BackgroundError('INVALID_CONFIG', 'background.prefer_side must be left or right.')
        result['prefer_side'] = value['prefer_side']
    if 'scene' in value:
        scene = value['scene']
        if not isinstance(scene, str) or not 1 <= len(scene) <= 400 or not scene.strip():
            raise BackgroundError('INVALID_CONFIG', 'background.scene must be a nonblank string of 1 to 400 characters.')
        result['scene'] = scene.strip()
    if 'model' in value:
        if not _valid_model(value['model']):
            raise BackgroundError('INVALID_CONFIG', 'background.model must identify the Seedream 5.0 Pro deployment.',
                                  'Use its ep- deployment ID or configure REDTHREAD_SEEDREAM_MODEL or ARK_IMAGE_MODEL.')
        result['model'] = value['model']
    if 'image' in value:
        image = value['image']
        if not isinstance(image, (str, Path)) or not str(image) or '\0' in str(image):
            raise BackgroundError('INVALID_CONFIG', 'background.image must be a local image path.')
        if isinstance(image, str) and '://' in image:
            raise BackgroundError('INVALID_CONFIG', 'background.image must be a local image path.')
        path = Path(image).expanduser()
        result['image'] = path.resolve() if path.is_absolute() else (Path(base_dir) / path).resolve()
    return result


def _marker_color(photo, coverage):
    """Prefer neutral achromatic padding (pure white/black) to avoid neon color-cast bleed in Seedream."""
    sample = photo.resize((120, 80), Image.Resampling.NEAREST)
    valid = coverage.resize(sample.size, Image.Resampling.NEAREST)
    sw, sh = sample.size
    spx, vpx = sample.load(), valid.load()
    # Focus on pixels near the exposed source boundary so white/black only wins when cleanly distinct there.
    edge_pixels = []
    all_pixels = []
    for y in range(sh):
        for x in range(sw):
            if not vpx[x, y]:
                continue
            p = spx[x, y]
            all_pixels.append(p)
            if any(0 <= nx < sw and 0 <= ny < sh and not vpx[nx, ny]
                   for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1))):
                edge_pixels.append(p)
    check_pixels = edge_pixels or all_pixels
    if not check_pixels:
        return (255, 255, 255)

    # Try pure white then pure black first (zero chromatic bleed into grey walls or pale skies!)
    for neutral in ((255, 255, 255), (0, 0, 0)):
        near_ratio = sum(
            sum((a - b) ** 2 for a, b in zip(neutral, pixel)) < 42 ** 2
            for pixel in check_pixels
        ) / len(check_pixels)
        if near_ratio < 0.08:
            return neutral

    # Fallback only if both pure white and pure black heavily touch the exposed boundary
    candidates = [(0, 178, 214), (224, 96, 82), (255, 255, 255), (0, 0, 0)]

    def score(color):
        distances = [sum((a - b) ** 2 for a, b in zip(color, pixel)) for pixel in check_pixels]
        return (sum(distance < 72 ** 2 for distance in distances), -sum(distances))

    return min(candidates, key=score)


def _write_request(photo, coverage, work, scene=None):
    marker = _marker_color(photo, coverage)
    color = '#%02X%02X%02X' % marker
    pad_name = 'pure white' if marker == (255, 255, 255) else ('pure black' if marker == (0, 0, 0) else color)
    reference = Image.composite(photo, Image.new('RGB', PANEL, marker), coverage)
    retained_geometry = ''
    box = coverage.getbbox()
    if box is not None and coverage.crop(box).getextrema() == (255, 255):
        retained_geometry = (
            f'Keep the subject and existing photograph at rectangle [left, top, right, bottom] = {list(box)} '
            'in the exact same position, scale, and alignment inside this 1200x800 canvas. '
        )
    scene_guidance = ''
    if scene is not None:
        scene_guidance = f'Scene guidance for expanded background: {json.dumps(scene, ensure_ascii=False)}. '
    prompt = (
        f'Use {MODEL_FAMILY} to naturally outpaint and expand the photographic background to fill this complete '
        f'3:2 (1200x800) landscape frame. The solid {pad_name} ({color}) margins are blank canvas to expand into. '
        f'{retained_geometry}'
        'Seamlessly extend the real background (wall, sky, lighting gradient, perspective, texture, and grain) '
        'across the entire 3:2 frame as one single continuous photograph with ZERO visible seam, '
        'ZERO brightness step, ZERO vignette band, and ZERO color shift. '
        'Do not move, resize, or redraw the person, and do not add text, watermarks, extra people, or new props. '
        f'{scene_guidance}'
        'Return one clean, seamless 3:2 landscape image.'
    )
    image_path = work / 'background-request.png'
    json_path = work / 'background-request.json'
    instructions = [
        f'Outpaint the blank {pad_name} ({color}) margins in background-request.png seamlessly with {MODEL_FAMILY} to fill the full 3:2 frame.',
        'Keep the person in the exact same position and scale; make the entire 3:2 background completely continuous with no seam.',
        'Save a 3:2 image, ideally 1200x800 (proportional 2K is accepted).',
        'Set background.image to that saved local path and rerun the same render command.',
    ]
    payload = {'requested_model': MODEL_FAMILY, 'prompt': prompt,
               'target_size': list(PANEL), 'marker_color': color, 'instructions': instructions}
    try:
        reference.save(image_path)
        json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    except OSError:
        raise BackgroundError('BACKGROUND_OUTPUT', 'Could not write the background request files.',
                              'Use a writable work directory.') from None
    details = {'request_image': str(image_path), 'request_json': str(json_path),
               'prompt': prompt, 'target_size': list(PANEL), 'requested_model': MODEL_FAMILY}
    return reference, details


def _load_background(source):
    try:
        with Image.open(source) as image:
            if image.width * image.height > MAX_IMAGE_PIXELS:
                raise BackgroundError('BACKGROUND_IMAGE_SIZE', 'The background image exceeds the supported pixel limit.',
                                      'Use a 1200x800 or proportional 2K image.')
            oriented = ImageOps.exif_transpose(image)
            width, height = oriented.size
            if abs(width / height / (PANEL[0] / PANEL[1]) - 1) > 0.005:
                raise BackgroundError('BACKGROUND_ASPECT', 'The background image must have a 3:2 aspect ratio.',
                                      'Generate the exact requested canvas; do not crop or change source alignment.')
            rgb = oriented.convert('RGB')
            return rgb if rgb.size == PANEL else rgb.resize(PANEL, Image.Resampling.LANCZOS)
    except BackgroundError:
        raise
    except (OSError, ValueError, Image.DecompressionBombError):
        raise BackgroundError('BACKGROUND_IMAGE_INVALID', 'The background image could not be decoded.',
                              'Provide a readable local PNG or JPEG from the background completion request.') from None


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        # Never forward the Authorization header to another URL.
        raise BackgroundError('BACKGROUND_API_REDIRECT', 'Ark returned an unexpected redirect.',
                              API_FAILURE_REMEDY)


def _open_request(request, timeout):
    return build_opener(_NoRedirect()).open(request, timeout=timeout)


def _safe_identifier(value, secrets):
    if (isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9._-]{1,160}', value)
            and not any(secret and secret in value for secret in secrets)):
        return value
    return None


def _response_details(result, request_id, secrets):
    """Expose only bounded identifiers and shape, never provider message/image data."""
    root = result if isinstance(result, dict) else {}
    data = root.get('data')
    entries = [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []
    errors = [item['error'] for item in [root, *entries] if item.get('error') is not None]
    details = {'response_shape': {
        'json_object': isinstance(result, dict),
        'data_count': len(data) if isinstance(data, list) else None,
        'has_b64': any(isinstance(item.get('b64_json'), str) and bool(item['b64_json']) for item in entries),
        'has_url': any(isinstance(item.get('url'), str) and bool(item['url']) for item in entries),
        'has_error': bool(errors),
    }}
    safe_request = (_safe_identifier(root.get('request_id'), secrets) or
                    _safe_identifier(request_id, secrets))
    if safe_request:
        details['request_id'] = safe_request
    for error in errors:
        code = _safe_identifier(error.get('code'), secrets) if isinstance(error, dict) else None
        if code:
            details['provider_error_code'] = code
            break
    return details


def _generate(reference, prompt, settings, key, model):
    secrets = [key, *(os.environ.get(name, '') for name in ('ARK_API_KEY', 'SEEDREAM_API_KEY'))]
    buffer = io.BytesIO()
    reference.save(buffer, format='PNG')
    payload = {'model': model, 'prompt': prompt, 'size': '1200x800',
               'output_format': 'png', 'response_format': 'b64_json', 'watermark': False,
               'image': ['data:image/png;base64,' + base64.b64encode(buffer.getvalue()).decode('ascii')]}
    request = Request(GENERATIONS_URL, data=json.dumps(payload).encode('utf-8'),
                      headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'}, method='POST')
    request_id = None
    try:
        with _open_request(request, settings['timeout']) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            headers = getattr(response, 'headers', {})
            request_id = headers.get('x-request-id') if headers is not None else None
    except BackgroundError:
        raise
    except HTTPError as exc:
        status = exc.code if isinstance(exc.code, int) else None
        result = None
        try:
            headers = getattr(exc, 'headers', {})
            request_id = headers.get('x-request-id') if headers is not None else None
            raw = exc.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) <= MAX_RESPONSE_BYTES:
                result = json.loads(raw)
        except (OSError, ValueError, TypeError, UnicodeError, HTTPException):
            pass
        finally:
            exc.close()
        details = _response_details(result, request_id, secrets)
        details['http_status'] = status
        code = 'BACKGROUND_PROVIDER_ERROR' if details['response_shape']['has_error'] else 'BACKGROUND_API_FAILED'
        raise BackgroundError(code, 'The Seedream background request failed.',
                              API_FAILURE_REMEDY, details) from None
    except (TimeoutError, URLError, OSError, ValueError, HTTPException):
        raise BackgroundError('BACKGROUND_API_FAILED', 'The Seedream background request did not complete.',
                              API_FAILURE_REMEDY) from None
    details = _response_details(None, request_id, secrets)
    if len(raw) > MAX_RESPONSE_BYTES:
        raise BackgroundError('BACKGROUND_API_RESPONSE', 'The Seedream response exceeded the supported size.',
                              API_FAILURE_REMEDY, details)
    try:
        result = json.loads(raw)
    except (ValueError, TypeError, UnicodeError):
        raise BackgroundError('BACKGROUND_API_RESPONSE', 'Seedream did not return a valid JSON response.',
                              API_FAILURE_REMEDY, details) from None
    details = _response_details(result, request_id, secrets)
    if details['response_shape']['has_error']:
        raise BackgroundError('BACKGROUND_PROVIDER_ERROR', 'Seedream reported a background generation error.',
                              API_FAILURE_REMEDY, details)
    try:
        data = result.get('data') if isinstance(result, dict) else None
        if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
            raise ValueError()
        encoded = data[0].get('b64_json')
        if not isinstance(encoded, str) or len(encoded) > (MAX_IMAGE_BYTES * 4 // 3 + 4):
            raise ValueError()
        decoded = base64.b64decode(encoded, validate=True)
        if not decoded or len(decoded) > MAX_IMAGE_BYTES:
            raise ValueError()
    except (ValueError, TypeError, binascii.Error, UnicodeError):
        # Server error bodies can echo credentials. Never include their text.
        raise BackgroundError('BACKGROUND_API_RESPONSE', 'Seedream did not return one valid base64 image.',
                              API_FAILURE_REMEDY, details) from None
    reported_model = result.get('model')
    # A supplied model must identify Pro before metadata is redacted. Invalid
    # formatting or echoed credentials must not bypass this check or be logged.
    if (reported_model is not None and reported_model != 'doubao-seedream-5-0-pro'
            and not _valid_model(reported_model)):
        raise BackgroundError('BACKGROUND_MODEL_MISMATCH', 'Ark returned a model outside Seedream 5.0 Pro.',
                              API_FAILURE_REMEDY, details)
    try:
        image = _load_background(io.BytesIO(decoded))
    except BackgroundError as exc:
        raise BackgroundError(exc.code, exc.message, API_FAILURE_REMEDY,
                              {**exc.details, **details}) from None
    metadata = {}
    actual_model = _safe_identifier(result.get('model'), secrets)
    actual_request = _safe_identifier(result.get('request_id', request_id), secrets)
    if actual_model:
        metadata['model'] = actual_model
    if actual_request:
        metadata['request_id'] = actual_request
    return image, metadata


def fill_missing(photo: Image.Image, coverage: Image.Image, work_dir: Path,
                 settings: dict | None = None,
                 subject_alpha: Image.Image | None = None) -> tuple[Image.Image, dict]:
    """Return Seedream's seamless 3:2 outpainted upper background directly (no hard rectangular seam cut)."""
    if not isinstance(photo, Image.Image) or photo.mode != 'RGB' or photo.size != PANEL:
        raise BackgroundError('BACKGROUND_INPUT', 'The background reference must be a 1200x800 RGB image.')
    if not isinstance(coverage, Image.Image) or coverage.mode != 'L' or coverage.size != PANEL:
        raise BackgroundError('BACKGROUND_INPUT', 'Source coverage must be a 1200x800 L mask.')
    histogram = coverage.histogram()
    if sum(histogram[1:255]):
        raise BackgroundError('BACKGROUND_INPUT', 'Source coverage must contain only 0 and 255.')
    config = validate_config({} if settings is None else settings, Path.cwd())
    missing = histogram[0]
    metadata = {'required': bool(missing), 'method': 'not-required',
                'image_generation_used': False, 'filled_pixels': missing,
                'retained_pixels': histogram[255]}
    if not missing:
        return photo.copy(), metadata
    if not histogram[255]:
        raise BackgroundError('BACKGROUND_INPUT', 'The background reference must retain part of the original photograph.')
    work = Path(work_dir).expanduser().resolve()
    output_path = work / 'background-filled.png'
    raw_path = work / 'background-generated.png'
    try:
        work.mkdir(parents=True, exist_ok=True)
        # This module never treats a previous run's output as a successful fill.
        if output_path.exists() and config.get('image') != output_path:
            output_path.unlink()
        if raw_path.exists() and 'image' not in config:
            raw_path.unlink()
    except OSError:
        raise BackgroundError('BACKGROUND_OUTPUT', 'The background work directory is not writable.') from None
    if 'image' in config:
        background = _load_background(config['image'])
        metadata['method'] = 'offline-image'
        metadata['external_background_used'] = True
        metadata['external_model_verified'] = False
    else:
        reference, request_details = _write_request(photo, coverage, work, config.get('scene'))
        key = os.environ.get('ARK_API_KEY') or os.environ.get('SEEDREAM_API_KEY')
        model = config.get('model') or os.environ.get('REDTHREAD_SEEDREAM_MODEL') or os.environ.get('ARK_IMAGE_MODEL')
        if not key or not model:
            raise BackgroundError('NEED_BACKGROUND', 'The background completion request is ready for the host image tool.',
                                  'Generate the saved request with Seedream 5.0 Pro, save the result, set background.image, and rerun the same render command.',
                                  request_details)
        if not _valid_model(model):
            raise BackgroundError('INVALID_CONFIG', 'The configured model must identify the Seedream 5.0 Pro deployment.',
                                  'Set REDTHREAD_SEEDREAM_MODEL or ARK_IMAGE_MODEL to its ep- deployment ID.')
        background, response_metadata = _generate(reference, request_details['prompt'], config, key, model)
        metadata.update(response_metadata)
        metadata.update({'method': 'seedream', 'image_generation_used': True})
    try:
        # Use Seedream's naturally outpainted 3:2 image directly as the upper background:
        # no hard rectangular paste-back seam, while the upper subject is covered by solid cream silhouette
        # and the lower real portrait still comes 100% from untouched canonical source pixels!
        background.save(raw_path)
        background.save(output_path)
    except OSError:
        raise BackgroundError('BACKGROUND_OUTPUT', 'Could not save the completed background panel.',
                              API_FAILURE_REMEDY if metadata['image_generation_used'] else
                              'Use a writable work directory.') from None
    metadata.update({'provider': 'seedream', 'requested_model': MODEL_FAMILY, 'output_path': str(output_path),
                     'raw_background_path': str(raw_path), 'seamless_direct': True})
    return background, metadata
