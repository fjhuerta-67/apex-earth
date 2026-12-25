"""Offline AC point-to-point UI. No game assets, network calls or basemap tiles."""

from __future__ import annotations

import io
import json
import random
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw, ImageFont

# Catalog aliases are only for the seven shipped stages. Never apply their place
# names to a new route just because it has similar words in its title.
_STAGES = {
    'alt-carretera-m-xico-cuernavaca-libr-241cc900': ('Cuernavaca', 'Mexico', 'México Libre', 'Cuernavaca', 'sierra'),
    'autopista-95d-cuota-la-pera-5f4a830d': ('Tres Marías', 'Mexico', 'Autopista 95D', 'La Pera', 'sierra'),
    'i-5-north-54-disneyland-f397ba39': ('Anaheim', 'USA', 'I-5 North', 'Anaheim', 'city'),
    'monaco-harbour-riviera-f82a0e51': ('Monaco', 'Monaco', 'Monaco', 'Harbour', 'city'),
    'pacific-coast-highway-malibu-291111e0': ('Malibu', 'USA', 'Pacific Coast', 'Highway', 'coast'),
    'stelvio-upper-hairpins-27dbf743': ('Stelvio', 'Italy', 'Stelvio', 'Upper Hairpins', 'alpine'),
    'stelvio-west-tunnels-bormio-38569e94': ('Bormio', 'Italy', 'Stelvio West', 'Bormio Tunnels', 'alpine'),
}

# Four palettes for the original travel posters: sky, sunset, three ridges, ink.
_PALETTES = {
    'sierra': ('372c55', 'ffad65', 'c8594c', '763844', '422d42', '201d32'),
    'city':   ('282c60', 'ff927d', 'b65778', '644576', '35315a', '181930'),
    'coast':  ('155876', 'ffc88c', 'c58467', '387180', '135068', '0a293f'),
    'alpine': ('123e64', 'ffe1ab', '79999e', '366380', '1c3e57', '0c2035'),
}


def _png(image):
    output = io.BytesIO()
    image.save(output, format='PNG', compress_level=5)
    return output.getvalue()


