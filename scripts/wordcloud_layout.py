#!/usr/bin/env python3
"""Airy whisper-watermark Songti radial Chinese word cloud layout fitted strictly inside a silhouette."""
from __future__ import annotations

from collections import deque
import json
import math
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_COPY = ROOT / 'assets/copy/wishes_2027.json'
DEFAULT_FONT_LIGHT = ROOT / 'assets/fonts/notoserifsc/NotoSerifCJKsc-Light.otf'
DEFAULT_FONT_BOLD = ROOT / 'assets/fonts/notoserifsc/NotoSerifCJKsc-Bold.otf'


def load_default_copy(path: Path = DEFAULT_COPY) -> dict[str, Any]:
    with path.open('r', encoding='utf-8') as handle:
        data = json.load(handle)
    if not isinstance(data.get('title'), str) or not isinstance(data.get('words'), list) or not data['words']:
        raise ValueError('Default wishes copy asset is incomplete.')
    return data


def _hex_to_rgba(color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    text = color.strip().lstrip('#')
    if len(text) != 6:
        raise ValueError(f'Expected #RRGGBB color, got {color!r}')
    return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16), alpha)


def _contiguous_runs(row_values: list[int], min_len: int) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for x, value in enumerate(row_values):
        if value:
            if start is None:
                start = x
        elif start is not None:
            if x - start >= min_len:
                runs.append((start, x))
            start = None
    if start is not None and len(row_values) - start >= min_len:
        runs.append((start, len(row_values)))
    return runs


def _band_runs(mask: Image.Image, y_top: int, y_bottom: int, min_len: int) -> list[tuple[int, int]]:
    """Find horizontal spans [x0, x1) where every pixel in [y_top, y_bottom) is opaque."""
    w, h = mask.size
    y0 = max(0, y_top)
    y1 = min(h, y_bottom)
    if y1 <= y0:
        return []
    strip = mask.crop((0, y0, w, y1))
    data = strip.tobytes()
    band_h = y1 - y0
    ok = [1] * w
    for row_idx in range(band_h):
        offset = row_idx * w
        for x in range(w):
            if ok[x] and data[offset + x] < 200:
                ok[x] = 0
    return _contiguous_runs(ok, min_len)


def _measure_tracked(font: ImageFont.FreeTypeFont, text: str, tracking: float = 0.0) -> tuple[int, int, tuple[int, int, int, int]]:
    if tracking <= 0.1 or len(text) <= 1:
        bbox = font.getbbox(text)
        if bbox is None:
            return 1, 1, (0, 0, 1, 1)
        return max(1, bbox[2] - bbox[0]), max(1, bbox[3] - bbox[1]), bbox
    total_w = 0.0
    min_y, max_y = 10**6, -10**6
    for i, ch in enumerate(text):
        bb = font.getbbox(ch)
        if bb is None:
            continue
        adv = max(1.0, font.getlength(ch))
        total_w += adv + (tracking if i < len(text) - 1 else 0.0)
        min_y = min(min_y, bb[1])
        max_y = max(max_y, bb[3])
    if min_y > max_y:
        return 1, 1, (0, 0, 1, 1)
    return max(1, math.ceil(total_w)), max(1, max_y - min_y), (0, min_y, math.ceil(total_w), max_y)


