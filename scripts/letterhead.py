#!/usr/bin/env python3
"""Editorial New Year letterhead lower panel: gold-flecked Xuan paper, crimson double frame, swaying lanterns & optical edge wrap."""
from __future__ import annotations

import math
import random
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont


def _region_clear(avoid_mask: Image.Image, box: tuple[int, int, int, int], max_occ: float = 0.03) -> bool:
    w, h = avoid_mask.size
    x0, y0 = max(0, int(box[0])), max(0, int(box[1]))
    x1, y1 = min(w, int(box[2])), min(h, int(box[3]))
    if x1 <= x0 or y1 <= y0:
        return False
    crop = avoid_mask.crop((x0, y0, x1, y1))
    total = max(1, (x1 - x0) * (y1 - y0))
    occ = sum(crop.histogram()[32:]) / total
    return occ <= max_occ


def apply_warm_vignette(img_rgb: Image.Image, edge_color: tuple[int, int, int] = (194, 152, 102), strength: float = 0.30) -> Image.Image:
    w, h = img_rgb.size
    gw, gh = 240, 160
    mask = Image.new('L', (gw, gh), 0)
    mpx = mask.load()
    for y in range(gh):
        ny = (y / (gh - 1) - 0.5) * 2.0
        for x in range(gw):
            nx = (x / (gw - 1) - 0.5) * 2.0
            d = math.hypot(nx * 0.92, ny * 1.05)
            v = max(0.0, min(1.0, (d - 0.55) / 0.78)) ** 1.65
            mpx[x, y] = int(round(v * 255 * strength))
    tint = Image.new('RGB', (w, h), edge_color)
    return Image.composite(tint, img_rgb, mask.resize((w, h), Image.Resampling.BILINEAR))


def add_gold_leaf_flecks(base_rgb: Image.Image, seed: int = 29, count: int = 220) -> Image.Image:
    rng = random.Random(f'letterhead-gold:{seed}')
    w, h = base_rgb.size
    overlay = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    for i in range(count):
        x = rng.uniform(14, w - 14)
        y = rng.uniform(14, h - 14)
        big = (i % 7 == 0)
        sz = rng.uniform(4.4, 10.5) if big else rng.uniform(1.4, 4.0)
        n_pts = rng.randint(4, 6)
        rot = rng.uniform(0.0, 6.283)
        pts = []
        for k in range(n_pts):
            ang = rot + k * (2.0 * math.pi / n_pts) + rng.uniform(-0.35, 0.35)
            rad = sz * rng.uniform(0.45, 1.05)
            pts.append((x + math.cos(ang) * rad, y + math.sin(ang) * rad))
        col = rng.choice([(218, 168, 74), (202, 148, 56), (232, 188, 98), (186, 134, 48)])
        a = int(round(rng.uniform(55, 132 if big else 102)))
        draw.polygon(pts, fill=(*col, min(255, a)))
        if big and a > 60:
            draw.line([pts[0], pts[1]], fill=(255, 244, 206, min(255, int(a * 0.68))), width=1)
    return Image.alpha_composite(base_rgb.convert('RGBA'), overlay).convert('RGB')


def _draw_ruyi_corner(draw: ImageDraw.ImageDraw, x: int, y: int, sx: int, sy: int, col: tuple[int, int, int, int], r: int = 20) -> None:
    draw.line([(x, y + sy * r * 1.9), (x, y), (x + sx * r * 1.9, y)], fill=col, width=2)
    draw.line(
        [(x + sx * 8, y + sy * r * 1.1), (x + sx * 8, y + sy * 8), (x + sx * r * 1.1, y + sy * 8)],
        fill=(col[0], col[1], col[2], int(col[3] * 0.65)),
        width=1,
    )


def _draw_cloud_scroll(draw: ImageDraw.ImageDraw, cx: float, cy: float, s: float, col: tuple[int, int, int, int]) -> None:
    w = max(1, round(2.0 * s))
    draw.arc((cx - 38 * s, cy - 12 * s, cx - 6 * s, cy + 16 * s), 140, 350, fill=col, width=w)
    draw.arc((cx - 16 * s, cy - 22 * s, cx + 22 * s, cy + 16 * s), 175, 360, fill=col, width=w)
    draw.arc((cx + 12 * s, cy - 10 * s, cx + 44 * s, cy + 16 * s), 190, 40, fill=col, width=w)
    draw.line([(cx - 46 * s, cy + 12 * s), (cx + 42 * s, cy + 12 * s)], fill=col, width=w)