def _drawing(points, size, gates, stroke):
    """Transparent, north-up linework, with a start ring and chequered finish."""
    image = Image.new('RGBA', (size[0] * 2, size[1] * 2))
    draw = ImageDraw.Draw(image)
    pixels = np.rint(points * 2).astype(int)
    # Skip subpixel repeats on long, densely sampled stages.
    keep = np.r_[True, np.any(np.diff(pixels, axis=0), axis=1)]
    line = [tuple(p) for p in pixels[keep].tolist()]
    navy = '#0e2131'
    draw.line(line, navy, stroke * 2 + 6, joint='curve')
    draw.line(line, '#ffffff', stroke * 2, joint='curve')
    x, y = pixels[gates[0]].tolist()
    radius = stroke + 8
    for r, color in ((radius + 4, navy), (radius, '#58efcb'), (radius // 2, navy)):
        draw.ellipse((x - r, y - r, x + r, y + r), color)
    x, y = pixels[gates[1]].tolist()
    cell = max(5, radius // 2)
    x, y = x - cell * 2, y - cell * 2
    draw.rectangle((x - 4, y - 4, x + 4 * cell + 4, y + 4 * cell + 4), navy)
    for i in range(4):
        for j in range(4):
            if (i + j) % 2 == 0:
                a, b = x + i * cell, y + j * cell
                draw.rectangle((a, b, a + cell - 1, b + cell - 1), '#fff4dc')
    return _png(image.resize(size, Image.Resampling.LANCZOS))


def _maps(xz, gates):
    # Content Manager TrackMapRenderer: offsets are metres (including padding),
    # SCALE_FACTOR is metres per pixel. X is right; south-positive Z is down.
    # https://github.com/gro-ove/actools/blob/master/AcTools.Render/Kn5SpecificSpecial/TrackMapRenderer.cs#L787-L794
    low, extent = xz.min(axis=0), np.ptp(xz, axis=0)
    margin = 24
    scale = max(float(extent.max()), 1.0) / (2048 - 2 * margin)
    offset = margin * scale - low
    width, height = np.ceil(extent / scale - 1e-8).astype(int) + 2 * margin
    config = (f'[PARAMETERS]\nWIDTH={width}\nHEIGHT={height}\nMARGIN={margin}\n'
              f'SCALE_FACTOR={scale:.12f}\nX_OFFSET={offset[0]:.9f}\nZ_OFFSET={offset[1]:.9f}\nDRAWING_SIZE=10\n')
    hud = _drawing((xz + offset) / scale, (int(width), int(height)), gates, 6)
    # 4x Content Manager's 365 x 192 track-outline slot, aspect preserved.
    size = (1460, 768)
    fit = max(float(np.max(extent / (np.array(size) - 96))), 1e-6)
    outline = _drawing((xz - low - extent / 2) / fit + np.array(size) / 2, size, gates, 14)
    return {'map.png': hud, 'data/map.ini': config.encode('ascii'), 'ui/outline.png': outline}


@lru_cache(maxsize=48)
def _font(size):
    for filename in ('DejaVuSans-Bold.ttf', 'arialbd.ttf', 'Arial Bold.ttf'):
        try:
            return ImageFont.truetype(filename, size)
        except OSError:
            pass
    return ImageFont.load_default(size=size)


def _label(draw, xy, text, size, width, color='#fff8e8'):
    text = ' '.join(text.split()).upper()[:96]
    length = max(1, draw.textlength(text, font=_font(size)))
    size = max(19, min(size, int(size * width / length)))
    font = _font(size)
    while len(text) > 1 and draw.textlength(text, font=font) > width:
        text = text[:-2].rstrip() + '…'
    draw.text(xy, text, fill=color, font=font, anchor='lt')


def _landscape(theme, seed, profile):
    """Stylized travel poster, not a screenshot. Ridgelines use the stage profile."""
    rng = random.Random(seed)
    sky, dusk, far, mid, near, ink = _PALETTES[theme]
    gradient = np.linspace(list(bytes.fromhex(sky)), list(bytes.fromhex(dusk)), 420).astype('uint8')
    canvas = Image.new('RGB', (1420, 800), '#' + ink)
    canvas.paste(Image.fromarray(gradient[:, None, :]).resize((1420, 420)))
    draw = ImageDraw.Draw(canvas)
    draw.ellipse((965, 96, 1255, 386), '#fff0bc')
    for y in range(232, 374, 16):
        draw.rectangle((949, y, 1260, y + (y - 214) // 21), tuple(gradient[y].tolist()))
    # Offset ridges, with a descending valley towards the vanishing point.
    for layer, color in enumerate((far, mid, near)):
        points = []
        for i in range(81):
            x = round(i * 1420 / 80)
            relief = profile[(i * 5 + 117 * layer) % len(profile)]
            depth = min(1.0, abs(x - 1040) / 340)
            y = 396 + layer * 48 - (96 * relief + rng.uniform(18, 89)) * (0.35 + depth)
            points.append((x, round(y)))
        draw.polygon(points + [(1420, 540), (0, 540)], '#' + color)
        if theme == 'alpine' and layer == 0:
            for a, peak, b in zip(points, points[1:], points[2:]):
                if peak[1] < min(a[1], b[1]) - 24:
                    draw.polygon([a, peak, b, (peak[0] + 4, peak[1] + 22)], '#f9dfbf')
    if theme == 'city':
        for x in range(590, 1420, 29):
            y = rng.randrange(285, 442) + int(83 * np.exp(-((x - 1040) / 130) ** 2))
            draw.rectangle((x, y, x + rng.randrange(17, 35), 530), '#' + ink)
            for light in range(y + 11, 483, 14):
                if rng.random() < 0.57:
                    draw.line((x + 4, light, x + 12, light), '#ffb98a', 3)
    elif theme == 'coast':
        draw.rectangle((0, 385, 1420, 520), '#287888')
        for _ in range(115):
            x, y = rng.randrange(780, 1420), rng.randrange(386, 501)
            draw.line((x, y, x + rng.randrange(3, 63), y), '#f7c795' if abs(x - 1080) < 62 else '#56a5a0', 2)
    else:
        for x in range(610, 1420, 8):
            height = int(rng.uniform(0.35, 1.0) * (32 + abs(x - 1040) * 0.53))
            draw.polygon([(x, 505 - height), (x - height // 5, 520), (x + height // 5, 520)], '#' + ink)
    draw.polygon([(0, 453), (635, 411), (1070, 484), (1420, 432), (1420, 800), (0, 800)], '#' + ink)
    # Sweeping ribbon with contrasting shoulders, vanishing-point lane dashes.
    t = np.linspace(0, 1, 161)
    center = 1070 + 114 * np.sin(t * 5.8) - 178 * t ** 2
    spread = 6 + 400 * t ** 1.75
    def edge(offset):
        return list(zip((center + spread * offset).astype(int).tolist(), (478 + 196 * t).astype(int).tolist()))
    for width, color in ((1.04, '#ff9467'), (1.0, '#34384d'), (0.94, '#ffe5b8'), (0.92, '#34384d')):
        draw.polygon(edge(-width) + edge(width)[::-1], color)
    for a, b in ((14, 17), (24, 29), (39, 46), (59, 70), (90, 107), (133, 159)):
        draw.polygon(edge(-0.018)[a:b] + edge(0.018)[a:b][::-1], '#ffcc72')
    shade = np.clip(1.05 - np.arange(1420) / 960, 0, 0.93)
    canvas.paste('#' + ink, (0, 0, 1420, 800), Image.fromarray((shade[None, :] * 255).astype('uint8')).resize(canvas.size))
    return canvas


def _preview(title, location, theme, seed, station, elevations, length, timed):
    profile = np.interp(np.linspace(station[0], station[-1], 513), station, elevations)
    profile = (profile - profile.min()) / max(1.0, float(np.ptp(profile)))
    image = _landscape(theme, seed, profile)
    draw = ImageDraw.Draw(image)
    accent = '#72f3d0' if theme in ('alpine', 'coast') else '#ffc372'
    for x in (70, 90, 110):
        draw.polygon([(x, 85), (x + 15, 55), (x + 29, 55), (x + 14, 85)], accent)
    _label(draw, (164, 58), 'APEX EARTH    /    A TO B', 29, 690)
    _label(draw, (65, 176), title[0], 107, 835)
    _label(draw, (65, 294), title[1], 92, 845, accent)
    _label(draw, (70, 442), location, 34, 720)
    draw.rectangle((0, 660, 1420, 800), '#0c1825')
    for x, label, value in ((70, 'ROAD', f'{length / 1000:.2f} km'), (377, 'TIMED', f'{timed / 1000:.2f} km'),
                            (681, 'NET RISE', f'{elevations[-1] - elevations[0]:+.0f} m')):
        _label(draw, (x, 689), label, 24, 255, accent)
        _label(draw, (x, 731), value, 42, 265)
    points = [(971 + i * 3 // 4, int(763 - h * 70)) for i, h in enumerate(profile)]
    draw.polygon(points + [(1355, 773), (971, 773)], '#234451')
    draw.line(points, accent, 4)
    for x, y in (points[0], points[-1]):
        draw.ellipse((x - 6, y - 6, x + 6, y + 6), '#fff8e8')
    return _png(image)


def ui_files(meta: dict, spline: np.ndarray, track_id: str, origin: np.ndarray) -> dict[str, bytes]:
    """Return paths relative to the AC track folder; never modify the source arrays."""
    spline = np.asarray(spline)
    origin = np.asarray(origin, dtype=float)
    if spline.ndim != 2 or len(spline) < 2 or spline.shape[1] < 17 or origin.shape != (3,):
        raise ValueError('Expected a packed road spline and XYZ origin')
    station = spline[:, 0].astype(float)
    xyz = spline[:, 1:4] - origin
    if not (np.isfinite(xyz).all() and np.isfinite(station).all() and np.all(np.diff(station) > 0)):
        raise ValueError('Non-finite geometry or non-increasing station')
    end = station[-1]
    start = int(np.argmin(np.abs(station - 40)))
    finish = int(np.argmin(np.abs(station - (end - min(220.0, end * 0.1)))))
    if finish <= start:
        start, finish = 0, len(station) - 1
    length = float(meta.get('lengthM', end))
    timed = station[finish] - station[start]
    name = ' '.join(str(meta.get('name') or track_id).split())[:160]
    stage = _STAGES.get(meta.get('id', track_id))
    if stage:
        city, country, first, second, theme = stage
    else:
        signs = meta.get('placeSigns') or []
        city = meta.get('city') or (signs[0].get('name') if signs else None) or ''
        country = meta.get('country') or ''
        words = name.split()
        split = min(range(1, len(words)), key=lambda i: abs(len(' '.join(words[:i])) - len(name) / 2), default=1)
        first, second = ' '.join(words[:split]), ' '.join(words[split:]) or 'Road stage'
        theme = 'alpine' if np.ptp(xyz[:, 1]) > 400 else 'sierra'
    location = '  /  '.join(dict.fromkeys(filter(None, [city, country]))) or 'Custom road stage'
    info = {
        'name': name, 'author': 'Apex Earth', 'version': '1.0', 'city': city, 'country': country,
        'tags': [t for t in (country, 'real road', 'point-to-point', 'A to B') if t],
        'length': f'{length:.0f}', 'width': f'{2 * np.median(spline[:, 16]):.1f}', 'pitboxes': '1', 'run': 'A to B',
        'description': (f'Solo road stage. {length / 1000:.2f} km total, {timed / 1000:.2f} km timed. '
                        f'Start {station[start]:.0f} m; finish {station[finish]:.0f} m. '
                        'Green ring marks the start; chequered square marks the finish.'),
    }
    if 'originLat' in meta and 'originLon' in meta:
        info['geotags'] = [f"{meta[key]:.6f}" for key in ('originLat', 'originLon')]
    files = _maps(xyz[:, (0, 2)], (start, finish))
    files['ui/ui_track.json'] = json.dumps(info, ensure_ascii=False, indent=2).encode('utf-8')
    files['ui/preview.png'] = _preview((first, second), location, theme, track_id, station, xyz[:, 1], length, timed)
    return files
