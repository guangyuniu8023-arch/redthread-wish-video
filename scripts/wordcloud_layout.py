#!/usr/bin/env python3
"""Editorial multi-scale radial Chinese word cloud layout fitted strictly inside a silhouette."""
from __future__ import annotations

from collections import deque
import json
import math
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_COPY = ROOT / 'assets/copy/wishes_2027.json'
DEFAULT_FONT_LIGHT = ROOT / 'assets/fonts/notosanssc/NotoSansSC-Light.ttf'
DEFAULT_FONT_BOLD = ROOT / 'assets/fonts/notosanssc/NotoSansSC-Bold.ttf'

# Curated typographic tier sets for the default 91 Chinese New Year blessings (restrained ~14 hero + ~9 gold)
HERO_BLESSINGS = {
    '快乐', '健康', '做自己', '从容不迫', '保持热爱', '平安喜乐',
    '温柔坚定', '未来可期', '万事顺遂', '内心丰盈', '身自在',
    '步步高升', '前程似锦', '财源滚滚', '心想事成',
}
GOLD_BLESSINGS = {
    '幸运', '财运旺', '鸿运当头', '福星高照', '富贵有余',
    '八方来财', '紫气东来', '吉祥如意', '喜气洋洋',
}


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


def _blend_rgb(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return tuple(max(0, min(255, round(a * (1.0 - t) + b * t))) for a, b in zip(c1, c2))


def _word_tier(idx: int, word: str, use_curated: bool = True) -> str:
    """Assign each word an editorial typographic tier: hero (~14 bold), gold (~9 accent), body (~40), micro (~28)."""
    if use_curated:
        if word in HERO_BLESSINGS:
            return 'hero'
        if word in GOLD_BLESSINGS:
            return 'gold'
        if idx % 3 == 2:
            return 'micro'
        return 'body'
    if idx % 7 == 0 and len(word) <= 4:
        return 'hero'
    if idx % 10 == 4:
        return 'gold'
    if idx % 3 == 2:
        return 'micro'
    return 'body'


def _tier_style(tier: str, base_size: int) -> dict[str, Any]:
    if tier == 'hero':
        return {'weight': 'bold', 'size': max(base_size + 2, round(base_size * 1.20)), 'tracking': 0.0}
    if tier == 'gold':
        return {'weight': 'light', 'size': max(base_size, round(base_size * 1.04)), 'tracking': 0.8}
    if tier == 'micro':
        return {'weight': 'light', 'size': max(12, round(base_size * 0.82)), 'tracking': max(1.4, base_size * 0.09)}
    return {'weight': 'light', 'size': base_size, 'tracking': 0.0}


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


def _draw_mini_diamond(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, fill: tuple[int, int, int, int]) -> None:
    # Crisp editorial 4-point star / diamond ornament
    ri = r * 0.34
    pts = [
        (cx, cy - r),
        (cx + ri, cy - ri),
        (cx + r, cy),
        (cx + ri, cy + ri),
        (cx, cy + r),
        (cx - ri, cy + ri),
        (cx - r, cy),
        (cx - ri, cy - ri),
    ]
    draw.polygon(pts, fill=fill)


def _render_text_patch(
    text: str,
    font: ImageFont.FreeTypeFont,
    color_rgba: tuple[int, int, int, int],
    tracking: float = 0.0,
    underline_rgba: tuple[int, int, int, int] | None = None,
    dot_rgba: tuple[int, int, int, int] | None = None,
    dot_left_x: int = 0,
    dot_right_x: int = 0,
    dot_kind: str = 'dot',
) -> tuple[Image.Image, int]:
    """Render word patch (optionally with thin editorial underline or left/right gold dot/star). Returns (patch, pad_left)."""
    w, h, bbox = _measure_tracked(font, text, tracking=tracking)
    pad = 5
    extra_left = max(0, dot_left_x + 10) if (dot_rgba is not None and dot_left_x > 0) else 0
    extra_right = max(0, dot_right_x + 10) if (dot_rgba is not None and dot_right_x > 0) else 0
    extra_bottom = 6 if underline_rgba is not None else 0
    pad_l = pad + extra_left
    im = Image.new('RGBA', (w + pad_l + pad + extra_right, h + pad * 2 + extra_bottom), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)

    if tracking <= 0.1 or len(text) <= 1:
        draw.text((pad_l - bbox[0], pad - bbox[1]), text, font=font, fill=color_rgba)
    else:
        cursor = float(pad_l)
        for ch in text:
            draw.text((round(cursor), pad - bbox[1]), ch, font=font, fill=color_rgba)
            cursor += max(1.0, font.getlength(ch)) + tracking

    if underline_rgba is not None:
        uy = pad + h + 3
        draw.line([(pad_l + 2, uy), (pad_l + w - 2, uy)], fill=underline_rgba, width=1)

    if dot_rgba is not None:
        dcy = pad + h * 0.52
        for dcx in (
            ([pad_l - dot_left_x] if dot_left_x > 0 else []) +
            ([pad_l + w + dot_right_x] if dot_right_x > 0 else [])
        ):
            if dot_kind == 'star':
                _draw_mini_diamond(draw, dcx, dcy, 3.8, dot_rgba)
            else:
                r = 1.9
                draw.ellipse((dcx - r, dcy - r, dcx + r, dcy + r), fill=dot_rgba)

    return im, pad_l


def _render_title_masthead(
    text: str,
    font: ImageFont.FreeTypeFont,
    title_rgba: tuple[int, int, int, int],
    gold_rgba: tuple[int, int, int, int],
) -> tuple[Image.Image, int, int]:
    """Render center hero title with delicate flanking editorial diamonds & hairline underline."""
    w, h, bbox = _measure_tracked(font, text, tracking=1.0)
    flank = max(18, round(h * 0.62))
    pad_x = 6 + flank
    pad_y = 8
    im = Image.new('RGBA', (w + pad_x * 2, h + pad_y * 2 + 8), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)

    # Render title with slight confident letter spacing (+1px)
    cursor = float(pad_x)
    for ch in text:
        draw.text((round(cursor), pad_y - bbox[1]), ch, font=font, fill=title_rgba)
        cursor += max(1.0, font.getlength(ch)) + 1.0

    # Delicate flanking antique-gold 4-point diamonds & subtle hairline underline
    cy = pad_y + h * 0.52
    star_r = max(4.2, min(6.2, h * 0.16))
    _draw_mini_diamond(draw, pad_x - flank * 0.52, cy, star_r, gold_rgba)
    _draw_mini_diamond(draw, pad_x + w + flank * 0.52, cy, star_r, gold_rgba)

    rule_y = pad_y + h + 6
    rule_inset = max(6, round(w * 0.10))
    draw.line(
        [(pad_x + rule_inset, rule_y), (pad_x + w - rule_inset, rule_y)],
        fill=(gold_rgba[0], gold_rgba[1], gold_rgba[2], 165),
        width=2,
    )
    return im, pad_x, pad_y


def _find_title_anchor(
    eroded: Image.Image,
    bbox: tuple[int, int, int, int],
    head_box_panel: list[float] | None,
    title_w: int,
    title_h: int,
) -> tuple[int, int, tuple[int, int]] | None:
    """Choose an area-balanced visual center inside the silhouette so words fill evenly from crown to shoulders."""
    sil_left, sil_top, sil_right, sil_bottom = bbox
    sil_h = sil_bottom - sil_top
    if sil_h < title_h + 12:
        return None

    # Compute true silhouette area centroid (x, y) — avoids pushing the title too low on tall portraits!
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

    # Blend area centroid with gentle chest bias (~52% of height) so head crown never ends up blank
    preferred_y = 0.55 * centroid_y + 0.45 * (sil_top + sil_h * 0.52)
    if head_box_panel is not None:
        chin_y = head_box_panel[3]
        # Keep near chin/neck without drifting below 60% of silhouette height
        chin_target = max(sil_top + sil_h * 0.42, min(sil_top + sil_h * 0.60, chin_y + sil_h * 0.03))
        preferred_y = 0.55 * preferred_y + 0.45 * chin_target

    best = None
    min_y = max(sil_top + title_h, int(sil_top + sil_h * 0.30))
    max_y = min(sil_bottom - title_h, int(sil_bottom - sil_h * 0.22))
    if max_y < min_y:
        min_y, max_y = sil_top + title_h // 2 + 4, sil_bottom - title_h // 2 - 4
    half_h = max(4, title_h // 2 + 4)
    min_span = title_w + 22
    for y in range(min_y, max_y + 1, 4):
        runs = _band_runs(eroded, y - half_h, y + half_h, min_span)
        for x0, x1 in runs:
            span_w = x1 - x0
            mid_x = (x0 + x1) / 2.0
            cx = max(x0 + title_w / 2.0 + 10, min(x1 - title_w / 2.0 - 10, 0.72 * mid_x + 0.28 * centroid_x))
            dist_y = abs(y - preferred_y) / max(1.0, sil_h)
            width_bonus = min(1.0, span_w / max(1.0, title_w * 2.2))
            dist_x = abs(cx - centroid_x) / max(1.0, sil_right - sil_left)
            score = dist_y * 1.50 + dist_x * 0.35 - width_bonus * 0.30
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
) -> dict[str, Any] | None:
    title_size = max(word_size + 6, round(word_size * 1.40))
    title_font = ImageFont.truetype(str(bold_font_path), title_size)
    raw_tw, title_h, _ = _measure_tracked(title_font, title, tracking=1.0)
    flank = max(18, round(title_h * 0.62))
    # Reserve horizontal clearance for flanking gold diamonds so neighbors breathe cleanly
    title_w = raw_tw + flank * 2

    anchor = _find_title_anchor(eroded, bbox, head_box_panel, title_w, title_h)
    if anchor is None:
        return None
    center_x, center_y, center_span = anchor

    row_pitch = max(word_size + 6, round(word_size * 1.42))
    word_gap_pref = max(12, round(word_size * 1.15))
    word_gap_min = max(8, round(word_size * 0.70))
    title_gap = max(16, round(word_size * 1.15))

    font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}

    def get_font(weight: str, sz: int) -> ImageFont.FreeTypeFont:
        key = (weight, sz)
        if key not in font_cache:
            font_cache[key] = ImageFont.truetype(str(bold_font_path if weight == 'bold' else light_font_path), sz)
        return font_cache[key]

    use_curated = sum(1 for w in words if w in HERO_BLESSINGS) >= 4
    word_metrics = []
    for idx, word in enumerate(words):
        tier = _word_tier(idx, word, use_curated=use_curated)
        st = _tier_style(tier, word_size)
        f = get_font(st['weight'], st['size'])
        ww, wh, _ = _measure_tracked(f, word, tracking=st['tracking'])
        word_metrics.append((idx, word, ww, wh, tier, st))
    min_word_w = min(m[2] for m in word_metrics)
    half_h = max(4, round(word_size * 0.56))

    sil_top, sil_bottom = bbox[1], bbox[3]
    k_min = -math.floor((center_y - (sil_top + half_h + 2)) / row_pitch)
    k_max = math.floor(((sil_bottom - half_h - 2) - center_y) / row_pitch)

    spans: list[dict[str, Any]] = []
    title_left = round(center_x - title_w / 2.0)
    title_right = title_left + title_w
    raw_title_left = round(center_x - raw_tw / 2.0)

    for k in range(k_min, k_max + 1):
        y = center_y + k * row_pitch
        if y - half_h < 2 or y + half_h >= eroded.height - 2:
            continue
        runs = _band_runs(eroded, y - half_h, y + half_h, min_word_w)
        if not runs:
            continue
        if k == 0:
            for x0, x1 in runs:
                if x0 <= title_left and title_right <= x1:
                    if title_left - title_gap - x0 >= min_word_w:
                        spans.append({
                            'k': k, 'y': y, 'x0': x0, 'x1': title_left - title_gap,
                            'kind': 'center-left', 'anchor_x': title_left - title_gap,
                            'items': deque(), 'used_w': 0, 'left_ext': 0.0, 'right_ext': 0.0,
                        })
                    if x1 - (title_right + title_gap) >= min_word_w:
                        spans.append({
                            'k': k, 'y': y, 'x0': title_right + title_gap, 'x1': x1,
                            'kind': 'center-right', 'anchor_x': title_right + title_gap,
                            'items': deque(), 'used_w': 0, 'left_ext': 0.0, 'right_ext': 0.0,
                        })
                elif x1 <= title_left - title_gap:
                    spans.append({
                        'k': k, 'y': y, 'x0': x0, 'x1': x1,
                        'kind': 'center-left', 'anchor_x': x1,
                        'items': deque(), 'used_w': 0, 'left_ext': 0.0, 'right_ext': 0.0,
                    })
                elif x0 >= title_right + title_gap:
                    spans.append({
                        'k': k, 'y': y, 'x0': x0, 'x1': x1,
                        'kind': 'center-right', 'anchor_x': x0,
                        'items': deque(), 'used_w': 0, 'left_ext': 0.0, 'right_ext': 0.0,
                    })
        else:
            for x0, x1 in runs:
                ax = max(x0, min(x1, center_x))
                spans.append({
                    'k': k, 'y': y, 'x0': x0, 'x1': x1,
                    'kind': 'normal', 'anchor_x': ax,
                    'items': deque(), 'used_w': 0, 'left_ext': 0.0, 'right_ext': 0.0,
                })

    if not spans:
        return None

    # Center-out radial packing with gentle vertical stretch so tall silhouettes fill all the way into the head crown!
    sil_h = max(1.0, float(sil_bottom - sil_top))
    sil_w = max(1.0, float(bbox[2] - bbox[0]))
    y_aspect = max(0.62, min(1.0, (sil_w / sil_h) * 0.92))

    placed_count = 0
    for idx, word, ww, wh, tier, st in word_metrics:
        best_choice = None
        for s_idx, sp in enumerate(spans):
            avail = sp['x1'] - sp['x0']
            count = len(sp['items'])
            needed = sp['used_w'] + (word_gap_min if count > 0 else 0) + ww
            if needed > avail:
                continue
            if sp['kind'] == 'center-left':
                cand_cx = sp['x1'] - (sp['used_w'] + (word_gap_pref if count > 0 else 0) + ww / 2.0)
                sides = [('left', cand_cx)]
            elif sp['kind'] == 'center-right':
                cand_cx = sp['x0'] + (sp['used_w'] + (word_gap_pref if count > 0 else 0) + ww / 2.0)
                sides = [('right', cand_cx)]
            else:
                if count == 0:
                    cluster_mid = max(sp['x0'] + ww / 2.0, min(sp['x1'] - ww / 2.0, sp['anchor_x']))
                    sides = [('center', cluster_mid)]
                else:
                    left_cx = sp['anchor_x'] - sp['left_ext'] - word_gap_pref - ww / 2.0
                    right_cx = sp['anchor_x'] + sp['right_ext'] + word_gap_pref + ww / 2.0
                    sides = []
                    if left_cx - ww / 2.0 >= sp['x0'] - word_size * 1.5:
                        sides.append(('left', max(sp['x0'] + ww / 2.0, left_cx)))
                    if right_cx + ww / 2.0 <= sp['x1'] + word_size * 1.5:
                        sides.append(('right', min(sp['x1'] - ww / 2.0, right_cx)))
                    if not sides:
                        sides = [('left', max(sp['x0'] + ww / 2.0, left_cx)),
                                 ('right', min(sp['x1'] - ww / 2.0, right_cx))]
            # Keep hero bold words gently spread out rather than piling two huge bold words right next to each other
            adjacent_hero_pen = 0.0
            if tier == 'hero' and sp['items']:
                if sp['items'][0][4] == 'hero' or sp['items'][-1][4] == 'hero':
                    adjacent_hero_pen = word_size * 0.9
            for side, cand_cx in sides:
                dist = math.hypot((cand_cx - center_x) * 0.92, (sp['y'] - center_y) * y_aspect)
                imbalance = abs(sp['left_ext'] - sp['right_ext']) * 0.04 if sp['kind'] == 'normal' else 0.0
                score = dist + imbalance + adjacent_hero_pen
                if best_choice is None or score < best_choice[0]:
                    best_choice = (score, s_idx, side)
        if best_choice is None:
            continue
        _, s_idx, side = best_choice
        sp = spans[s_idx]
        entry = (idx, word, ww, wh, tier, st)
        if side == 'center':
            sp['items'].append(entry)
            sp['left_ext'] = ww / 2.0
            sp['right_ext'] = ww / 2.0
        elif side == 'left':
            sp['items'].appendleft(entry)
            sp['left_ext'] += (word_gap_pref if len(sp['items']) > 1 else 0) + ww
        else:
            sp['items'].append(entry)
            sp['right_ext'] += (word_gap_pref if len(sp['items']) > 1 else 0) + ww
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
        if n == 1:
            gap = 0.0
        else:
            max_gap = (avail - sum_w) / (n - 1)
            gap = max(float(word_gap_min), min(word_size * 1.42, max_gap))
            if max_gap < word_gap_pref:
                gap = max(float(word_gap_min), max_gap)
        total_w = sum_w + gap * (n - 1)
        if sp['kind'] == 'center-left':
            x_cursor = sp['x1'] - total_w
        elif sp['kind'] == 'center-right':
            x_cursor = float(sp['x0'])
        else:
            x_cursor = sp['x0'] + (avail - total_w) / 2.0

        # Precompute positions & radial distances on this row so separator dots attach ONLY to the later-popping neighbor
        # (never leaving an orphan dot floating in empty space during mid-video pop-in!)
        row_entries = []
        for pos_i, (idx, word, ww, wh, tier, st) in enumerate(items):
            wx = round(x_cursor)
            dy_rhythm = (2 if (idx + sp['k']) % 2 == 0 else -2) if tier == 'micro' else 0
            wy = round(sp['y'] - wh / 2.0 + dy_rhythm)
            cx = wx + ww / 2.0
            cy = sp['y']
            rdist = math.hypot((cx - center_x) * 0.90, (cy - center_y) * y_aspect)
            row_entries.append({
                'priority': idx, 'text': word, 'tier': tier, 'weight': st['weight'],
                'font_size': st['size'], 'tracking': round(st['tracking'], 2),
                'x': wx, 'y': wy, 'width': ww, 'height': wh,
                'center': [round(cx, 1), round(cy, 1)], 'row_k': sp['k'],
                'radial_dist': round(rdist, 2),
                'sep_right': 0, 'sep_left': 0, 'sep_kind': '',
            })
            x_cursor += ww + gap

        for pos_i in range(n - 1):
            if gap < max(16.0, word_size * 0.78):
                continue
            a, b = row_entries[pos_i], row_entries[pos_i + 1]
            # Restrained ~30% separator rhythm around hero/gold landmarks
            want = (a['tier'] in ('hero', 'gold') or b['tier'] in ('hero', 'gold')) and ((pos_i + sp['k']) % 2 == 0)
            if not want:
                continue
            kind = 'star' if ((a['priority'] + b['priority']) % 5 == 0 and gap >= word_size * 0.98) else 'dot'
            off = round(gap * 0.50)
            # Attach separator to whichever word pops LATER so both words are present when the dot appears!
            if (b['radial_dist'], b['priority']) >= (a['radial_dist'], a['priority']):
                b['sep_left'] = off
                b['sep_kind'] = kind
            else:
                a['sep_right'] = off
                a['sep_kind'] = kind

        placements.extend(row_entries)

    ring_step = max(8.0, word_size * 0.65)
    placements.sort(key=lambda item: (round(item['radial_dist'] / ring_step), item['priority']))

    used_ys = [p['center'][1] for p in placements]
    top_coverage = (min(used_ys) - sil_top) / max(1.0, sil_h) if used_ys else 1.0

    return {
        'word_size': word_size,
        'title_size': title_size,
        'row_pitch': row_pitch,
        'top_empty_ratio': round(top_coverage, 3),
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
    min_word_size: int = 16,
    max_word_size: int = 38,
) -> dict[str, Any]:
    """Find the largest balanced editorial Chinese font size packing all words from crown to shoulders."""
    margin_kernel = 11
    eroded = alpha.point(lambda p: 255 if p >= 180 else 0).filter(ImageFilter.MinFilter(margin_kernel))
    if eroded.getbbox() is None:
        eroded = alpha.point(lambda p: 255 if p >= 160 else 0).filter(ImageFilter.MinFilter(7))

    best_partial = None
    # Search downward from max_word_size (38 -> 16) so large/tall silhouettes fill gracefully up into the head crown!
    for size in range(max_word_size, min_word_size - 1, -1):
        layout = _pack_for_size(eroded, bbox, head_box_panel, title, words, bold_font_path, light_font_path, size)
        if layout is None:
            continue
        if layout['all_fit']:
            return layout
        if best_partial is None or (layout['placed_count'], layout['word_size']) > (best_partial['placed_count'], best_partial['word_size']):
            best_partial = layout

    eroded_soft = alpha.point(lambda p: 255 if p >= 150 else 0).filter(ImageFilter.MinFilter(9))
    for size in range(min(24, max_word_size), max(13, min_word_size - 2) - 1, -1):
        layout = _pack_for_size(eroded_soft, bbox, head_box_panel, title, words, bold_font_path, light_font_path, size)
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
    """Render editorial masthead title and multi-tier timed word patches, strictly clipped to upper_alpha."""
    title_rgb = _hex_to_rgba(title_color, 255)[:3]
    body_rgb = _hex_to_rgba(word_color, 255)[:3]
    cream_ref = (252, 244, 224)

    # Derived cohesive 4-tier editorial palette anchored to user's title/word accent colors
    hero_rgba = (*_blend_rgb(title_rgb, body_rgb, 0.25), 255)
    body_rgba = (*body_rgb, 255)
    micro_rgba = (*_blend_rgb(body_rgb, cream_ref, 0.34), 255)
    gold_rgba = (182, 128, 52, 255)
    sep_gold_rgba = (196, 146, 68, 178)
    underline_gold_rgba = (196, 146, 68, 125)

    title_font = ImageFont.truetype(str(bold_font_path), layout['title_size'])
    title_layer = Image.new('RGBA', panel_size, (0, 0, 0, 0))
    tinfo = layout['title']
    tpatch, t_pad_x, t_pad_y = _render_title_masthead(
        tinfo['text'], title_font, (*title_rgb, 255), (192, 138, 56, 225),
    )
    tx, ty = tinfo['x'] - t_pad_x, tinfo['y'] - t_pad_y
    cx0, cy0 = max(0, tx), max(0, ty)
    cx1, cy1 = min(panel_size[0], tx + tpatch.width), min(panel_size[1], ty + tpatch.height)
    if cx1 > cx0 and cy1 > cy0:
        title_layer.alpha_composite(tpatch.crop((cx0 - tx, cy0 - ty, cx1 - tx, cy1 - ty)), (cx0, cy0))
    title_layer.putalpha(ImageChops.multiply(title_layer.getchannel('A'), upper_alpha))

    font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}

    def get_font(weight: str, sz: int) -> ImageFont.FreeTypeFont:
        key = (weight, sz)
        if key not in font_cache:
            font_cache[key] = ImageFont.truetype(str(bold_font_path if weight == 'bold' else light_font_path), sz)
        return font_cache[key]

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

        tier = item.get('tier', 'body')
        w_font = get_font(item.get('weight', 'light'), int(item.get('font_size', layout['word_size'])))
        if tier == 'hero':
            col = hero_rgba
        elif tier == 'gold':
            col = gold_rgba
        elif tier == 'micro':
            col = micro_rgba
        else:
            col = body_rgba

        # Give ~4 primary hero words a whisper-fine editorial gold underline for refined magazine hierarchy
        ul_col = underline_gold_rgba if (tier == 'hero' and idx % 4 == 0) else None
        sep_l = int(item.get('sep_left', 0))
        sep_r = int(item.get('sep_right', 0))
        sep_col = sep_gold_rgba if (sep_l > 0 or sep_r > 0) else None

        patch, pad_l = _render_text_patch(
            item['text'],
            w_font,
            col,
            tracking=float(item.get('tracking', 0.0)),
            underline_rgba=ul_col,
            dot_rgba=sep_col,
            dot_left_x=sep_l,
            dot_right_x=sep_r,
            dot_kind=str(item.get('sep_kind', 'dot')),
        )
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
            'tier': tier,
            'frame': frame_idx,
            'time': round(frame_idx / fps, 4),
            'position': [crop_x0, crop_y0],
            'patch': sub_patch,
        })
    return title_layer, events