def _draw_mini_seal(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    size: int,
    lines: tuple[str, str],
    font_bold_path: Path,
    fg: tuple[int, int, int, int] = (156, 36, 30, 195),
) -> None:
    draw.rounded_rectangle((x, y, x + size, y + size), radius=5, outline=fg, width=2)
    draw.rounded_rectangle(
        (x + 3, y + 3, x + size - 3, y + size - 3),
        radius=3,
        outline=(fg[0], fg[1], fg[2], int(fg[3] * 0.45)),
        width=1,
    )
    f = ImageFont.truetype(str(font_bold_path), max(11, int(size * 0.34)))
    for row_i, txt in enumerate(lines):
        bb = draw.textbbox((0, 0), txt, font=f)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        tx = x + (size - tw) / 2 - bb[0]
        ty = y + size * (0.28 if row_i == 0 else 0.70) - th / 2 - bb[1]
        draw.text((tx, ty), txt, font=f, fill=fg)


def _render_lantern_sprite(scale: float) -> tuple[Image.Image, tuple[int, int]]:
    """Render an anti-aliased minimalist hand-drawn crimson/gold lantern sprite & its top pivot (px, py)."""
    ss = 2
    s = scale * ss
    sw = int(math.ceil(96 * s))
    sh = int(math.ceil(132 * s))
    cx = sw / 2.0
    top_y = 6.0 * ss

    im = Image.new('RGBA', (sw, sh), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    crimson = (162, 42, 34, 215)
    gold = (206, 148, 58, 222)

    y_body = top_y + 42 * s
    d.line([(cx, top_y), (cx, y_body - 28 * s)], fill=gold, width=max(2, round(2.0 * s)))
    d.ellipse((cx - 3.5 * s, y_body - 35 * s, cx + 3.5 * s, y_body - 28 * s), fill=gold)
    d.rectangle((cx - 12 * s, y_body - 28 * s, cx + 12 * s, y_body - 22 * s), fill=gold)
    d.rectangle((cx - 11 * s, y_body + 22 * s, cx + 11 * s, y_body + 27 * s), fill=gold)

    body_fill = (crimson[0], crimson[1], crimson[2], int(crimson[3] * 0.22))
    d.ellipse((cx - 28 * s, y_body - 23 * s, cx + 28 * s, y_body + 23 * s), fill=body_fill, outline=crimson, width=max(2, round(2.5 * s)))
    d.ellipse(
        (cx - 15 * s, y_body - 23 * s, cx + 15 * s, y_body + 23 * s),
        outline=(crimson[0], crimson[1], crimson[2], int(crimson[3] * 0.65)),
        width=max(1, round(1.5 * s)),
    )
    d.line([(cx, y_body - 23 * s), (cx, y_body + 23 * s)], fill=(gold[0], gold[1], gold[2], int(gold[3] * 0.72)), width=max(1, round(1.5 * s)))

    dm = 5.5 * s
    d.polygon([(cx, y_body - dm), (cx + dm, y_body), (cx, y_body + dm), (cx - dm, y_body)], fill=gold)

    d.line([(cx, y_body + 27 * s), (cx, y_body + 40 * s)], fill=gold, width=max(2, round(2.0 * s)))
    d.ellipse((cx - 3 * s, y_body + 36 * s, cx + 3 * s, y_body + 42 * s), fill=gold)
    for dx in (-4.5, -1.5, 1.5, 4.5):
        d.line(
            [(cx + dx * 0.35 * s, y_body + 42 * s), (cx + dx * s, y_body + 66 * s)],
            fill=(crimson[0], crimson[1], crimson[2], int(crimson[3] * 0.82)),
            width=max(1, round(1.6 * s)),
        )

    out_w, out_h = max(1, round(sw / ss)), max(1, round(sh / ss))
    sprite = im.resize((out_w, out_h), Image.Resampling.LANCZOS)
    return sprite, (round(cx / ss), round(top_y / ss))


def build_letterhead_paper(
    base_paper_rgb: Image.Image,
    lower_alpha: Image.Image,
    lower_pos_local: tuple[int, int],
    connector_alpha_lower: Image.Image,
    open_side: str,
    font_bold_path: Path,
    font_light_path: Path,
    seed: int = 29,
) -> dict[str, Any]:
    """Build Option-4 New Year letterhead paper, avoid mask for fireworks, and animated lantern descriptors."""
    pw, ph = base_paper_rgb.size

    # Warm amber vignette + torn antique gold-leaf flecks embedded in the fiber paper
    paper_rgb = apply_warm_vignette(base_paper_rgb, edge_color=(194, 152, 102), strength=0.30)
    paper_rgb = add_gold_leaf_flecks(paper_rgb, seed=seed, count=220)

    # Subject & connector masks in lower-panel local coords for smart ornament placement
    subj_local = Image.new('L', (pw, ph), 0)
    subj_local.paste(lower_alpha, lower_pos_local)
    avoid_both = ImageChops.lighter(
        subj_local.filter(ImageFilter.MaxFilter(9)),
        connector_alpha_lower.filter(ImageFilter.MaxFilter(11)),
    )

    deco = Image.new('RGBA', (pw, ph), (0, 0, 0, 0))
    d = ImageDraw.Draw(deco)
    deco_avoid = Image.new('L', (pw, ph), 0)
    ad = ImageDraw.Draw(deco_avoid)

    # 1. Classic crimson double-ruled Chinese letter paper border + corner frets
    red_b = (156, 38, 32, 165)
    red_soft = (156, 38, 32, 95)
    d.rectangle((22, 22, pw - 22, ph - 22), outline=red_b, width=2)
    d.rectangle((30, 30, pw - 30, ph - 30), outline=red_soft, width=1)
    _draw_ruyi_corner(d, 22, 22, 1, 1, red_b, r=20)
    _draw_ruyi_corner(d, pw - 22, 22, -1, 1, red_b, r=20)
    _draw_ruyi_corner(d, 22, ph - 22, 1, -1, red_b, r=20)
    _draw_ruyi_corner(d, pw - 22, ph - 22, -1, -1, red_b, r=20)

    # 2. Auspicious cloud scrolls in open upper margins (auto-skipped if person/loop occupies spot)
    clouds_placed = 0
    for cx, cy, sc, alpha_c in ((210, 92, 0.82, 145), (pw - 196, 152, 0.72, 130)):
        box = (cx - 48, cy - 28, cx + 48, cy + 28)
        if _region_clear(avoid_both, box, max_occ=0.02):
            _draw_cloud_scroll(d, cx, cy, sc, (196, 142, 58, alpha_c))
            ad.rectangle((cx - 56, cy - 34, cx + 56, cy + 34), fill=255)
            clouds_placed += 1

    # 3. Vertical poetic New Year margin inscription ("岁岁常欢愉" + "2027" mini seal) on the open side
    inscription_side = None
    inscr_candidates = ['left', 'right'] if open_side == 'left' else ['right', 'left']
    for side in inscr_candidates:
        ix = 52 if side == 'left' else pw - 82
        inscr_box = (ix - 12, 200, ix + 44, 418)
        if _region_clear(avoid_both, inscr_box, max_occ=0.02):
            fl = ImageFont.truetype(str(font_light_path), 22)
            for idx, ch_t in enumerate('岁岁常欢愉'):
                d.text((ix, 210 + idx * 30), ch_t, font=fl, fill=(154, 42, 36, 165))
            _draw_mini_seal(d, ix - 4, 372, 36, ('20', '27'), font_bold_path, fg=(156, 36, 30, 195))
            ad.rectangle((ix - 24, 194, ix + 56, 428), fill=255)
            inscription_side = side
            break

    # 4. Plan 1-2 delicate hanging lanterns along top inner border (y=30), rendered live with gentle breeze sway!
    lanterns: list[dict[str, Any]] = []
    for idx, (lx, lscale, phase) in enumerate(((106, 1.02, 0.0), (pw - 102, 0.86, 1.9))):
        lbox = (lx - 42, 28, lx + 42, 164)
        if _region_clear(avoid_both, lbox, max_occ=0.03):
            sprite, pivot = _render_lantern_sprite(lscale)
            lanterns.append({
                'anchor': (lx, 30),
                'scale': lscale,
                'phase': phase,
                'amp_deg': 2.3 if idx == 0 else 2.7,
                'freq_hz': 0.27 if idx == 0 else 0.31,
                'sprite': sprite,
                'pivot': pivot,
            })
            ad.rectangle((lx - 66, 20, lx + 66, 186), fill=255)

    paper_rgba = Image.alpha_composite(paper_rgb.convert('RGBA'), deco)

    return {
        'style': 'letterhead',
        'paper_rgba': paper_rgba,
        'paper_rgb': paper_rgb,
        'lanterns': lanterns,
        'deco_avoid_lower': deco_avoid,
        'clouds_placed': clouds_placed,
        'inscription_side': inscription_side,
        'gold_seam': True,
        'upper_warm_tint': 0.045,
    }


def composite_swaying_lanterns(
    panel_rgba: Image.Image,
    lanterns: list[dict[str, Any]],
    t_sec: float,
    inv_mask: Image.Image | None = None,
) -> None:
    """Composite delicately swaying hanging lanterns onto the lower panel (occluded behind subject if inv_mask given)."""
    if not lanterns:
        return
    pw, ph = panel_rgba.size
    for lan in lanterns:
        ang = lan['amp_deg'] * math.sin(2.0 * math.pi * lan['freq_hz'] * t_sec + lan['phase'])
        sprite: Image.Image = lan['sprite']
        px, py = lan['pivot']
        ax, ay = lan['anchor']
        # Rotate around exact top hanging string pivot so the knot stays locked to the red border!
        rot = sprite.rotate(ang, resample=Image.Resampling.BICUBIC, center=(px, py), expand=False)
        dx, dy = ax - px, ay - py
        # Clamp safely within panel bounds
        x0, y0 = max(0, dx), max(0, dy)
        x1, y1 = min(pw, dx + rot.width), min(ph, dy + rot.height)
        if x1 > x0 and y1 > y0:
            patch = rot.crop((x0 - dx, y0 - dy, x1 - dx, y1 - dy))
            if inv_mask is not None:
                patch.putalpha(ImageChops.multiply(patch.getchannel('A'), inv_mask.crop((x0, y0, x1, y1))))
            panel_rgba.alpha_composite(patch, (x0, y0))


def apply_optical_edge_wrap(
    lower_layer: Image.Image,
    paper_rgb: Image.Image,
    lower_pos_local: tuple[int, int],
) -> Image.Image:
    """Apply subtle warm paper edge blend on outermost 3px silhouette rim & light fiber unify (zero white-collar halo)."""
    pw, ph = paper_rgb.size
    px, py = lower_pos_local
    lw, lh = lower_layer.size

    full_subj = Image.new('RGB', (pw, ph), (0, 0, 0))
    full_subj.paste(lower_layer.convert('RGB'), (px, py))
    full_a = Image.new('L', (pw, ph), 0)
    full_a.paste(lower_layer.getchannel('A'), (px, py))

    # 1. Subtle normal-blend edge softness on outermost 3px rim only (never screen-brightens white collars!)
    bg_blur = paper_rgb.filter(ImageFilter.GaussianBlur(10))
    inner = full_a.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(2.0))
    rim_mask = ImageChops.subtract(full_a, inner).point(lambda v: min(255, round(v * 0.24)))
    wrapped = Image.composite(bg_blur, full_subj, rim_mask)

    # 2. Whisper-subtle 8% warm paper fiber print cohesion so subject sits naturally on Xuan paper
    bg_low = paper_rgb.filter(ImageFilter.GaussianBlur(5))
    mid = Image.new('RGB', (pw, ph), (128, 128, 128))
    highpass = ImageChops.subtract(ImageChops.add(mid, ImageChops.subtract(paper_rgb, bg_low)), ImageChops.subtract(bg_low, paper_rgb))
    cohesive = Image.blend(wrapped, ImageChops.soft_light(wrapped, highpass), 0.08)

    out_crop = cohesive.crop((px, py, px + lw, py + lh)).convert('RGBA')
    out_crop.putalpha(lower_layer.getchannel('A'))
    return out_crop