def _render_tracked_patch(
    text: str,
    font: ImageFont.FreeTypeFont,
    color_rgba: tuple[int, int, int, int],
    tracking: float = 0.0,
) -> tuple[Image.Image, int]:
    w, h, bbox = _measure_tracked(font, text, tracking=tracking)
    pad = 5
    im = Image.new('RGBA', (w + pad * 2, h + pad * 2), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    if tracking <= 0.1 or len(text) <= 1:
        draw.text((pad - bbox[0], pad - bbox[1]), text, font=font, fill=color_rgba)
    else:
        cursor = float(pad)
        for ch in text:
            draw.text((round(cursor), pad - bbox[1]), ch, font=font, fill=color_rgba)
            cursor += max(1.0, font.getlength(ch)) + tracking
    return im, pad


def _render_focal_title(
    text: str,
    font: ImageFont.FreeTypeFont,
    title_rgba: tuple[int, int, int, int],
    tracking: float = 2.0,
) -> tuple[Image.Image, int, int]:
    """Render clean, airy Songti focal title flanked by delicate 1px horizontal rules (— 希望2027的我 —)."""
    w, h, bbox = _measure_tracked(font, text, tracking=tracking)
    rule_len = max(16, round(h * 0.56))
    rule_gap = max(9, round(h * 0.28))
    pad_x = 6 + rule_len + rule_gap
    pad_y = 6
    im = Image.new('RGBA', (w + pad_x * 2, h + pad_y * 2), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)

    cursor = float(pad_x)
    for ch in text:
        draw.text((round(cursor), pad_y - bbox[1]), ch, font=font, fill=title_rgba)
        cursor += max(1.0, font.getlength(ch)) + tracking

    cy = round(pad_y + h * 0.52)
    rule_rgba = (title_rgba[0], title_rgba[1], title_rgba[2], 145)
    draw.line([(pad_x - rule_gap - rule_len, cy), (pad_x - rule_gap, cy)], fill=rule_rgba, width=1)
    draw.line([(pad_x + w + rule_gap, cy), (pad_x + w + rule_gap + rule_len, cy)], fill=rule_rgba, width=1)
    return im, pad_x, pad_y


def _find_title_anchor(
    eroded: Image.Image,
    bbox: tuple[int, int, int, int],
    head_box_panel: list[float] | None,
    title_w: int,
    title_h: int,
) -> tuple[int, int, tuple[int, int]] | None:
    """Choose an area-balanced visual center inside the silhouette with comfortable horizontal span."""
    sil_left, sil_top, sil_right, sil_bottom = bbox
    sil_h = sil_bottom - sil_top
    if sil_h < title_h + 12:
        return None

    hist_x_sum = 0
    hist_y_sum = 0
    hist_cnt = 0
    step = 4
    px = eroded.load()
    for y in range(sil_top, sil_bottom, step):
        for x in range(sil_left, sil_right, step):
            if px[x, y] >= 200:
                hist_x_sum += x
                hist_y_sum += y
                hist_cnt += 1
    centroid_x = (hist_x_sum / hist_cnt) if hist_cnt else (sil_left + sil_right) / 2.0
    centroid_y = (hist_y_sum / hist_cnt) if hist_cnt else (sil_top + sil_h * 0.54)

    preferred_y = 0.55 * centroid_y + 0.45 * (sil_top + sil_h * 0.53)
    if head_box_panel is not None:
        chin_y = head_box_panel[3]
        chin_target = max(sil_top + sil_h * 0.44, min(sil_top + sil_h * 0.60, chin_y + sil_h * 0.04))
        preferred_y = 0.55 * preferred_y + 0.45 * chin_target

    best = None
    min_y = max(sil_top + title_h, int(sil_top + sil_h * 0.30))
    max_y = min(sil_bottom - title_h, int(sil_bottom - sil_h * 0.22))
    if max_y < min_y:
        min_y, max_y = sil_top + title_h // 2 + 4, sil_bottom - title_h // 2 - 4
    half_h = max(4, title_h // 2 + 4)
    min_span = title_w + 14
    for y in range(min_y, max_y + 1, 4):
        runs = _band_runs(eroded, y - half_h, y + half_h, min_span)
        for x0, x1 in runs:
            span_w = x1 - x0
            mid_x = (x0 + x1) / 2.0
            cx = max(x0 + title_w / 2.0 + 6, min(x1 - title_w / 2.0 - 6, 0.72 * mid_x + 0.28 * centroid_x))
            dist_y = abs(y - preferred_y) / max(1.0, sil_h)
            width_bonus = min(1.0, span_w / max(1.0, title_w * 2.0))
            dist_x = abs(cx - centroid_x) / max(1.0, sil_right - sil_left)
            score = dist_y * 1.45 + dist_x * 0.35 - width_bonus * 0.30
            if best is None or score < best[0]:
                best = (score, round(cx), y, (x0, x1))
    if best is None:
        return None
    return best[1], best[2], best[3]


def _pack_for_size(
    eroded: Image.Image,
    bbox: tuple[int, int, int, int],
    head_box_panel: list[float] | None,
    title: str,
    words: list[str],
    bold_font_path: Path,
    light_font_path: Path,
    word_size: int,
    breath_pad: int = 14,
) -> dict[str, Any] | None:
    # Prominent crisp Songti focal title (~1.75x whisper word size) with generous breathing band!
    title_size = max(word_size + 10, min(42, round(word_size * 1.76)))
    title_font = ImageFont.truetype(str(bold_font_path), title_size)
    raw_tw, title_h, _ = _measure_tracked(title_font, title, tracking=2.0)
    rule_ext = max(16, round(title_h * 0.56)) + max(9, round(title_h * 0.28))
    title_w = raw_tw + rule_ext * 2

    anchor = _find_title_anchor(eroded, bbox, head_box_panel, title_w, title_h)
    if anchor is None:
        # Retry slightly smaller title if silhouette is very narrow
        title_size = max(word_size + 6, round(word_size * 1.45))
        title_font = ImageFont.truetype(str(bold_font_path), title_size)
        raw_tw, title_h, _ = _measure_tracked(title_font, title, tracking=1.5)
        rule_ext = max(12, round(title_h * 0.45)) + max(7, round(title_h * 0.22))
        title_w = raw_tw + rule_ext * 2
        anchor = _find_title_anchor(eroded, bbox, head_box_panel, title_w, title_h)
        if anchor is None:
            return None
    center_x, center_y, center_span = anchor

    word_tracking = max(0.8, round(word_size * 0.068, 2))
    word_font = ImageFont.truetype(str(light_font_path), word_size)
    row_pitch = max(word_size + 8, round(word_size * 1.62))
    word_gap_pref = max(14, round(word_size * 1.15))
    word_gap_min = max(10, round(word_size * 0.68))

    word_metrics = []
    for idx, word in enumerate(words):
        ww, wh, _ = _measure_tracked(word_font, word, tracking=word_tracking)
        word_metrics.append((idx, word, ww, wh))
    min_word_w = min(m[2] for m in word_metrics)
    half_h = max(4, round(word_size * 0.54))

    sil_top, sil_bottom = bbox[1], bbox[3]
    k_min = -math.floor((center_y - (sil_top + half_h + 4)) / row_pitch)
    k_max = math.floor(((sil_bottom - half_h - 4) - center_y) / row_pitch)

    spans: list[dict[str, Any]] = []
    raw_title_left = round(center_x - raw_tw / 2.0)

    for k in range(k_min, k_max + 1):
        # Keep the center focal title row completely uncluttered for serene breathing whitespace!
        if k == 0:
            continue
        y = center_y + k * row_pitch
        if abs(y - center_y) < title_h * 0.65 + breath_pad:
            continue
        if y - half_h < 4 or y + half_h >= eroded.height - 4:
            continue
        runs = _band_runs(eroded, y - half_h, y + half_h, min_word_w)
        for x0, x1 in runs:
            ax = max(x0, min(x1, center_x))
            spans.append({
                'k': k, 'y': y, 'x0': x0, 'x1': x1,
                'anchor_x': ax, 'items': deque(),
                'used_w': 0, 'left_ext': 0.0, 'right_ext': 0.0,
            })

    if not spans:
        return None

    sil_h = max(1.0, float(sil_bottom - sil_top))
    sil_w = max(1.0, float(bbox[2] - bbox[0]))
    y_aspect = max(0.66, min(1.0, (sil_w / sil_h) * 0.90))

    placed_count = 0
    for idx, word, ww, wh in word_metrics:
        best_choice = None
        for s_idx, sp in enumerate(spans):
            avail = sp['x1'] - sp['x0']
            count = len(sp['items'])
            needed = sp['used_w'] + (word_gap_min if count > 0 else 0) + ww
            if needed > avail:
                continue
            if count == 0:
                cand_cx = max(sp['x0'] + ww / 2.0, min(sp['x1'] - ww / 2.0, sp['anchor_x']))
                sides = [('center', cand_cx)]
            else:
                left_cx = sp['anchor_x'] - sp['left_ext'] - word_gap_pref - ww / 2.0
                right_cx = sp['anchor_x'] + sp['right_ext'] + word_gap_pref + ww / 2.0
                sides = [
                    ('left', max(sp['x0'] + ww / 2.0, left_cx)),
                    ('right', min(sp['x1'] - ww / 2.0, right_cx)),
                ]
            for side, cand_cx in sides:
                dist = math.hypot((cand_cx - center_x) * 0.88, (sp['y'] - center_y) * y_aspect)
                imbalance = abs(sp['left_ext'] - sp['right_ext']) * 0.05
                score = dist + imbalance
                if best_choice is None or score < best_choice[0]:
                    best_choice = (score, s_idx, side)
        if best_choice is None:
            continue
        _, s_idx, side = best_choice
        sp = spans[s_idx]
        entry = (idx, word, ww, wh)
        if side == 'center':
            sp['items'].append(entry)
            sp['left_ext'] = sp['right_ext'] = ww / 2.0
        elif side == 'left':
            sp['items'].appendleft(entry)
            sp['left_ext'] += word_gap_pref + ww
        else:
            sp['items'].append(entry)
            sp['right_ext'] += word_gap_pref + ww
        sp['used_w'] += ww + (word_gap_min if len(sp['items']) > 1 else 0)
        placed_count += 1

    placements: list[dict[str, Any]] = []
    for sp in spans:
        items = list(sp['items'])
        if not items:
            continue
        n = len(items)
        sum_w = sum(it[2] for it in items)
        avail = sp['x1'] - sp['x0']
        gap = 0.0 if n == 1 else max(float(word_gap_min), min(word_gap_pref * 1.45, (avail - sum_w) / (n - 1)))
        total_w = sum_w + gap * (n - 1)
        x_cursor = sp['x0'] + (avail - total_w) / 2.0

        for idx, word, ww, wh in items:
            wx = round(x_cursor)
            wy = round(sp['y'] - wh / 2.0)
            cx = wx + ww / 2.0
            cy = sp['y']
            rdist = math.hypot((cx - center_x) * 0.88, (cy - center_y) * y_aspect)
            placements.append({
                'priority': idx,
                'text': word,
                'x': wx,
                'y': wy,
                'width': ww,
                'height': wh,
                'center': [round(cx, 1), round(cy, 1)],
                'row_k': sp['k'],
                'radial_dist': round(rdist, 2),
            })
            x_cursor += ww + gap

    ring_step = max(8.0, word_size * 0.65)
    placements.sort(key=lambda item: (round(item['radial_dist'] / ring_step), item['priority']))

    return {
        'word_size': word_size,
        'word_tracking': word_tracking,
        'title_size': title_size,
        'row_pitch': row_pitch,
        'title': {
            'text': title,
            'x': raw_title_left,
            'y': round(center_y - title_h / 2.0),
            'width': raw_tw,
            'height': title_h,
            'center': [center_x, center_y],
            'span': list(center_span),
        },
        'words': placements,
        'placed_count': placed_count,
        'total_words': len(words),
        'all_fit': placed_count == len(words),
        'rows_used': len({p['row_k'] for p in placements}),
    }


def compute_wordcloud_layout(
    alpha: Image.Image,
    bbox: tuple[int, int, int, int],
    title: str,
    words: list[str],
    bold_font_path: Path = DEFAULT_FONT_BOLD,
    light_font_path: Path = DEFAULT_FONT_LIGHT,
    head_box_panel: list[float] | None = None,
    min_word_size: int = 15,
    max_word_size: int = 23,
) -> dict[str, Any]:
    """Find the most breathable whisper-watermark Songti layout that fits all words cleanly inside the silhouette."""
    best_partial = None
    # Pass 1: generous 10px silhouette breathing margin (erode_k=21) and airy 14px title breathing band
    eroded_airy = alpha.point(lambda p: 255 if p >= 180 else 0).filter(ImageFilter.MinFilter(21))
    if eroded_airy.getbbox() is not None:
        for size in range(max_word_size, min_word_size - 1, -1):
            layout = _pack_for_size(eroded_airy, bbox, head_box_panel, title, words, bold_font_path, light_font_path, size, breath_pad=14)
            if layout is None:
                continue
            if layout['all_fit']:
                return layout
            if best_partial is None or (layout['placed_count'], layout['word_size']) > (best_partial['placed_count'], best_partial['word_size']):
                best_partial = layout

    # Pass 2: slightly slimmer margin (erode_k=13) for narrow/tall silhouettes
    eroded_mid = alpha.point(lambda p: 255 if p >= 170 else 0).filter(ImageFilter.MinFilter(13))
    if eroded_mid.getbbox() is not None:
        for size in range(min(22, max_word_size), max(13, min_word_size - 2) - 1, -1):
            layout = _pack_for_size(eroded_mid, bbox, head_box_panel, title, words, bold_font_path, light_font_path, size, breath_pad=8)
            if layout is None:
                continue
            if layout['all_fit']:
                return layout
            if best_partial is None or (layout['placed_count'], layout['word_size']) > (best_partial['placed_count'], best_partial['word_size']):
                best_partial = layout

    if best_partial is None or best_partial['placed_count'] < min(12, len(words)):
        raise ValueError('WORDCLOUD_DOES_NOT_FIT: The upper silhouette does not have enough interior area for the word cloud.')
    return best_partial


def build_render_layers(
    layout: dict[str, Any],
    panel_size: tuple[int, int],
    upper_alpha: Image.Image,
    title_color: str,
    word_color: str,
    bold_font_path: Path = DEFAULT_FONT_BOLD,
    light_font_path: Path = DEFAULT_FONT_LIGHT,
    fps: int = 24,
    duration: float = 19.5,
    start_time: float = 1.292,
    end_time: float = 17.667,
) -> tuple[Image.Image, list[dict[str, Any]]]:
    """Render crisp focal Songti title and soft whisper-watermark timed word patches clipped to upper_alpha."""
    title_rgba = _hex_to_rgba(title_color, 255)
    # Soft whisper-watermark opacity (218/255) so 91 words read like serene book-page typography without visual clutter
    word_rgba = _hex_to_rgba(word_color, 218)

    title_font = ImageFont.truetype(str(bold_font_path), layout['title_size'])
    light_font = ImageFont.truetype(str(light_font_path), layout['word_size'])
    word_tracking = float(layout.get('word_tracking', 1.4))

    title_layer = Image.new('RGBA', panel_size, (0, 0, 0, 0))
    tinfo = layout['title']
    tpatch, t_pad_x, t_pad_y = _render_focal_title(tinfo['text'], title_font, title_rgba, tracking=2.0)
    tx, ty = tinfo['x'] - t_pad_x, tinfo['y'] - t_pad_y
    cx0, cy0 = max(0, tx), max(0, ty)
    cx1, cy1 = min(panel_size[0], tx + tpatch.width), min(panel_size[1], ty + tpatch.height)
    if cx1 > cx0 and cy1 > cy0:
        title_layer.alpha_composite(tpatch.crop((cx0 - tx, cy0 - ty, cx1 - tx, cy1 - ty)), (cx0, cy0))
    title_layer.putalpha(ImageChops.multiply(title_layer.getchannel('A'), upper_alpha))

    total_frames = max(1, round(duration * fps))
    words = layout['words']
    n = len(words)
    events: list[dict[str, Any]] = []
    for idx, item in enumerate(words):
        if n <= 1:
            t_sec = start_time
        else:
            t_sec = start_time + idx * (end_time - start_time) / (n - 1)
        frame_idx = max(1, min(total_frames - 2, round(t_sec * fps)))

        patch, pad_l = _render_tracked_patch(item['text'], light_font, word_rgba, tracking=word_tracking)
        px = item['x'] - pad_l
        py = item['y'] - 5
        crop_x0 = max(0, px)
        crop_y0 = max(0, py)
        crop_x1 = min(panel_size[0], px + patch.width)
        crop_y1 = min(panel_size[1], py + patch.height)
        if crop_x1 <= crop_x0 or crop_y1 <= crop_y0:
            continue
        sub_patch = patch.crop((crop_x0 - px, crop_y0 - py, crop_x1 - px, crop_y1 - py))
        sub_mask = upper_alpha.crop((crop_x0, crop_y0, crop_x1, crop_y1))
        sub_patch.putalpha(ImageChops.multiply(sub_patch.getchannel('A'), sub_mask))
        events.append({
            'index': idx + 1,
            'text': item['text'],
            'frame': frame_idx,
            'time': round(frame_idx / fps, 4),
            'position': [crop_x0, crop_y0],
            'patch': sub_patch,
        })
    return title_layer, events
