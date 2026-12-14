#!/usr/bin/env python3
"""Render Redthread Wish-Cloud Video (2027 edition) with optional direct 3:2 expanded upper background."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps, __version__ as PILLOW_VERSION
except ImportError:
    print('DEPENDENCY_MISSING: Install Pillow: python -m pip install Pillow', file=sys.stderr)
    raise SystemExit(2)

import check_font_glyphs as glyphs
import fireworks
import letterhead
import recolor_theme_paper as paper
import render_connector as connector
import video_export
import wordcloud_layout

ROOT = Path(__file__).resolve().parents[1]
FONT_LIGHT = ROOT / 'assets/fonts/notoserifsc/NotoSerifCJKsc-Light.otf'
FONT_BOLD = ROOT / 'assets/fonts/notoserifsc/NotoSerifCJKsc-Bold.otf'
PAPER = ROOT / 'assets/paper/theme-fiber-paper.jpg'
DASHED_TEMPLATES = ROOT / 'assets/connectors/dashed_loop_templates.json'
BGM = ROOT / 'assets/audio/bgm.m4a'
DEFAULT_COPY = ROOT / 'assets/copy/wishes_2027.json'

CANVAS = (1200, 1600)
PANEL = (1200, 800)
DEFAULT_VIDEO_SIZE = (1080, 1440)
EDGE_ALPHA_THRESHOLD = 5

DEFAULT_PAPER_THEME = '#EDE5D3'
DEFAULT_LETTERHEAD_THEME = '#F0E1C6'
DEFAULT_SILHOUETTE = '#FCF4E0'
DEFAULT_TITLE_COLOR = '#7A1812'
DEFAULT_WORD_COLOR = '#C29589'
DEFAULT_CONNECTOR_COLOR = '#94221B'


class RenderError(ValueError):
    def __init__(self, code, message, remedy='', details=None):
        self.code, self.message, self.remedy = code, message, remedy
        self.details = details or {}
        super().__init__(f'{code}: {message}' + (f' {remedy}' if remedy else ''))


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def normalized_point(value, field):
    if (not isinstance(value, list) or len(value) != 2 or
            any(not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or not 0 <= v <= 1 for v in value)):
        raise RenderError('INVALID_CONFIG', f'{field} must contain two numbers between 0 and 1.')
    return value


def normalized_box(value, field):
    if (not isinstance(value, list) or len(value) != 4 or
            any(not isinstance(v, (int, float)) or isinstance(v, bool) or
                not math.isfinite(v) or not 0 <= v <= 1 for v in value) or
            value[0] >= value[2] or value[1] >= value[3]):
        raise RenderError('INVALID_CONFIG', f'{field} must be [left, top, right, bottom] within 0–1, with positive width and height.')
    return value


def _validate_hex(value, field):
    if (not isinstance(value, str) or len(value) != 7 or value[0] != '#' or
            any(ch not in '0123456789abcdefABCDEF' for ch in value[1:])):
        raise RenderError('INVALID_CONFIG', f'{field} must be a six-digit hexadecimal color such as #7E1E16.')
    return value.upper()


def read_config(path):
    try:
        if str(path) == '-':
            text, base_dir = sys.stdin.read(), Path.cwd()
        else:
            path = Path(path).expanduser().resolve()
            text, base_dir = path.read_text(encoding='utf-8'), path.parent
        data = json.loads(text)
    except (OSError, ValueError) as exc:
        raise RenderError('INVALID_CONFIG', str(exc), 'Provide a readable JSON brief, or pass a JSON object on stdin with --config -.') from exc
    return validate_config(data, base_dir)


def read_config_json(text):
    """Parse an inline JSON brief as data; resolve image paths from the cwd."""
    try:
        data = json.loads(text)
    except (ValueError, TypeError) as exc:
        raise RenderError('INVALID_CONFIG', str(exc), 'Pass a valid JSON object to --config-json.') from exc
    return validate_config(data, Path.cwd())


def artifact_relative_path(path):
    """Return a cwd-relative POSIX path, or None for a file outside the cwd."""
    try:
        return Path(path).resolve().relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return None


def validate_config(data, base_dir):
    if not isinstance(data, dict):
        raise RenderError('INVALID_CONFIG', 'The brief must be a JSON object.')
    allowed_fields = {
        'source', 'mask', 'head_box', 'upper_body_box', 'protected_boxes',
        'title', 'words', 'english', 'japanese',
        'theme', 'paper_style', 'accent', 'word_color', 'connector_color', 'silhouette', 'glow',
        'loop_side', 'video_size', 'fireworks', 'fireworks_style', 'seed', 'anchor', 'subject_point',
        'segmentation', 'background_image', 'background',
    }
    unknown = set(data) - allowed_fields
    if unknown:
        raise RenderError('INVALID_CONFIG', 'Unknown fields: ' + ', '.join(sorted(unknown)))
    if not isinstance(data.get('source'), str) or not data['source']:
        raise RenderError('INVALID_CONFIG', 'source must be an image path.')

    defaults = wordcloud_layout.load_default_copy(DEFAULT_COPY)
    if 'title' in data and data['title'] is not None:
        if not isinstance(data['title'], str) or not data['title'].strip() or '\n' in data['title'] or len(data['title'].strip()) > 24:
            raise RenderError('INVALID_CONFIG', 'title must be a single-line nonempty string of at most 24 characters.')
        data['title'] = data['title'].strip()
    else:
        data['title'] = defaults['title']

    if 'words' in data and data['words'] is not None:
        words = data['words']
        if (not isinstance(words, list) or not 10 <= len(words) <= 140 or
                any(not isinstance(w, str) or not w.strip() or '\n' in w or len(w.strip()) > 12 for w in words)):
            raise RenderError('INVALID_CONFIG', 'words must be a list of 10–140 single-line phrases (at most 12 characters each).')
        data['words'] = [w.strip() for w in words]
    else:
        data['words'] = list(defaults['words'])

    for name in ('source', 'mask', 'background_image'):
        if name in data and data[name] is not None:
            if not isinstance(data[name], str) or not data[name] or '\0' in data[name] or '://' in data[name]:
                raise RenderError('INVALID_CONFIG', f'{name} must be a local image path.')
            p = Path(data[name]).expanduser()
            data[name] = p.resolve() if p.is_absolute() else (base_dir / p).resolve()
        elif name == 'background_image' and name in data:
            data.pop(name)

    # Backwards-compatible alias: accept {"background": {"image": "<path>"}} seamlessly
    if 'background' in data and data['background'] is not None:
        if not isinstance(data['background'], dict):
            raise RenderError('INVALID_CONFIG', 'background must be a JSON object if provided.')
        bg_img = data['background'].get('image')
        if bg_img is not None and 'background_image' not in data:
            if not isinstance(bg_img, str) or not bg_img or '\0' in bg_img or '://' in bg_img:
                raise RenderError('INVALID_CONFIG', 'background.image must be a local image path.')
            p = Path(bg_img).expanduser()
            data['background_image'] = p.resolve() if p.is_absolute() else (base_dir / p).resolve()

    for name in ('anchor', 'subject_point'):
        if name in data:
            normalized_point(data[name], name)
    if 'head_box' in data:
        normalized_box(data['head_box'], 'head_box')
    if 'upper_body_box' in data:
        normalized_box(data['upper_body_box'], 'upper_body_box')
        body, head = data['upper_body_box'], data.get('head_box')
        if head is not None and any(body[i] > head[i] if i < 2 else body[i] < head[i] for i in range(4)):
            raise RenderError('INVALID_CONFIG', 'upper_body_box must include the complete head_box and the visible body down to at least the waist, when present.')
    if 'protected_boxes' in data:
        if not isinstance(data['protected_boxes'], list) or len(data['protected_boxes']) > 8:
            raise RenderError('INVALID_CONFIG', 'protected_boxes must be a list of at most eight rectangles.')
        for box in data['protected_boxes']:
            normalized_box(box, 'protected_boxes entry')

    for field in ('theme', 'accent', 'word_color', 'connector_color', 'silhouette', 'glow'):
        if field in data and data[field] is not None:
            data[field] = _validate_hex(data[field], field)
        elif field in data:
            data.pop(field)

    if 'paper_style' in data and data['paper_style'] is not None:
        if data['paper_style'] not in ('letterhead', 'classic'):
            raise RenderError('INVALID_CONFIG', 'paper_style must be "letterhead" or "classic".')
    else:
        data['paper_style'] = 'letterhead'

    if 'loop_side' in data and data['loop_side'] is not None:
        if data['loop_side'] not in ('left', 'right'):
            raise RenderError('INVALID_CONFIG', 'loop_side must be "left" or "right".')
    elif 'loop_side' in data:
        data.pop('loop_side')

    if 'video_size' in data and data['video_size'] is not None:
        vs = data['video_size']
        if (not isinstance(vs, list) or len(vs) != 2 or
                any(not isinstance(v, int) or isinstance(v, bool) or v < 360 or v > 2400 or v % 2 != 0 for v in vs) or
                abs((vs[0] / vs[1]) / (3 / 4) - 1) > 0.01):
            raise RenderError('INVALID_CONFIG', 'video_size must be an even 3:4 [width, height] pair such as [1080, 1440] or [720, 960].')
        data['video_size'] = [vs[0], vs[1]]
    else:
        data['video_size'] = list(DEFAULT_VIDEO_SIZE)

    if 'fireworks' in data and data['fireworks'] is not None:
        if not isinstance(data['fireworks'], bool):
            raise RenderError('INVALID_CONFIG', 'fireworks must be a boolean (true or false).')
    else:
        data['fireworks'] = True

    if 'fireworks_style' in data and data['fireworks_style'] is not None:
        if data['fireworks_style'] not in ('handdrawn-foil', 'handdrawn', 'foil', 'none'):
            raise RenderError('INVALID_CONFIG', 'fireworks_style must be one of handdrawn-foil, handdrawn, foil, none.')
    else:
        data['fireworks_style'] = 'handdrawn-foil' if data['fireworks'] else 'none'

    if not isinstance(data.get('seed', 29), int) or isinstance(data.get('seed'), bool):
        raise RenderError('INVALID_CONFIG', 'seed must be an integer.')
    data.setdefault('seed', 29)

    if 'mask' in data:
        data.pop('segmentation', None)
    else:
        if 'segmentation' not in data and 'REDTHREAD_SEGMENTATION' in os.environ:
            try:
                data['segmentation'] = json.loads(os.environ['REDTHREAD_SEGMENTATION'])
            except (ValueError, TypeError) as exc:
                raise RenderError('INVALID_CONFIG', 'REDTHREAD_SEGMENTATION must contain a segmentation JSON object.',
                                  'Configure the existing segmenter command, or provide mask.') from exc
        if 'segmentation' in data:
            data['segmentation'] = validate_segmentation(data['segmentation'], data.get('subject_point'))
    return data


def validate_segmentation(value, subject_point=None):
    if not isinstance(value, dict) or set(value) - {'command', 'output', 'timeout'}:
        raise RenderError('INVALID_CONFIG', 'segmentation must be an object with command, output and timeout fields only.')
    command = value.get('command')
    if (not isinstance(command, list) or not command or
            any(not isinstance(arg, str) or not arg or '\0' in arg for arg in command)):
        raise RenderError('INVALID_CONFIG', 'segmentation.command must be a nonempty list of nonempty argument strings.',
                          'Use the trusted host interface as argv; no shell is started.')
    for token in ('{source}', '{output}'):
        if not any(token in arg for arg in command):
            raise RenderError('INVALID_CONFIG', f'segmentation.command must contain {token}.')
    point_tokens = [any(token in arg for arg in command) for token in ('{subject_x}', '{subject_y}')]
    if any(point_tokens) and (not all(point_tokens) or subject_point is None):
        raise RenderError('INVALID_CONFIG', 'Both {subject_x} and {subject_y} require subject_point in the brief.')
    if subject_point is not None and not all(point_tokens):
        raise RenderError('INVALID_CONFIG', 'A configured command must accept both {subject_x} and {subject_y} when subject_point is supplied.',
                          'Use an adapter that selects the requested subject, or provide an explicit mask.')
    output = value.get('output', 'mask')
    if output not in ('mask', 'alpha'):
        raise RenderError('INVALID_CONFIG', 'segmentation.output must be mask or alpha.')
    timeout = value.get('timeout', 180)
    if not isinstance(timeout, int) or isinstance(timeout, bool) or not 1 <= timeout <= 1800:
        raise RenderError('INVALID_CONFIG', 'segmentation.timeout must be an integer from 1 to 1800 seconds.')
    return {'command': list(command), 'output': output, 'timeout': timeout}


def configured_mask(config, source, work):
    adapter = config['segmentation']
    with tempfile.TemporaryDirectory(prefix='segmentation-', dir=work) as directory:
        srcfile = Path(directory) / 'source.png'
        maskfile = Path(directory) / 'output.png'
        source.save(srcfile)
        replacements = {'{source}': str(srcfile), '{output}': str(maskfile)}
        if 'subject_point' in config:
            replacements.update(zip(('{subject_x}', '{subject_y}'), map(str, config['subject_point'])))
        command = []
        for argument in adapter['command']:
            for token, replacement in replacements.items():
                argument = argument.replace(token, replacement)
            command.append(argument)
        try:
            result = subprocess.run(command, capture_output=True, text=True, errors='replace',
                                    timeout=adapter['timeout'], shell=False)
        except FileNotFoundError as exc:
            raise RenderError('SEGMENTATION_COMMAND_MISSING', 'The configured segmentation executable was not found.',
                              'Correct segmentation.command to the installed host interface.') from exc
        except subprocess.TimeoutExpired as exc:
            raise RenderError('SEGMENTATION_TIMEOUT', f'The configured segmenter exceeded {adapter["timeout"]} seconds.',
                              'Check the host segmenter, adjust its timeout, or provide mask.') from exc
        except OSError as exc:
            raise RenderError('SEGMENTATION_FAILED', f'The configured segmenter could not start: {exc}',
                              'Check executable permissions and the host command interface.') from exc
        if result.returncode:
            detail = result.stderr.strip()[-1800:]
            raise RenderError('SEGMENTATION_FAILED', f'The configured segmenter exited with code {result.returncode}. {detail}',
                              'Check the existing segmenter command and model configuration; do not substitute image generation.')
        if not maskfile.is_file():
            raise RenderError('SEGMENTATION_OUTPUT_MISSING', 'The configured segmenter did not write its {output} file.',
                              'Use the installed command interface that writes a same-size mask or RGBA image to {output}.')
        try:
            with Image.open(maskfile) as result_image:
                if result_image.size != source.size:
                    raise RenderError('MASK_SIZE', f'Segmentation output {result_image.size} does not match oriented source {source.size}.',
                                      'Return output at the EXIF-oriented source dimensions; do not resize it silently.')
                if adapter['output'] == 'alpha':
                    if result_image.mode != 'RGBA':
                        raise RenderError('SEGMENTATION_OUTPUT_MODE', 'alpha output requires an RGBA image with a subject alpha channel.',
                                          'Return RGBA, or configure mask output with a grayscale image.')
                    mask = result_image.getchannel('A')
                else:
                    if result_image.mode not in ('1', 'L'):
                        raise RenderError('SEGMENTATION_OUTPUT_MODE', f'mask output requires an L or 1 grayscale image, received {result_image.mode}.',
                                          'Configure the segmenter to export a white-foreground grayscale mask, or use alpha for RGBA.')
                    mask = result_image.convert('L')
        except OSError as exc:
            raise RenderError('SEGMENTATION_OUTPUT_INVALID', 'The configured segmenter output is not a readable image.') from exc
        if mask.getextrema()[1] < 128:
            raise RenderError('EMPTY_MASK', 'The configured segmenter did not return a foreground subject.')
        if mask.getextrema() == (255, 255):
            raise RenderError('FULL_MASK', 'The configured segmenter returned an entirely opaque mask.',
                              'Return a foreground subject mask with background pixels, not the full image rectangle.')
        return mask, {'method': 'configured-command', 'output': adapter['output'],
                      'sha256': sha256(maskfile),
                      'subject_selection': {'normalized_point': config['subject_point']} if 'subject_point' in config else 'host-segmenter default; inspect mask visually'}


def check_font_coverage(font_path, texts):
    if not font_path.is_file():
        raise RenderError('ASSET_MISSING', str(font_path), 'Restore the original assets directory.')
    missing = []
    try:
        cmaps = glyphs.unicode_cmaps(font_path)
        for char in ''.join(texts):
            if char.isspace():
                continue
            if not any((fmt == 4 and glyphs.glyph4(table, ord(char))) or
                       (fmt == 12 and glyphs.glyph12(table, ord(char))) for fmt, table in cmaps):
                missing.append(char)
    except (OSError, ValueError, IndexError, struct.error, SystemExit) as exc:
        raise RenderError('ASSET_INVALID', f'The bundled font {font_path.name} cannot be parsed: {exc}',
                          'Restore assets/fonts/notoserifsc/ from the original package.') from exc
    if missing:
        raise RenderError('MISSING_GLYPHS', f'{font_path.name} does not contain: ' + ''.join(dict.fromkeys(missing)),
                          'Use standard Simplified Chinese / ASCII characters supported by Noto Serif CJK SC.')


def supplied_mask(path, source_size):
    try:
        with Image.open(path) as original:
            im = ImageOps.exif_transpose(original)
            if im.size != source_size:
                raise RenderError('MASK_SIZE', f'Mask {im.size} does not match oriented source {source_size}.',
                                  'Ask the host segmentation tool for a full-size mask or transparent PNG. Do not crop, resize or guess its position.')
            alpha = None
            if im.mode in ('RGBA', 'LA'):
                alpha = im.getchannel('A')
            elif im.mode == 'P' and 'transparency' in im.info:
                alpha = im.convert('RGBA').getchannel('A')
            if alpha is not None and alpha.getextrema()[0] < 255:
                mask, channel = alpha, 'alpha'
            elif im.mode in ('1', 'L', 'LA'):
                mask, channel = im.convert('L'), 'grayscale'
            elif im.mode in ('RGB', 'RGBA', 'P'):
                red, green, blue = im.convert('RGB').split()
                if ImageChops.difference(red, green).getbbox() or ImageChops.difference(red, blue).getbbox():
                    raise RenderError('MASK_FORMAT', 'The supplied mask is a color image without usable transparency.',
                                      'Use the host tool\'s full-size transparent cutout or a grayscale mask with white foreground.')
                mask, channel = red, 'grayscale'
            else:
                raise RenderError('MASK_FORMAT', f'Unsupported mask image mode: {im.mode}.',
                                  'Supply an 8-bit grayscale mask or a full-size transparent PNG from the host segmentation tool.')
    except OSError as exc:
        raise RenderError('MASK_UNREADABLE', str(exc), 'Supply a readable grayscale mask or full-size transparent PNG.') from exc
    extrema = mask.getextrema()
    if extrema[1] < 128:
        raise RenderError('EMPTY_MASK', 'The supplied mask or transparent cutout does not contain a foreground subject.')
    if extrema == (255, 255):
        raise RenderError('FULL_MASK', 'The supplied mask is entirely white.',
                          'Use a subject mask with background pixels; a full image rectangle does not select a subject.')
    return mask, channel


def get_mask(config, source, work):
    if 'mask' in config:
        mask, channel = supplied_mask(config['mask'], source.size)
        return mask, {'method': 'supplied-mask', 'sha256': sha256(config['mask']), 'mask_channel': channel, 'subject_selection': 'caller-supplied; inspect mask visually'}
    if 'segmentation' in config:
        return configured_mask(config, source, work)
    if platform.system() != 'Darwin':
        raise RenderError('SEGMENTATION_NOT_CONFIGURED', 'This invocation has no supplied mask or configured local segmentation command.',
                          'Use the host\'s existing subject-segmentation tool and pass its full-size grayscale mask or transparent PNG in mask.')
    if not shutil.which('swift'):
        raise RenderError('SWIFT_MISSING', 'The built-in Apple Vision route cannot start because swift is unavailable.',
                          'Use the host\'s existing subject-segmentation tool and pass its full-size grayscale mask or transparent PNG in mask.')
    srcfile = work / 'normalized-source.png'
    source.save(srcfile)
    maskfile = work / 'source-mask.png'
    command = ['swift', str(Path(__file__).with_name('segment_macos.swift')), str(srcfile), str(maskfile)]
    if 'subject_point' in config:
        command += [str(v) for v in config['subject_point']]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=180)
    except subprocess.TimeoutExpired as exc:
        raise RenderError('SEGMENTATION_TIMEOUT', 'Vision segmentation did not finish within 180 seconds.', 'Provide an external mask.') from exc
    if result.returncode:
        detail = result.stderr.strip()[-1800:]
        code = 'MULTIPLE_SUBJECTS' if 'MULTIPLE_SUBJECTS' in detail else 'SEGMENTATION_FAILED'
        if 'SUBJECT_POINT_BACKGROUND' in detail:
            code = 'SUBJECT_POINT_BACKGROUND'
        raise RenderError(code, detail, 'Set subject_point to a visible point inside the intended person, or provide a mask.')
    try:
        metadata = json.loads(result.stdout.strip().splitlines()[-1])
        mask = Image.open(maskfile).convert('L')
    except (ValueError, OSError, IndexError) as exc:
        raise RenderError('SEGMENTATION_FAILED', 'Segmenter did not return a valid mask and report.') from exc
    return mask, {'method': 'apple-vision-single-instance', **metadata, 'sha256': sha256(maskfile)}


def _edge_evidence_bbox(alpha):
    return alpha.point(lambda value: 255 if value >= EDGE_ALPHA_THRESHOLD else 0).getbbox()


def framing_candidates(source, mask, head_box=None, protected_boxes=None, anchor=None, upper_body_box=None,
                       *, _margin_fraction=1, _background_scale=None, _relax_edges=False):
    """Prefer the original full-bleed crop; fit protected source pixels before filling gaps."""
    if source.size != mask.size:
        raise RenderError('MASK_SIZE', f'Mask {mask.size} does not match oriented source {source.size}.',
                          'Create a mask from the EXIF-oriented source, at the same pixel dimensions.')
    if mask.getbbox() is None or mask.getextrema()[1] < 128:
        raise RenderError('EMPTY_MASK', 'The mask does not contain a foreground subject.')
    cover_scale = max(PANEL[0] / source.width, PANEL[1] / source.height)
    scale = cover_scale if _background_scale is None else _background_scale
    resized = (math.ceil(source.width * scale), math.ceil(source.height * scale))
    raster_scale = [resized[i] / source.size[i] for i in (0, 1)]
    source_bbox = mask.getbbox()
    edge_bbox = _edge_evidence_bbox(mask)
    source_edge_cuts = [edge_bbox[0] == 0, edge_bbox[1] == 0,
                        edge_bbox[2] == source.width, edge_bbox[3] == source.height]
    touches_bottom = edge_bbox[3] >= source.height - 2
    fit_scale = min(PANEL[0] / (source_bbox[2] - source_bbox[0]), PANEL[1] / (source_bbox[3] - source_bbox[1]))
    geometry = {
        'source_size': list(source.size), 'subject_bbox': list(source_bbox),
        'panel_size': list(PANEL), 'alpha_support': 'all nonzero source alpha',
        'minimum_cover_scale': cover_scale, 'edge_evidence_alpha_threshold': EDGE_ALPHA_THRESHOLD,
        'source_edge_cuts': source_edge_cuts, 'safety_margins_reduced': _margin_fraction == 0,
        'maximum_subject_scale': fit_scale,
        'subject_size_at_cover': [(source_bbox[2] - source_bbox[0]) * cover_scale,
                                  (source_bbox[3] - source_bbox[1]) * cover_scale],
        'background_size_at_subject_fit': [source.width * fit_scale, source.height * fit_scale],
    }

    def crop_bounds(box):
        result = []
        for i in (0, 1):
            low = math.ceil(box[i + 2] * raster_scale[i] - PANEL[i] - 1e-8)
            high = math.floor(box[i] * raster_scale[i] + 1e-8)
            pin = _background_scale is None or not _relax_edges or resized[i] >= PANEL[i]
            if pin and (_background_scale is None or source_edge_cuts[i]):
                low = max(0, low)
            if pin and (_background_scale is None or source_edge_cuts[i + 2]):
                high = min(resized[i] - PANEL[i], high)
            result.append((low, high))
        return result

    def feasible(bounds):
        return all(low <= high for low, high in bounds)

    def union(a, b):
        return [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]

    def pixels(box):
        return [box[i] * source.size[i % 2] for i in range(4)]

    head_pixels, head_margin, required = None, 0, None
    if head_box is not None:
        normalized_box(head_box, 'head_box')
        head_pixels = pixels(head_box)
        region = (math.floor(head_pixels[0]), math.floor(head_pixels[1]),
                  math.ceil(head_pixels[2]), math.ceil(head_pixels[3]))
        if mask.crop(region).getbbox() is None:
            raise RenderError('HEAD_REGION_INVALID', 'The supplied head box contains no foreground alpha.',
                              'Check the complete-head annotation and aligned mask.')
        head_margin = _margin_fraction * max(2, .02 * max(head_pixels[2] - head_pixels[0], head_pixels[3] - head_pixels[1]))
        panel_margin = head_margin * max(raster_scale)
        required = [max(0, head_pixels[0] - panel_margin / raster_scale[0]),
                    max(0, head_pixels[1] - panel_margin / raster_scale[1]),
                    min(source.width, head_pixels[2] + panel_margin / raster_scale[0]),
                    min(source.height, head_pixels[3] + panel_margin / raster_scale[1])]
        geometry.update({'head_box_source': head_pixels, 'head_margin_source_pixels': head_margin})
    if upper_body_box is not None:
        normalized_box(upper_body_box, 'upper_body_box')
        body_pixels = pixels(upper_body_box)
        if head_pixels and any(body_pixels[i] > head_pixels[i] if i < 2 else body_pixels[i] < head_pixels[i] for i in range(4)):
            raise RenderError('INVALID_CONFIG', 'upper_body_box must include head_box.')
    else:
        body_pixels = list(source_bbox)
    required = body_pixels if required is None else union(required, body_pixels)
    geometry['upper_body_box_source'] = body_pixels
    geometry['body_protection_source'] = 'upper_body_box' if upper_body_box is not None else 'complete-alpha-bounds'
    for box in protected_boxes or []:
        normalized_box(box, 'protected_boxes entry')
        values = pixels(box)
        padded = [max(0, values[0] - 2 * _margin_fraction), max(0, values[1] - 2 * _margin_fraction),
                  min(source.width, values[2] + 2 * _margin_fraction), min(source.height, values[3] + 2 * _margin_fraction)]
        required = padded if required is None else union(required, padded)
    if anchor is not None:
        normalized_point(anchor, 'anchor')
        ax, ay = anchor[0] * source.width, anchor[1] * source.height
        point_box = [max(0, ax - 8 * _margin_fraction / raster_scale[0]), max(0, ay - 8 * _margin_fraction / raster_scale[1]),
                     min(source.width, ax + 8 * _margin_fraction / raster_scale[0]), min(source.height, ay + 8 * _margin_fraction / raster_scale[1])]
        required = point_box if required is None else union(required, point_box)
    if required[1] > edge_bbox[1]:
        geometry['mask_top_guard'] = {'source_y': edge_bbox[1], 'previous_required_y': required[1]}
        required = [required[0], edge_bbox[1], required[2], required[3]]
    geometry.update({'protected_boxes': protected_boxes or [], 'requested_anchor': anchor,
                     'required_region_source': required})
    if required is not None and (required[0] < 0 or required[1] < 0 or required[2] > source.width or
                                 required[3] > source.height or not feasible(crop_bounds(required))):
        if _margin_fraction:
            return framing_candidates(source, mask, head_box, protected_boxes, anchor, upper_body_box,
                                      _margin_fraction=0, _background_scale=_background_scale,
                                      _relax_edges=_relax_edges)
        if _background_scale is None:
            fit = min((PANEL[i] - 2) / (required[i + 2] - required[i]) for i in (0, 1))
            return framing_candidates(source, mask, head_box, protected_boxes, anchor, upper_body_box,
                                      _background_scale=min(cover_scale, fit), _relax_edges=_relax_edges)
        opposite = any(source_edge_cuts[i] and source_edge_cuts[i + 2] and resized[i] < PANEL[i] for i in (0, 1))
        raise RenderError('SOURCE_EDGE_CONFLICT' if opposite else 'ORIGINAL_LAYOUT_CONFLICT',
                          'Opposite source-edge cuts cannot both meet the canvas after the protected region is fitted.' if opposite else
                          'The protected source region and existing source-edge cuts cannot share a valid panel transform.',
                          'Keep the original subject pixels.', geometry)
    complete = source_bbox if required is None else union(source_bbox, required)
    bounds = crop_bounds(complete)
    body_crop = not feasible(bounds)
    if body_crop:
        bounds = crop_bounds(required)
    preferred = [(resized[0] - PANEL[0]) // 2,
                 resized[1] - PANEL[1] if touches_bottom else (resized[1] - PANEL[1]) // 2]
    if body_crop:
        preferred[1] = round(required[1] * raster_scale[1] - 48)
    if _background_scale is not None:
        for i in (0, 1):
            if _relax_edges and resized[i] < PANEL[i]:
                center = (required[i] + required[i + 2]) * raster_scale[i] / 2
                preferred[i] = max(bounds[i][0], min(bounds[i][1], round(center - PANEL[i] / 2)))
                if source_edge_cuts[i + 2] and not source_edge_cuts[i] and bounds[i][0] <= resized[i] - PANEL[i] <= bounds[i][1]:
                    preferred[i] = resized[i] - PANEL[i]
                elif source_edge_cuts[i] and not source_edge_cuts[i + 2] and bounds[i][0] <= 0 <= bounds[i][1]:
                    preferred[i] = 0
            elif source_edge_cuts[i]:
                preferred[i] = 0
            elif source_edge_cuts[i + 2]:
                preferred[i] = resized[i] - PANEL[i]
            elif resized[i] < PANEL[i]:
                if i == 0:
                    # For vertical portraits needing horizontal background expansion with no side body cuts,
                    # place the subject gracefully near golden slightly-left-of-center (43% width) instead of
                    # slamming the photo flush against x=0, balancing composition and halving each side's gap!
                    center = (required[0] + required[2]) * raster_scale[0] / 2
                    target_x = PANEL[0] * 0.43
                    preferred[0] = max(bounds[0][0], min(bounds[0][1], round(center - target_x)))
                else:
                    edges = [offset for offset in (0, resized[i] - PANEL[i]) if bounds[i][0] <= offset <= bounds[i][1]]
                    if edges:
                        center = (required[i] + required[i + 2]) * raster_scale[i] / 2
                        preferred[i] = min(edges, key=lambda offset: abs(center - offset - PANEL[i] / 2))
    axes = [list(dict.fromkeys((max(low, min(high, wanted)), low, high)))
            for (low, high), wanted in zip(bounds, preferred)]
    offsets = [(x, y) for x in axes[0] for y in axes[1]]
    offsets.sort(key=lambda p: abs(p[0] - preferred[0]) + abs(p[1] - preferred[1]))
    frames = []
    for x, y in offsets:
        frame = {
            'uniform_scale': scale, 'raster_scale': raster_scale, 'resized': list(resized), 'crop_offset': [x, y],
            'bottom_aligned': touches_bottom and y == resized[1] - PANEL[1],
            'geometry': geometry, 'crop_candidates': len(offsets), 'body_crop': body_crop,
            'layout_mode': 'full-bleed' if _background_scale is None else 'background-fill',
            'photo_rect': [max(0, -x), max(0, -y), min(PANEL[0], resized[0] - x), min(PANEL[1], resized[1] - y)],
            'source_edges': [edge_bbox[0] * raster_scale[0] <= x, edge_bbox[1] * raster_scale[1] <= y,
                             edge_bbox[2] * raster_scale[0] >= x + PANEL[0], edge_bbox[3] * raster_scale[1] >= y + PANEL[1]],
        }
        if head_pixels is not None:
            box = [head_pixels[i] * raster_scale[i % 2] - (x, y)[i % 2] for i in range(4)]
            clearance = [box[0], box[1], PANEL[0] - box[2], PANEL[1] - box[3]]
            margins = [min(panel_margin, head_pixels[0] * raster_scale[0]),
                       min(panel_margin, head_pixels[1] * raster_scale[1]),
                       min(panel_margin, (source.width - head_pixels[2]) * raster_scale[0]),
                       min(panel_margin, (source.height - head_pixels[3]) * raster_scale[1])]
            frame['head_crop_check'] = {
                'head_box_source': head_pixels, 'head_box_panel': box,
                'head_inside': all(c >= m - 1e-8 for c, m in zip(clearance, margins)),
                'clearance_pixels': clearance, 'margin_pixels': min(margins), 'margins_pixels': margins,
            }
        frame['upper_body_check'] = {
            'box_source': body_pixels,
            'box_panel': [body_pixels[i] * raster_scale[i % 2] - (x, y)[i % 2] for i in range(4)],
            'annotation_source': geometry['body_protection_source'],
        }
        frames.append(frame)
    return frames


def prepare_subject(source, mask, framing=None):
    framing = dict(framing or framing_candidates(source, mask)[0])
    resized = tuple(framing['resized'])
    left, top = framing['crop_offset']
    rect = framing.get('photo_rect', [0, 0, *PANEL])
    crop = (left + rect[0], top + rect[1], left + rect[2], top + rect[3])
    photo = Image.new('RGBA', PANEL)
    alpha = Image.new('L', PANEL)
    photo.paste(source.convert('RGB').resize(resized, Image.Resampling.LANCZOS).crop(crop), tuple(rect[:2]))
    alpha.paste(mask.resize(resized, Image.Resampling.LANCZOS).crop(crop), tuple(rect[:2]))
    bbox = alpha.getbbox()
    if bbox is None or bbox[2] - bbox[0] < 120 or bbox[3] - bbox[1] < 200:
        raise RenderError('SUBJECT_TOO_SMALL', 'The subject is too small after the fixed panel crop.')
    canonical = photo.crop(bbox)
    canonical.putalpha(alpha.crop(bbox))
    panel_edges = (0, 0, *PANEL)
    edge_bbox = _edge_evidence_bbox(alpha)
    visible_edges = [edge_bbox is not None and edge_bbox[i] == panel_edges[i] for i in range(4)]
    source_boundaries = (-left, -top, resized[0] - left, resized[1] - top)
    original_cuts = framing.get('geometry', {}).get('source_edge_cuts')
    if original_cuts is None:
        original_bbox = _edge_evidence_bbox(mask)
        original_cuts = [original_bbox is not None and original_bbox[i] == (0, 0, *source.size)[i] for i in range(4)]
    framing['source_cut_edges'] = [visible_edges[i] and original_cuts[i] and source_boundaries[i] == panel_edges[i] for i in range(4)]
    framing['crop_cut_edges'] = [visible_edges[i] and (source_boundaries[i] < panel_edges[i] if i < 2 else source_boundaries[i] > panel_edges[i]) for i in range(4)]
    framing['source_edges'] = [o or c for o, c in zip(framing['source_cut_edges'], framing['crop_cut_edges'])]
    return photo, alpha, canonical, bbox, framing


def _cover_resize_panel(image: Image.Image) -> Image.Image:
    """Cover-crop and resize any landscape/3:2 expanded background image cleanly to exact 1200x800 PANEL."""
    w, h = image.size
    scale = max(PANEL[0] / w, PANEL[1] / h)
    nw, nh = max(PANEL[0], round(w * scale)), max(PANEL[1], round(h * scale))
    resized = image.resize((nw, nh), Image.Resampling.LANCZOS)
    x0, y0 = (nw - PANEL[0]) // 2, (nh - PANEL[1]) // 2
    return resized.crop((x0, y0, x0 + PANEL[0], y0 + PANEL[1]))


def fill_photo_background(config, photo, transform, canonical, work, report, subject_alpha=None):
    """Use supplied 3:2 expanded background_image directly, or use full-bleed original photo with zero scripts."""
    rect = transform['photo_rect']
    missing = PANEL[0] * PANEL[1] - (rect[2] - rect[0]) * (rect[3] - rect[1])
    bg_path = config.get('background_image')
    metadata = {
        'required': bool(missing),
        'filled_pixels': missing,
        'coverage_rect': list(rect),
        'generated_foreground_used': False,
        'canonical_unchanged': True,
    }
    report['background'] = metadata

    if bg_path is not None:
        canonical_bytes = canonical.tobytes()
        try:
            with Image.open(bg_path) as im:
                bg_rgb = _cover_resize_panel(ImageOps.exif_transpose(im).convert('RGB'))
        except (OSError, ValueError) as exc:
            raise RenderError('BACKGROUND_IMAGE_INVALID', f'Could not read background_image: {exc}',
                              'Pass a readable local 3:2 PNG/JPG path in background_image.') from exc
        if canonical.tobytes() != canonical_bytes:
            raise RenderError('CANONICAL_CHANGED', 'The canonical subject changed during background loading.')
        metadata.update({
            'method': 'direct-3x2-background',
            'image_generation_used': True,
            'background_image': str(bg_path),
            'seamless_direct': True,
        })
        report['image_generation_used'] = True
        return bg_rgb.convert('RGBA')

    if not missing:
        metadata.update({'method': 'not-required', 'image_generation_used': False, 'source_pixels_unchanged': True})
        report['image_generation_used'] = False
        return photo

    # Original photo cannot cover 3:2 full-bleed without background_image -> ask host to expand original photo's
    # real background directly into a clean 3:2 image (no padded request script needed!).
    prompt = (
        '基于这张原图的真实环境背景，去除人物，将背景自然无缝地向外扩展为一张完整的 3:2（1200×800）横幅纯净背景图；'
        '保持原图的光线、色调、墙面/天空/风景质感与景深完全一致，无拼接缝、无人物、无文字、无水印。'
    )
    details = {
        'requested_model': 'Seedream 5.0 Pro',
        'target_size': list(PANEL),
        'source_image': str(config['source']),
        'prompt': prompt,
        'instructions': [
            '直接以原图作为参考调用宿主生图模型（Seedream 5.0 Pro），按原图背景自然扩展生成一张完整 3:2 纯净背景图（不含人物）。',
            '将生成的 3:2 背景图上传到沙箱，在原 JSON 中增加 "background_image": "<沙箱路径>" 后重新运行同一命令。',
        ],
    }
    metadata.update({'status': 'needs_background', **details})
    raise RenderError(
        'NEED_BACKGROUND',
        'The source photo cannot fill the 3:2 upper panel without cropping the protected subject; provide a 3:2 expanded background_image.',
        'Use the host image-generation tool directly on the original photo to expand its background cleanly to 3:2, set background_image, and rerun.',
        details,
    )


def _feather_floating_cuts(layer, edges, position):
    """Soften a photo cut that cannot meet the canvas edge after adaptive scaling/shifting."""
    w, h = layer.size
    x, y = position
    floating = [edges[0] and x > 3, edges[1] and y > PANEL[1] + 3,
                edges[2] and x + w < CANVAS[0] - 3, edges[3] and y + h < CANVAS[1] - 3]
    if not any(floating):
        return layer, floating
    fade_x = max(14, min(56, round(w * .07)))
    fade_y = max(14, min(56, round(h * .07)))

    def profile(length, fade, start, end):
        values = []
        for i in range(length):
            value = 1.0
            if start and i < fade:
                value = min(value, (i + 1) / fade)
            if end and i >= length - fade:
                value = min(value, (length - i) / fade)
            values.append(round(255 * value * value))
        return values

    horizontal = Image.new('L', (w, 1))
    horizontal.putdata(profile(w, fade_x, floating[0], floating[2]))
    vertical = Image.new('L', (1, h))
    vertical.putdata(profile(h, fade_y, floating[1], floating[3]))
    ramp = ImageChops.darker(horizontal.resize((w, h), Image.Resampling.NEAREST),
                             vertical.resize((w, h), Image.Resampling.NEAREST))
    result = layer.copy()
    result.putalpha(ImageChops.multiply(layer.getchannel('A'), ramp))
    return result, floating


def _silhouette_area(alpha):
    return sum(alpha.histogram()[128:])


def _upper_seam_start_candidates(alpha, bbox, title_center_x, side):
    """Choose natural start point(s) on the split seam y=800 directly under the upper silhouette."""
    px = alpha.load()
    # Inspect the bottom strip of upper panel (y = 794..799) to see where silhouette meets the split seam
    bottom_xs = [x for x in range(bbox[0], bbox[2]) if any(px[x, y] >= 128 for y in range(max(0, PANEL[1] - 6), PANEL[1]))]
    if bottom_xs:
        sx0, sx1 = min(bottom_xs), max(bottom_xs)
        # In the reference, the red dashed line emerges right beneath the silhouette's title center (~423px on 1200)
        # slightly toward the open side if helpful.
        cands = [
            max(sx0 + 18, min(sx1 - 18, round(title_center_x))),
            max(sx0 + 18, min(sx1 - 18, round((sx0 + sx1) / 2))),
            max(sx0 + 18, min(sx1 - 18, round(title_center_x + (-60 if side == 'left' else 60)))),
            max(sx0 + 18, min(sx1 - 18, round(title_center_x + (60 if side == 'left' else -60)))),
        ]
        return [(x, float(PANEL[1])) for x in dict.fromkeys(cands)], float(PANEL[1])

    # Subject does not touch y=800 (e.g. full-body jumping pose): anchor at its bottom contour!
    y_bot = bbox[3] - 1
    row_xs = [x for x in range(bbox[0], bbox[2]) if px[x, y_bot] >= 128]
    cx = round((min(row_xs) + max(row_xs)) / 2) if row_xs else round(title_center_x)
    return [(cx, float(y_bot)), (round(title_center_x), float(PANEL[1]))], float(y_bot)


def _lower_contour_end_candidates(lower_alpha, lower_pos, side, supplied_anchor=None):
    """Find graceful shoulder/arm contour contact points on the open side of the lower cutout."""
    lx, ly = lower_pos
    lw, lh = lower_alpha.size
    px = lower_alpha.load()
    if supplied_anchor is not None:
        return [supplied_anchor]

    candidates = []
    # Reference connects at ~68–76% down the lower cutout (outer shoulder/jacket edge).
    for frac in (0.72, 0.64, 0.78, 0.56, 0.84, 0.46):
        y_local = max(4, min(lh - 5, round(lh * frac)))
        row_xs = [x for x in range(lw) if px[x, y_local] >= 128]
        if not row_xs:
            continue
        x_edge = min(row_xs) if side == 'left' else max(row_xs)
        # Tuck 4px inward so the dashed thread slips cleanly behind the lower cutout silhouette!
        x_tuck = x_edge + (4 if side == 'left' else -4)
        pt = (float(lx + x_tuck), float(ly + y_local))
        if 24 <= pt[0] <= CANVAS[0] - 24 and PANEL[1] + 80 <= pt[1] <= CANVAS[1] - 24:
            candidates.append(pt)
    return candidates


def _lower_positions_for_loop(bbox, layer, edges, preferred_side=None, allow_shift_edge=False):
    """Order lower cutout positions to create clean open paper space for the red dashed loop."""
    w, h = layer.size
    margin_x = min(24, max(0, (CANVAS[0] - w) // 2))
    margin_y = min(24, max(0, (PANEL[1] - h) // 2))

    if edges[3] or h >= PANEL[1]:
        ys = [CANVAS[1] - h]
    elif edges[1]:
        ys = [PANEL[1]]
    else:
        ys = [CANVAS[1] - h - margin_y, PANEL[1] + (PANEL[1] - h) // 2]
    ys = [max(PANEL[1], min(CANVAS[1] - h, y)) for y in dict.fromkeys(ys)]

    if w >= CANVAS[0]:
        xs = [0]
    elif not allow_shift_edge and edges[0] and edges[2]:
        xs = [(CANVAS[0] - w) // 2]
    elif not allow_shift_edge and edges[0]:
        xs = [0]
    elif not allow_shift_edge and edges[2]:
        xs = [CANVAS[0] - w]
    else:
        low = 0 if edges[0] else margin_x
        high = CANVAS[0] - w if edges[2] else CANVAS[0] - w - margin_x
        if low > high:
            low = high = (CANVAS[0] - w) // 2
        orig = max(low, min(high, bbox[0]))
        orig_left_room = orig
        orig_right_room = CANVAS[0] - (orig + w)
        # Prefer vertical alignment with upper silhouette (orig) when open margin is already generous (>=260px),
        # otherwise gently shift right/left to give the red dashed loop comfortable open paper.
        shift_right = max(low, min(high, max(orig + 120, round(CANVAS[0] - w - max(40, (CANVAS[0] - w) * 0.22)))))
        shift_left = max(low, min(high, min(orig - 120, round(max(40, (CANVAS[0] - w) * 0.22)))))
        center = (low + high) // 2
        if preferred_side == 'right':
            xs = [orig, shift_left, center, low, shift_right, high] if orig_right_room >= 260 else [shift_left, orig, center, low, shift_right, high]
        else:
            xs = [orig, shift_right, center, high, shift_left, low] if orig_left_room >= 260 else [shift_right, orig, center, high, shift_left, low]
    xs = list(dict.fromkeys(xs))
    return [(x, y) for y in ys for x in xs]


def _route_dashed_loop_for_frame(
    config, alpha, canonical, bbox, transform, wc_layout, templates, ratios=(1.0, 0.90, 0.82, 0.74, 0.66, 0.58)
):
    """Jointly place the lower cutout and route the crisp single-loop red dashed thread."""
    edges = list(transform['source_edges'])
    original_cuts = transform.get('geometry', {}).get('source_edge_cuts') or [False] * 4
    rect = transform['photo_rect']
    for i in range(4):
        if original_cuts[i] and abs(bbox[i] - rect[i]) <= 1:
            edges[i] = True

    title_cx = wc_layout['title']['center'][0]
    explicit_side = config.get('loop_side')
    attempts = 0

    for ratio in ratios:
        if ratio == 1.0:
            base_layer = canonical
        else:
            size = (max(1, round(canonical.width * ratio)), max(1, round(canonical.height * ratio)))
            base_layer = canonical.resize(size, Image.Resampling.LANCZOS)
        real_ratio = base_layer.width / canonical.width
        allow_shift_edge = ratio < 1.0 or (edges[0] and not edges[2] and base_layer.width < CANVAS[0] - 180)
        positions = _lower_positions_for_loop(bbox, base_layer, edges, explicit_side, allow_shift_edge=allow_shift_edge)

        for pos in positions:
            lx, ly = pos
            left_space = lx
            right_space = CANVAS[0] - (lx + base_layer.width)
            if explicit_side:
                sides = [explicit_side]
            else:
                # Prefer LEFT (matching reference video!) whenever left has decent open space (>= 180px),
                # otherwise pick the wider side first.
                if left_space >= 180 and left_space >= right_space * 0.65:
                    sides = ['left', 'right']
                elif right_space > left_space:
                    sides = ['right', 'left']
                else:
                    sides = ['left', 'right']

            layer, floating = _feather_floating_cuts(base_layer, edges, pos)
            lower_alpha = layer.getchannel('A')
            protected = Image.new('L', CANVAS, 0)
            protected.paste(lower_alpha, pos)

            supplied_end = None
            if 'anchor' in config:
                # Map source anchor onto lower layer
                ax = config['anchor'][0] * transform['geometry']['source_size'][0] * transform['raster_scale'][0] - transform['crop_offset'][0]
                ay = config['anchor'][1] * transform['geometry']['source_size'][1] * transform['raster_scale'][1] - transform['crop_offset'][1]
                supplied_end = (pos[0] + (ax - bbox[0]) * real_ratio, pos[1] + (ay - bbox[1]) * real_ratio)

            for side in sides:
                open_space = left_space if side == 'left' else right_space
                if open_space < 90 and ratio > ratios[-1]:
                    continue
                starts, y_min_bound = _upper_seam_start_candidates(alpha, bbox, title_cx, side)
                ends = _lower_contour_end_candidates(lower_alpha, pos, side, supplied_anchor=supplied_end)
                for start in starts[:3]:
                    for end in ends[:4]:
                        if math.dist(start, end) < 120:
                            continue
                        attempts += 1
                        try:
                            route = connector.choose_safe_dashed_loop(
                                templates, start, end, CANVAS, protected, side=side,
                                y_min_bound=y_min_bound, stroke_width=3.5, dash_length=14.0,
                                gap_length=3.4, seed=config['seed'],
                            )
                            return {
                                'lower_pos': pos,
                                'lower_layer': layer,
                                'lower_ratio': real_ratio,
                                'floating_cuts': floating,
                                'start': start,
                                'end': end,
                                'route': route,
                                'routing_attempts': attempts,
                            }
                        except ValueError:
                            continue
    raise RenderError('NO_SAFE_LAYOUT', 'Could not route the lower dashed red loop cleanly around the subject.',
                      'Check mask cleanliness and head_box/upper_body_box annotations.')


ADAPTIVE_TRIGGERS = ('NO_SAFE_LAYOUT', 'ORIGINAL_LAYOUT_CONFLICT', 'SOURCE_EDGE_CONFLICT',
                     'WORDCLOUD_DOES_NOT_FIT', 'SUBJECT_TOO_SMALL')
ADAPTIVE_BODY_FRACTIONS = (1.0, .84, .70, .58, .48, .40)


def _build_candidate_frames(config, source, mask, adaptive=False):
    width, height = source.size
    subject = mask.getbbox()
    head = config.get('head_box')
    if head is not None:
        region = (math.floor(head[0] * width), math.floor(head[1] * height),
                  math.ceil(head[2] * width), math.ceil(head[3] * height))
        if mask.crop(region).getbbox() is None:
            head = None
    body = config.get('upper_body_box') or [subject[0] / width, subject[1] / height,
                                            subject[2] / width, subject[3] / height]
    if head is not None:
        body = [min(body[0], head[0]), min(body[1], head[1]), max(body[2], head[2]), max(body[3], head[3])]

    entries, seen = [], set()

    def add(frames, info_dict):
        for frame in frames[:4]:
            key = (frame['layout_mode'], round(frame['uniform_scale'], 6), tuple(frame['crop_offset']))
            if key in seen:
                continue
            seen.add(key)
            frame = dict(frame)
            frame['adaptive'] = dict(info_dict)
            entries.append(frame)

    cover = max(PANEL[0] / width, PANEL[1] / height)
    subj_h_cover = (subject[3] - subject[1]) * cover
    subj_w_cover = (subject[2] - subject[0]) * cover

    if not adaptive:
        # Strict pass: check if subject is distant/small -> add portrait zoom candidate first if helpful,
        # otherwise classic strict full-bleed / background-fill framing.
        frames = framing_candidates(source, mask, head, config.get('protected_boxes'),
                                    config.get('anchor'), config.get('upper_body_box'))
        prefer_side = config.get('background', {}).get('prefer_side')
        if prefer_side is not None and frames[0]['layout_mode'] == 'background-fill':
            def side_priority(frame):
                left, right = frame['photo_rect'][0], PANEL[0] - frame['photo_rect'][2]
                preferred, opposite = (left, right) if prefer_side == 'left' else (right, left)
                return preferred == 0, opposite
            frames = sorted(frames, key=side_priority)
        for f in frames:
            f = dict(f)
            f['adaptive'] = {'used': False}
            entries.append(f)
        return entries

    # Adaptive pass: gradually relax upper_body_box bottom fraction, try zoom-in for distant subjects,
    # and relax source edges as last resort (preferring full-bleed over background-fill).
    for relaxed in (False, True):
        for fraction in ADAPTIVE_BODY_FRACTIONS:
            bottom = body[1] + (body[3] - body[1]) * fraction
            if head is not None:
                bottom = max(bottom, min(body[3], head[3] + (head[3] - head[1]) * .12))
            box = [body[0], body[1], body[2], min(1.0, bottom)]
            if box[3] <= box[1]:
                continue
            try:
                frames = framing_candidates(source, mask, head, config.get('protected_boxes'),
                                            config.get('anchor'), box, _relax_edges=relaxed)
            except RenderError as exc:
                if exc.code in ('SOURCE_EDGE_CONFLICT', 'ORIGINAL_LAYOUT_CONFLICT'):
                    continue
                raise
            add(frames, {'used': True, 'body_fraction': fraction, 'upper_body_box_used': [round(v, 4) for v in box],
                         'relaxed_edges': relaxed, 'zoomed_in': False})

    # Distant / small subject zoom so the silhouette is large enough to hold the 91-word cloud cleanly
    if subj_h_cover < 580 or subj_w_cover < 360:
        for target_h in (680, 620, 740):
            factor = max(1.15, target_h / max(1.0, subj_h_cover))
            factor = min(factor, 8.0, 770 / max(1.0, subj_h_cover), 980 / max(1.0, subj_w_cover))
            if factor <= 1.05:
                continue
            zoom = cover * factor
            for fraction in (1.0, 0.72, 0.55):
                bottom = body[1] + (body[3] - body[1]) * fraction
                if head is not None:
                    bottom = max(bottom, min(body[3], head[3] + (head[3] - head[1]) * .15))
                box = [body[0], body[1], body[2], min(1.0, bottom)]
                try:
                    frames = framing_candidates(source, mask, head, config.get('protected_boxes'),
                                                config.get('anchor'), box, _background_scale=zoom)
                    add(frames, {'used': True, 'body_fraction': fraction, 'upper_body_box_used': [round(v, 4) for v in box],
                                 'relaxed_edges': False, 'zoomed_in': True})
                except RenderError as exc:
                    if exc.code not in ('SOURCE_EDGE_CONFLICT', 'ORIGINAL_LAYOUT_CONFLICT'):
                        raise

    def full_bleed(frame):
        return frame['photo_rect'] == [0, 0, *PANEL]

    def coverage(frame):
        rect = frame['photo_rect']
        return (rect[2] - rect[0]) * (rect[3] - rect[1])

    entries.sort(key=lambda frame: (not full_bleed(frame), frame['adaptive'].get('relaxed_edges', False), -coverage(frame)))
    return entries


def solve_composition(config, source, mask, report):
    """Find best upper framing + silhouette word cloud + lower cutout + red dashed loop."""
    connector.load_python_image_backend()
    templates = connector.load_templates(DASHED_TEMPLATES)
    report['framing_attempts'] = []

    def try_frames(frames, is_adaptive):
        best_result = None
        last_error = None
        for frame in frames[:12]:
            try:
                photo, alpha, canonical, bbox, transform = prepare_subject(source, mask, frame)
                area = _silhouette_area(alpha)
                # Ensure silhouette is comfortably sized for 91 Chinese words (trigger adaptive zoom if too tiny)
                if not is_adaptive and (area < 150000 or (bbox[3] - bbox[1]) < 420):
                    raise RenderError('SUBJECT_TOO_SMALL', 'The subject silhouette is small for a dense 91-word cloud; zooming in via adaptive stage.')
                head_panel = transform.get('head_crop_check', {}).get('head_box_panel')
                try:
                    wc_layout = wordcloud_layout.compute_wordcloud_layout(
                        alpha, bbox, config['title'], config['words'],
                        bold_font_path=FONT_BOLD, light_font_path=FONT_LIGHT,
                        head_box_panel=head_panel,
                    )
                except ValueError as exc:
                    raise RenderError('WORDCLOUD_DOES_NOT_FIT', str(exc)) from exc
                if not is_adaptive and not wc_layout['all_fit']:
                    raise RenderError('WORDCLOUD_DOES_NOT_FIT', 'Not all words fit at strict framing; trying adaptive framing.')
                ratios = (1.0,) if not is_adaptive else (1.0, 0.90, 0.82, 0.74, 0.66, 0.58)
                loop_res = _route_dashed_loop_for_frame(
                    config, alpha, canonical, bbox, transform, wc_layout, templates, ratios=ratios,
                )
                report['framing_attempts'].append({
                    'layout_mode': transform['layout_mode'],
                    'crop_offset': transform['crop_offset'],
                    'word_size': wc_layout['word_size'],
                    'placed_words': wc_layout['placed_count'],
                    'lower_scale_ratio': round(loop_res['lower_ratio'], 4),
                    'result': 'passed',
                    'adaptive': is_adaptive,
                })
                if is_adaptive:
                    kind = 'full-bleed' if transform['photo_rect'] == [0, 0, *PANEL] else 'background-fill'
                    if frame.get('adaptive', {}).get('zoomed_in'):
                        kind = 'zoom-' + kind
                    transform['layout_mode'] = 'adaptive-' + kind
                return photo, alpha, canonical, bbox, transform, wc_layout, loop_res, frame.get('adaptive', {'used': is_adaptive})
            except RenderError as exc:
                if exc.code not in ADAPTIVE_TRIGGERS:
                    raise
                last_error = exc
                report['framing_attempts'].append({
                    'layout_mode': frame['layout_mode'],
                    'crop_offset': frame['crop_offset'],
                    'result': exc.code,
                    'adaptive': is_adaptive,
                })
        raise last_error or RenderError('NO_SAFE_LAYOUT', 'No framing candidate succeeded.')

    strict_error = None
    try:
        strict_frames = _build_candidate_frames(config, source, mask, adaptive=False)
        res = try_frames(strict_frames, is_adaptive=False)
        report['adaptive'] = {'used': False}
        return res
    except RenderError as exc:
        if exc.code not in ADAPTIVE_TRIGGERS:
            raise
        strict_error = exc

    adaptive_frames = _build_candidate_frames(config, source, mask, adaptive=True)
    res = try_frames(adaptive_frames, is_adaptive=True)
    adaptive_meta = dict(res[7])
    adaptive_meta.update({
        'used': True,
        'trigger': strict_error.code,
        'trigger_message': strict_error.message,
        'lower_scale_ratio': round(res[6]['lower_ratio'], 4),
        'floating_cut_edges_feathered': res[6]['floating_cuts'],
    })
    report['adaptive'] = adaptive_meta
    return res


def render(config, out, report):
    work, outputs = out / 'work', out / 'outputs'
    work.mkdir(parents=True, exist_ok=True)
    outputs.mkdir(parents=True, exist_ok=True)
    final_mp4 = outputs / 'final.mp4'
    final_mp4.unlink(missing_ok=True)

    required_assets = (FONT_LIGHT, FONT_BOLD, PAPER, DASHED_TEMPLATES, BGM, DEFAULT_COPY)
    for asset in required_assets:
        if not asset.is_file():
            raise RenderError('ASSET_MISSING', str(asset), 'Restore the bundled original asset.')
    report['assets'] = {str(asset.relative_to(ROOT)): sha256(asset) for asset in required_assets}

    if not video_export.find_ffmpeg():
        raise RenderError('DEPENDENCY_MISSING', 'ffmpeg is required to export the final MP4 video with BGM.',
                          'Install ffmpeg in the sandbox environment.')

    paper_style = config.get('paper_style', 'letterhead')
    check_font_coverage(FONT_BOLD, [config['title']] + (['2027'] if paper_style == 'letterhead' else []))
    check_font_coverage(FONT_LIGHT, list(config['words']) + (['岁岁常欢愉'] if paper_style == 'letterhead' else []))
    report['glyph_coverage'] = 'passed'

    try:
        with Image.open(config['source']) as im:
            source = ImageOps.exif_transpose(im).convert('RGB')
    except OSError as exc:
        raise RenderError('SOURCE_UNREADABLE', str(exc)) from exc
    report['source'] = {'path': str(config['source']), 'sha256': sha256(config['source']), 'oriented_size': list(source.size)}

    mask, segmentation = get_mask(config, source, work)
    report['segmentation'] = segmentation
    mask.save(work / 'source-mask.png')

    defaults = wordcloud_layout.load_default_copy(DEFAULT_COPY)
    default_colors = defaults.get('colors', {})
    timing = defaults.get('timing', {})
    fps = int(timing.get('fps', 24))
    duration = float(timing.get('duration', 19.5))
    start_time = float(timing.get('start_time', 1.292))
    end_time = float(timing.get('end_time', 17.667))

    default_paper_hex = DEFAULT_LETTERHEAD_THEME if paper_style == 'letterhead' else default_colors.get('paper', DEFAULT_PAPER_THEME)
    paper_theme = config.get('theme', default_paper_hex)
    silhouette_color = config.get('silhouette', default_colors.get('silhouette', DEFAULT_SILHOUETTE))
    title_color = config.get('accent', default_colors.get('title', DEFAULT_TITLE_COLOR))
    word_color = config.get('word_color', default_colors.get('word', DEFAULT_WORD_COLOR))
    connector_color = config.get('connector_color', config.get('accent', default_colors.get('connector', DEFAULT_CONNECTOR_COLOR)))
    glow_color = config.get('glow')

    palette_info = {
        'theme': paper_theme,
        'silhouette': silhouette_color,
        'title': title_color,
        'word': word_color,
        'connector': connector_color,
        'glow': glow_color,
        'source': 'reference-video-palette',
    }
    report['palette'] = palette_info

    photo, alpha, canonical, bbox, transform, wc_layout, loop_res, _ = solve_composition(config, source, mask, report)
    lower_pos = loop_res['lower_pos']
    lower_layer = loop_res['lower_layer']
    lower_ratio = loop_res['lower_ratio']
    route = loop_res['route']

    def to_lower(box):
        return [(box[i] - bbox[i % 2]) * lower_ratio + lower_pos[i % 2] for i in range(4)]

    canonical.save(work / 'canonical-subject.png')
    alpha.save(work / 'upper-alpha.png')
    report['transform'] = transform
    if 'head_crop_check' in transform:
        check = transform['head_crop_check']
        lower_box = to_lower(check['head_box_panel'])
        clearance = [lower_box[0], lower_box[1] - PANEL[1], CANVAS[0] - lower_box[2], CANVAS[1] - lower_box[3]]
        report['head_crop_check'] = {
            **check, 'upper_head_inside': check['head_inside'],
            'lower_head_box': lower_box, 'lower_clearance_pixels': clearance,
            'lower_head_inside': all(c >= m - 1e-8 for c, m in zip(clearance, check.get('margins_pixels', [check['margin_pixels']] * 4))),
            'annotation_source': 'Agent visual annotation; not semantic head detection',
        }
        if not (report['head_crop_check']['upper_head_inside'] and report['head_crop_check']['lower_head_inside']):
            raise RenderError('HEAD_CROP_UNSUPPORTED', 'The annotated complete head would be clipped in one of the panels.')

    body = transform['upper_body_check']
    upper_box = body['box_panel']
    lower_box = to_lower(upper_box)
    rect = transform['photo_rect']
    report['upper_body_check'] = {
        **body, 'lower_box': lower_box,
        'upper_inside': all(upper_box[i] >= rect[i] - 1e-8 if i < 2 else upper_box[i] <= rect[i] + 1e-8 for i in range(4)),
        'lower_inside': lower_box[0] >= -1e-8 and lower_box[1] >= PANEL[1] - 1e-8 and lower_box[2] <= CANVAS[0] + 1e-8 and lower_box[3] <= CANVAS[1] + 1e-8,
        'semantic_waist_detection': False,
    }
    if not (report['upper_body_check']['upper_inside'] and report['upper_body_check']['lower_inside']):
        raise RenderError('BODY_REGION_CLIPPED', 'The protected visible upper body would be clipped.')

    report['canonical'] = {
        'bbox': list(bbox),
        'sha256': sha256(work / 'canonical-subject.png'),
        'alpha_sha256': hashlib.sha256(canonical.getchannel('A').tobytes()).hexdigest(),
        'created_once': True,
    }

    # Complete missing upper-panel background ONLY if required (two-stage Seedream 5.0 Pro flow)
    photo = fill_photo_background(config, photo, transform, canonical, work, report, subject_alpha=alpha)
    photo.save(work / 'upper-photo.png')

    # Lower warm ivory/New Year letterhead fiber paper
    paper.load_python_image_backend()
    texture = paper.recolor(paper.cover_crop(Image.open(PAPER), *PANEL), paper.parse_color(paper_theme))

    # Compose upper panel base (100% opaque cream silhouette + crisp center title from Frame 0!)
    upper_base = Image.new('RGBA', PANEL)
    upper_base.alpha_composite(photo, (0, 0))
    if paper_style == 'letterhead':
        # Subtle warm festive dusk harmony on background sky only (never tinting cream silhouette or words)
        warm_veil = Image.new('RGBA', PANEL, (255, 198, 134, 13))
        warm_veil.putalpha(ImageChops.multiply(warm_veil.getchannel('A'), ImageChops.invert(alpha)))
        upper_base = Image.alpha_composite(upper_base, warm_veil)
    if glow_color:
        glow = Image.new('RGBA', PANEL, glow_color)
        glow.putalpha(alpha.filter(ImageFilter.GaussianBlur(8)).point(lambda p: round(p * .3)))
        upper_base.alpha_composite(glow, (0, 0))

    cream = Image.new('RGBA', canonical.size, silhouette_color)
    cream.putalpha(canonical.getchannel('A'))
    cream.save(work / 'upper-subject.png')
    lower_layer.save(work / 'lower-subject.png')
    with Image.open(work / 'lower-subject.png') as saved_lower:
        lower_rgb_verified = saved_lower.convert('RGB').tobytes() == lower_layer.convert('RGB').tobytes()
        lower_rgba_verified = saved_lower.convert('RGBA').tobytes() == lower_layer.tobytes()

    upper_base.alpha_composite(cream, (bbox[0], bbox[1]))

    # Render crisp dashed red loop (stitched progressively at opening, then locked under lower cutout)
    stroke = Image.new('RGBA', CANVAS, connector_color)
    stroke.putalpha(route['alpha'])
    stroke.save(work / 'connector.png')

    # Build Option-4 New Year letterhead ornaments & subtle optical edge integration (or classic plain paper)
    if paper_style == 'letterhead':
        lh_info = letterhead.build_letterhead_paper(
            texture,
            lower_layer.getchannel('A'),
            (lower_pos[0], lower_pos[1] - PANEL[1]),
            route['alpha'].crop((0, PANEL[1], CANVAS[0], CANVAS[1])),
            open_side=route['side'],
            font_bold_path=FONT_BOLD,
            font_light_path=FONT_LIGHT,
            seed=config['seed'],
        )
        paper_rgba = lh_info['paper_rgba']
        paper_rgba.convert('RGB').save(work / 'paper.png')
        lower_render_layer = letterhead.apply_optical_edge_wrap(
            lower_layer, lh_info['paper_rgb'], (lower_pos[0], lower_pos[1] - PANEL[1]),
        )
        lanterns = lh_info['lanterns']
        deco_avoid_lower = lh_info['deco_avoid_lower']
        gold_seam = lh_info['gold_seam']
    else:
        texture.save(work / 'paper.png')
        paper_rgba = texture.convert('RGBA')
        lower_render_layer = lower_layer
        lanterns = []
        deco_avoid_lower = None
        gold_seam = False
        lh_info = {'style': 'classic', 'lanterns': [], 'clouds_placed': 0, 'inscription_side': None}

    # Render static center title + timed 91-word pop-in patches clipped strictly to upper_alpha
    title_layer, events = wordcloud_layout.build_render_layers(
        wc_layout, PANEL, alpha, title_color, word_color,
        bold_font_path=FONT_BOLD, light_font_path=FONT_LIGHT,
        fps=fps, duration=duration, start_time=start_time, end_time=end_time,
    )
    upper_base.alpha_composite(title_layer, (0, 0))

    # Plan full-screen editorial A+D New Year fireworks (upper sky + lower paper, avoiding subjects, loop & letterhead deco)
    fw_enabled = bool(config.get('fireworks', True)) and config.get('fireworks_style', 'handdrawn-foil') != 'none'
    firework_plan = (
        fireworks.plan_fullscreen_fireworks(
            alpha, lower_layer.getchannel('A'), lower_pos,
            connector_alpha=route['alpha'],
            upper_photo=photo,
            extra_avoid_lower=deco_avoid_lower,
            seed=config['seed'], duration=duration,
            style=config.get('fireworks_style', 'handdrawn-foil'),
        )
        if fw_enabled
        else None
    )

    # Export final MP4 with exact bundled BGM + editorial motion layers + start/mid/end review sheets
    video_size = tuple(config['video_size'])
    try:
        video_meta = video_export.export_video(
            upper_base_rgba=upper_base,
            paper_rgba=paper_rgba,
            lower_layer=lower_render_layer,
            lower_pos=lower_pos,
            connector_rgba=stroke,
            connector_points=route['points'],
            connector_color=connector_color,
            connector_meta=route,
            upper_alpha=alpha,
            events=events,
            bgm_path=BGM,
            output_mp4=final_mp4,
            work_dir=work,
            fps=fps,
            duration=duration,
            video_size=video_size,
            firework_plan=firework_plan,
            lanterns=lanterns,
            gold_seam=gold_seam,
            seed=config['seed'],
        )
    except Exception as exc:
        raise RenderError('VIDEO_EXPORT_FAILED', str(exc), 'Check ffmpeg availability and writable output directory.') from exc

    report.update({
        'status': 'success',
        'canvas': list(CANVAS),
        'video_size': list(video_size),
        'split_y': PANEL[1],
        'theme': paper_theme,
        'paper_style': paper_style,
        'letterhead': {
            'style': paper_style,
            'lantern_count': len(lanterns),
            'clouds_placed': lh_info.get('clouds_placed', 0),
            'inscription_side': lh_info.get('inscription_side'),
        },
        'accent': title_color,
        'upper_position': [bbox[0], bbox[1]],
        'lower_position': list(lower_pos),
        'lower_scale_ratio': round(lower_ratio, 4),
        'alpha_reused_exactly': cream.getchannel('A').tobytes() == canonical.getchannel('A').tobytes(),
        'lower_rgb_matches_canonical': lower_rgb_verified,
        'lower_layer_rgba_matches_canonical': lower_rgba_verified,
        'fireworks': {
            'enabled': fw_enabled,
            'style': firework_plan['style'] if firework_plan else 'none',
            'burst_count': len(firework_plan['bursts']) if firework_plan else 0,
            'star_count': len(firework_plan['stars']) if firework_plan else 0,
            'bursts': [
                {'id': b['id'], 'center': b['center'], 'zone': b['zone'], 't_start': b['t_start'], 't_end': b['t_end']}
                for b in (firework_plan['bursts'] if firework_plan else [])
            ],
        },
        'wordcloud': {
            'title': wc_layout['title']['text'],
            'title_size': wc_layout['title_size'],
            'title_center': wc_layout['title']['center'],
            'word_size': wc_layout['word_size'],
            'row_pitch': wc_layout['row_pitch'],
            'placed_count': wc_layout['placed_count'],
            'total_words': wc_layout['total_words'],
            'all_fit': wc_layout['all_fit'],
            'rows_used': wc_layout['rows_used'],
            'start_time': start_time,
            'end_time': end_time,
            'first_word': events[0]['text'] if events else None,
            'last_word': events[-1]['text'] if events else None,
        },
        'connector': {
            'style': 'single-loop-dashed',
            'template': route['template']['id'],
            'side': route['side'],
            'mirrored': route['mirrored'],
            'spread': route['spread'],
            'stroke_width': route['stroke_width'],
            'dash_length': route['dash_length'],
            'gap_length': route['gap_length'],
            'start': [round(v, 1) for v in loop_res['start']],
            'end': [round(v, 1) for v in loop_res['end']],
            'collision_pixels': route['collision_pixels'],
            'routing_attempts': loop_res['routing_attempts'],
        },
        'video': video_meta,
        'output': str(final_mp4),
        'output_sha256': sha256(final_mp4),
        'visual_review_required': [
            'Chosen subject and props included cleanly by segmentation',
            'Identity, anatomy, head and upper body of source retained without clipping',
            'Center title 希望2027的我 and 91 blessing words fit cleanly inside the cream upper silhouette',
            'Red dashed loop curves smoothly on the open side of the lower panel and tucks cleanly into the lower cutout without crossing the face or hair',
            'Review work/review-sheet.jpg (Start / Mid / End) before publishing final.mp4',
        ],
    })
    return final_mp4


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    config_input = parser.add_mutually_exclusive_group(required=True)
    config_input.add_argument('--config', help='JSON brief path, or - to read JSON from stdin')
    config_input.add_argument('--config-json', help='JSON brief as one argument; relative image paths use the current directory')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    out = args.out.expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    report = {
        'status': 'failed',
        'renderer': 'redthread-wish-video',
        'image_generation_used': False,
        'runtime': {'python': platform.python_version(), 'pillow': PILLOW_VERSION},
        'visual_review': 'not_performed',
    }
    (out / 'outputs' / 'final.mp4').unlink(missing_ok=True)
    (out / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    try:
        config = read_config_json(args.config_json) if args.config_json is not None else read_config(args.config)
        report['seed'] = config['seed']
        brief_path = out / 'work' / 'brief.json'
        brief_path.parent.mkdir(parents=True, exist_ok=True)
        brief_path.write_text(json.dumps(config, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
        report['brief'] = str(brief_path)
        final_mp4 = render(config, out, report)
    except (RenderError, OSError, ValueError) as exc:
        (out / 'outputs' / 'final.mp4').unlink(missing_ok=True)
        report['status'] = 'needs_background' if getattr(exc, 'code', None) == 'NEED_BACKGROUND' else 'failed'
        report['error'] = {
            'code': getattr(exc, 'code', 'RENDER_FAILED'),
            'message': getattr(exc, 'message', str(exc)),
            'remedy': getattr(exc, 'remedy', 'Check the supplied images and brief.'),
            'details': getattr(exc, 'details', {}),
        }
        (out / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(str(exc), file=sys.stderr)
        print(f'Report: {out / "report.json"}', file=sys.stderr)
        print(json.dumps({
            'status': report['status'], 'report': str(out / 'report.json'),
            'brief': report.get('brief'), 'background': report.get('background'),
            'error': report['error'], 'visual_review': 'not_performed',
        }, ensure_ascii=False))
        return 2

    (out / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    review_frames = report['video']['review_frames']
    print(json.dumps({
        'status': 'success',
        'output': str(final_mp4),
        'report': str(out / 'report.json'),
        'brief': report['brief'],
        'segmentation': report.get('segmentation'),
        'background': report.get('background'),
        'image_generation_used': report['image_generation_used'],
        'composition': {
            'layout_mode': report.get('transform', {}).get('layout_mode'),
            'crop_offset': report.get('transform', {}).get('crop_offset'),
            'lower_position': report.get('lower_position'),
            'framing_attempts': len(report.get('framing_attempts', [])),
            'routing_attempts': report.get('connector', {}).get('routing_attempts', 0),
            'adaptive': report.get('adaptive', {'used': False}),
        },
        'wordcloud': report['wordcloud'],
        'connector': report['connector'],
        'letterhead': report['letterhead'],
        'fireworks': report['fireworks'],
        'checks': {
            'glyph_coverage': report['glyph_coverage'],
            'alpha_reused_exactly': report['alpha_reused_exactly'],
            'lower_layer_rgba_matches_canonical': report['lower_layer_rgba_matches_canonical'],
            'lower_scale_ratio': report['lower_scale_ratio'],
            'connector_collision_pixels': report['connector']['collision_pixels'],
            'all_words_fit': report['wordcloud']['all_fit'],
            'has_audio': report['video'].get('has_audio', True),
            'head_crop_check': report.get('head_crop_check'),
            'upper_body_check': report.get('upper_body_check'),
        },
        'review': {
            'sheet_path': review_frames['sheet'],
            'sheet_relative_path': artifact_relative_path(review_frames['sheet']),
            'frame_start': review_frames['start'],
            'frame_mid': review_frames['mid'],
            'frame_end': review_frames['end'],
        },
        'artifact': {
            'type': 'video',
            'path': str(final_mp4),
            'mime_type': 'video/mp4',
            'relative_path': artifact_relative_path(final_mp4),
            'width': report['video'].get('width', report['video_size'][0]),
            'height': report['video'].get('height', report['video_size'][1]),
            'duration': report['video'].get('duration', 19.5),
            'fps': report['video'].get('target_fps', 24),
            'has_audio': report['video'].get('has_audio', True),
            'size_bytes': report['video'].get('size_bytes'),
            'sha256': report['output_sha256'],
        },
        'visual_review': 'not_performed',
        'visual_review_required': report['visual_review_required'],
    }, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
