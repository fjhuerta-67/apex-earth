"""Real CC0 PBR textures, botanical foliage cards, and highway signage for AC exports.

Loads ambientCG CC0 1.0 photogrammetry scans from `unreal-client/Art/Surfaces/`
and `unreal-client/Art/Surfaces/Env/` when present, with clean deterministic
procedural fallbacks for the Lite source kit. Encodes mipmapped DXT1/DXT5 DDS
for Assetto Corsa's native shaders (no CSP required).
"""
from __future__ import annotations

from functools import lru_cache
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .ac_kn5 import MaterialDef, dds_dxt

ART = Path(__file__).resolve().parents[3] / 'unreal-client' / 'Art' / 'Surfaces'
ENV = ART / 'Env'
GRAIN_MEAN = 0.88


@lru_cache(maxsize=32)
def _font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    for name in ('DejaVuSans-Bold.ttf', 'arialbd.ttf', 'Arial Bold.ttf'):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def _load_scan(stem: str, channel: str, size: int) -> Image.Image | None:
    folder = ART if stem in ('Asphalt', 'Concrete') else ENV
    path = folder / f'T_{stem}_{channel}.jpg'
    if path.is_symlink() or not path.is_file():
        return None
    with Image.open(path) as im:
        mode = 'L' if channel == 'Roughness' else 'RGB'
        if im.size != (size, size):
            return im.convert(mode).resize((size, size), Image.Resampling.LANCZOS)
        return im.convert(mode)


def _noise_tile(seed_key: str, rgb: tuple[int, int, int], size: int, amp: float = 10.0) -> Image.Image:
    rng = np.random.default_rng(sum((i + 1) * ord(c) for i, c in enumerate(seed_key)))
    y, x = np.mgrid[0:size, 0:size] * (2 * math.pi / size)
    sig = rng.normal(0, amp * 0.45, (size, size))
    for _ in range(14):
        u, v = rng.integers(-8, 9, 2)
        sig += amp * 0.25 * np.cos(x * u + y * v + rng.uniform(0, math.tau))
    arr = np.clip(np.asarray(rgb, np.float32) + sig[..., None], 0, 255).astype(np.uint8)
    return Image.fromarray(arr, 'RGB')


def _pack_normal_gloss(normal_rgb: Image.Image | None, rough_l: Image.Image | None,
                       size: int, default_gloss: int = 48, strength: float = 1.0) -> Image.Image:
    """Pack DirectX tangent-space normal (RGB) + specular mask (A) for ksPerPixelNM."""
    if normal_rgb is None:
        out = np.full((size, size, 4), (128, 128, 255, default_gloss), dtype=np.uint8)
        return Image.fromarray(out, 'RGBA')
    n = np.asarray(normal_rgb, dtype=np.float32) * (2.0 / 255.0) - 1.0
    n[..., :2] *= strength
    ln = np.maximum(np.linalg.norm(n, axis=2, keepdims=True), 1e-6)
    n = n / ln * 0.5 + 0.5
    if rough_l is not None:
        r = np.asarray(rough_l, dtype=np.float32) / 255.0
        gloss = np.clip((1.0 - r) * 235.0 + 16.0, 12.0, 240.0).astype(np.uint8)
    else:
        gloss = np.full((size, size), default_gloss, dtype=np.uint8)
    rgba = np.empty((size, size, 4), dtype=np.uint8)
    rgba[..., :3] = np.clip(n * 255.0 + 0.5, 0, 255).astype(np.uint8)
    rgba[..., 3] = gloss
    return Image.fromarray(rgba, 'RGBA')


def _tint(im: Image.Image, target_rgb: tuple[int, int, int], preserve_chroma: float = 0.25) -> Image.Image:
    """Recolor a scanned PBR albedo while keeping its natural luminance texture."""
    a = np.asarray(im.convert('RGB'), dtype=np.float32) / 255.0
    lum = a @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
    mean_l = max(float(lum.mean()), 0.08)
    base = (lum / mean_l)[..., None] * (np.asarray(target_rgb, np.float32) / 255.0)
    mixed = base * (1.0 - preserve_chroma) + a * preserve_chroma
    return Image.fromarray(np.clip(mixed * 255.0 + 0.5, 0, 255).astype(np.uint8), 'RGB')


def _detail_grain(stem: str, fallback_rgb: tuple[int, int, int], chroma: float = 0.35,
                  contrast: float = 0.85, size: int = 512) -> bytes:
    """Neutralized close-up detail texture for ksMultilayer_fresnel_nm (~0.82 mean)."""
    im = _load_scan(stem, 'Color', size) or _noise_tile('det_' + stem, fallback_rgb, size, amp=18.0)
    a = np.asarray(im.convert('RGB'), dtype=np.float32) / 255.0
    lum = a @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
    g = lum[..., None] * (1.0 - chroma) + a * chroma
    g = g / max(float(g.mean()), 0.05) * GRAIN_MEAN
    g = GRAIN_MEAN + (g - GRAIN_MEAN) * contrast
    return dds_dxt(Image.fromarray(np.clip(g * 255.0 + 0.5, 0, 255).astype(np.uint8), 'RGB'), 'DXT1')


def _guardrail_textures(size: int = 256) -> tuple[bytes, bytes]:
    """Corrugated galvanized steel W-beam rail diffuse + DirectX normal map."""
    y, x = np.mgrid[0:size, 0:size].astype(np.float32)
    v = y / size
    # Classic W-beam double-crest profile along V (height of rail).
    profile = (np.sin((v - 0.15) * math.pi * 2.8) * np.exp(-((v - 0.5) * 2.2) ** 2))
    slope_y = np.gradient(profile, axis=0) * size * 0.12
    rng = np.random.default_rng(404)
    spangle = rng.normal(0, 6.0, (size, size)).astype(np.float32)
    seam = np.where((x.astype(int) % (size // 2)) < 3, -24.0, 0.0)
    base = 158.0 + profile * 28.0 + spangle + seam
    rgb = np.stack([base * 0.97, base * 0.99, base * 1.03], axis=-1)
    diff = Image.fromarray(np.clip(rgb, 40, 235).astype(np.uint8), 'RGB')
    nx = np.where((x.astype(int) % (size // 2)) < 3, 0.25, 0.0).astype(np.float32)
    ny = np.clip(slope_y, -0.85, 0.85)
    nz = np.sqrt(np.maximum(0.05, 1.0 - nx * nx - ny * ny))
    gloss = np.clip(115.0 + profile * 35.0 + spangle, 40, 190).astype(np.uint8)
    n_rgba = np.empty((size, size, 4), dtype=np.uint8)
    n_rgba[..., 0] = np.clip((nx * 0.5 + 0.5) * 255, 0, 255).astype(np.uint8)
    n_rgba[..., 1] = np.clip((ny * 0.5 + 0.5) * 255, 0, 255).astype(np.uint8)
    n_rgba[..., 2] = np.clip((nz * 0.5 + 0.5) * 255, 0, 255).astype(np.uint8)
    n_rgba[..., 3] = gloss
    return dds_dxt(diff, 'DXT1'), dds_dxt(Image.fromarray(n_rgba, 'RGBA'), 'DXT5', is_normal=True)


def _window_textures(curtain_wall: bool, size: int = 512) -> tuple[bytes, bytes]:
    """Architectural glass curtain-wall or residential window band with normals."""
    rng = np.random.default_rng(701 if curtain_wall else 702)
    cols, rows = (8, 8) if curtain_wall else (4, 1)
    cw, ch = size // cols, size // rows
    diff = Image.new('RGB', (size, size), (42, 48, 56) if curtain_wall else (178, 174, 166))
    dd = ImageDraw.Draw(diff)
    nrm = np.full((size, size, 4), (128, 128, 255, 210 if curtain_wall else 35), dtype=np.uint8)
    for r in range(rows):
        for c in range(cols):
            x0, y0 = c * cw, r * ch
            pad_x = 4 if curtain_wall else 12
            pad_y = 6 if curtain_wall else 14
            # Subtle interior tone + sky reflection gradient.
            shade = rng.uniform(0.65, 1.25)
            warm = rng.random() < 0.14
            for py in range(y0 + pad_y, y0 + ch - pad_y):
                t = (py - y0 - pad_y) / max(1, ch - 2 * pad_y)
                if warm:
                    col = (int(min(255, 118 * shade)), int(min(255, 102 * shade)), int(min(255, 78 * shade)))
                else:
                    col = (
                        int(min(255, (92 + 34 * (1 - t)) * shade)),
                        int(min(255, (124 + 38 * (1 - t)) * shade)),
                        int(min(255, (152 + 40 * (1 - t)) * shade)),
                    )
                dd.line((x0 + pad_x, py, x0 + cw - pad_x - 1, py), fill=col)
            # Mullion + optional blind hint.
            if not curtain_wall:
                mx = x0 + cw // 2
                dd.rectangle((mx - 3, y0 + pad_y, mx + 3, y0 + ch - pad_y), fill=(195, 192, 185))
                my = y0 + int(ch * 0.48)
                dd.rectangle((x0 + pad_x, my - 2, x0 + cw - pad_x, my + 2), fill=(195, 192, 185))
                nrm[y0 + pad_y:y0 + ch - pad_y, x0 + pad_x:x0 + cw - pad_x, 3] = 225
            else:
                nrm[y0:y0 + pad_y, x0:x0 + cw, 3] = 45
                nrm[y0:y0 + ch, x0:x0 + pad_x, 3] = 45
                if rng.random() < 0.35:
                    bh = int((ch - 2 * pad_y) * rng.uniform(0.2, 0.55))
                    dd.rectangle((x0 + pad_x, y0 + pad_y, x0 + cw - pad_x - 1, y0 + pad_y + bh),
                                 fill=(132, 138, 144))
            # Beveled normal rim around frame.
            nrm[y0 + pad_y:y0 + pad_y + 2, x0 + pad_x:x0 + cw - pad_x, 1] = 210
            nrm[y0 + ch - pad_y - 2:y0 + ch - pad_y, x0 + pad_x:x0 + cw - pad_x, 1] = 45
            nrm[y0 + pad_y:y0 + ch - pad_y, x0 + pad_x:x0 + pad_x + 2, 0] = 45
            nrm[y0 + pad_y:y0 + ch - pad_y, x0 + cw - pad_x - 2:x0 + cw - pad_x, 0] = 210
    return dds_dxt(diff, 'DXT1'), dds_dxt(Image.fromarray(nrm, 'RGBA'), 'DXT5', is_normal=True)


def _tree_leaf_texture(size: int = 512) -> bytes:
    """Alpha-tested deciduous crown cluster with airy branch gaps and sunlit depth."""
    rng = np.random.default_rng(901)
    # Green-tinted edge color where alpha=0 to avoid halos in DXT5 mips.
    im = Image.new('RGBA', (size, size), (44, 68, 28, 0))
    dr = ImageDraw.Draw(im)
    cx, cy = size * 0.5, size * 0.54
    # Branching woody boughs radiating upward from lower center.
    for _ in range(12):
        ang = rng.uniform(-math.pi * 0.88, -math.pi * 0.12)
        dist = rng.uniform(size * 0.16, size * 0.34)
        mx = cx + math.cos(ang) * dist * 0.55 + rng.uniform(-10, 10)
        my = cy + size * 0.18 + math.sin(ang) * dist * 0.55
        ex = cx + math.cos(ang) * dist
        ey = cy + size * 0.18 + math.sin(ang) * dist
        w = int(rng.integers(5, 11))
        dr.line((cx, cy + size * 0.24, mx, my, ex, ey), fill=(58, 44, 30, 255), width=w)
    # Distinct outer sub-crowns leaving natural sky pockets between clusters.
    centers = [(cx, cy - 36, 98)]
    for k in range(11):
        a = k * (math.tau / 11.0) + rng.uniform(-0.22, 0.22)
        d = rng.uniform(72, 138)
        centers.append((cx + math.cos(a) * d, cy - 10 + math.sin(a) * d * 0.78, rng.uniform(46, 82)))
    for layer in range(3):
        for bx, by, br in centers:
            count = 54 if layer < 2 else 42
            for _ in range(count):
                a = rng.uniform(0, math.tau)
                r = br * (rng.uniform(0, 1) ** 0.58)
                lx, ly = bx + math.cos(a) * r, by + math.sin(a) * r
                rx, ry = rng.uniform(6, 15), rng.uniform(4, 11)
                sun = 0.52 + 0.56 * (1.0 - ly / size) + 0.28 * (layer / 2.0) + rng.uniform(-0.14, 0.14)
                col = (
                    int(np.clip(54 * sun + rng.uniform(-8, 12), 18, 178)),
                    int(np.clip(88 * sun + rng.uniform(-8, 15), 32, 198)),
                    int(np.clip(34 * sun + rng.uniform(-6, 8), 12, 118)),
                    255,
                )
                dr.ellipse((lx - rx, ly - ry, lx + rx, ly + ry), fill=col)
    return dds_dxt(im, 'DXT5', sharp_alpha=True)


def _tree_pine_texture(size: int = 512) -> bytes:
    """Alpha-tested alpine spruce/pine with irregular jagged tiered boughs and sky gaps."""
    rng = np.random.default_rng(902)
    im = Image.new('RGBA', (size, size), (24, 46, 28, 0))
    dr = ImageDraw.Draw(im)
    cx = size * 0.5
    # Tapered bark trunk visible through bough gaps near the base.
    dr.polygon([(cx - 5, size * 0.08), (cx + 5, size * 0.08),
                (cx + 12, size * 0.96), (cx - 12, size * 0.96)], fill=(60, 44, 30, 255))
    # Spire tip tufts.
    for i in range(10):
        t = i / 9.0
        y = size * (0.04 + t * 0.12)
        sp = 6 + t * 28
        for side in (-1.0, 1.0):
            ex = cx + side * sp * rng.uniform(0.75, 1.25)
            ey = y + rng.uniform(4, 14)
            dr.line((cx, y, ex, ey), fill=(32, 62, 38, 255), width=5)
            dr.ellipse((ex - 7, ey - 4, ex + 7, ey + 5), fill=(42, 78, 46, 255))
    # 16 uneven whorls with protruding drooping boughs and open gaps between tiers.
    for tier in range(16):
        t = tier / 15.0  # 0=upper, 1=lower
        base_y = size * (0.14 + t * 0.72) + rng.uniform(-6, 6)
        max_span = size * (0.09 + (t ** 0.78) * 0.36)
        for side in (-1.0, 1.0):
            for sub in range(2):
                reach = max_span * rng.uniform(0.62, 1.16) * (0.78 if sub else 1.0)
                if reach < 14:
                    continue
                sag = reach * rng.uniform(0.22, 0.44)
                y0 = base_y + rng.uniform(-5, 5)
                pts = []
                steps = 9
                for s_i in range(steps):
                    u = s_i / (steps - 1)
                    bx = cx + side * reach * u
                    by = y0 + sag * (u ** 1.45) - (8.0 * (u ** 3) if u > 0.7 else 0.0)
                    pts.append((bx, by, u))
                dr.line([(p[0], p[1]) for p in pts], fill=(50, 38, 26, 255), width=max(2, int(6 * (1 - 0.5 * (1 - t)))))
                # Clustered drooping needle sprays along each bough (denser at mid/tip, gaps between whorls).
                for bx, by, u in pts[1:]:
                    for _ in range(int(5 + 7 * u)):
                        ox = rng.uniform(-11, 11) * (0.6 + 0.5 * u)
                        oy = rng.uniform(-4, 14) * (0.5 + 0.7 * u)
                        nx, ny = bx + ox, by + oy
                        rx = rng.uniform(6, 15) * (0.7 + 0.45 * u)
                        ry = rng.uniform(3.5, 8.5)
                        sun = 0.46 + 0.44 * (1.0 - t) + 0.34 * u + rng.uniform(-0.14, 0.14)
                        col = (
                            int(np.clip(28 * sun + rng.uniform(-4, 8), 10, 108)),
                            int(np.clip(62 * sun + rng.uniform(-6, 10), 20, 145)),
                            int(np.clip(34 * sun + rng.uniform(-4, 8), 12, 98)),
                            255,
                        )
                        dr.ellipse((nx - rx, ny - ry, nx + rx, ny + ry), fill=col)
    return dds_dxt(im, 'DXT5', sharp_alpha=True)


def _tree_palm_texture(size: int = 512) -> bytes:
    """Alpha-tested arching feathered palm frond (stem along U from 0 to 1, V=0.5)."""
    rng = np.random.default_rng(903)
    im = Image.new('RGBA', (size, size), (56, 86, 36, 0))
    dr = ImageDraw.Draw(im)
    # Central rachis curving gently across X from 0 to size-1.
    def spine(t: float) -> tuple[float, float]:
        return t * size, size * (0.42 + 0.28 * (t ** 1.8) - 0.14 * t)

    for i in range(44):
        t = 0.04 + (i / 43.0) * 0.92
        sx, sy = spine(t)
        length = size * (0.14 + 0.28 * math.sin(t * math.pi))
        for side in (-1.0, 1.0):
            ang = math.atan2(0.45 * side, 0.85) + side * (0.42 - 0.28 * t) + rng.uniform(-0.08, 0.08)
            ex = sx + math.cos(ang) * length
            ey = sy + math.sin(ang) * length + (18.0 * (length / size))
            w = 7.0 * (0.6 + 0.5 * math.sin(t * math.pi))
            sun = 0.72 + 0.42 * (1.0 - abs(side - 0.3) * 0.5) + rng.uniform(-0.1, 0.1)
            col = (
                int(np.clip(74 * sun, 28, 175)),
                int(np.clip(116 * sun, 48, 200)),
                int(np.clip(42 * sun, 18, 115)),
                255,
            )
            dr.polygon([(sx, sy - w), (sx, sy + w), (ex, ey)], fill=col)
    pts = [spine(i / 40.0) for i in range(41)]
    dr.line(pts, fill=(92, 110, 48, 255), width=9)
    return dds_dxt(im, 'DXT5', sharp_alpha=True)


def _panel_texture(title: str, finish: bool) -> bytes:
    bg = (138, 32, 22) if finish else (12, 74, 54)
    panel = Image.new('RGB', (512, 128), bg)
    pen = ImageDraw.Draw(panel)
    pen.rounded_rectangle((4, 4, 507, 123), radius=10, outline='white', width=4)
    pen.text((256, 62), title, fill='white', font=_font(54), anchor='mm', stroke_width=1)
    for i in range(3):
        for j in range(6):
            if (i + j) % 2 == 0:
                for x in (16, 448):
                    pen.rectangle((x + i * 16, 16 + j * 16, x + (i + 1) * 16 - 1, 16 + (j + 1) * 16 - 1), fill='white')
    return dds_dxt(panel, 'DXT1')


def _chevron_texture(point_right: bool) -> bytes:
    im = Image.new('RGB', (128, 128), (24, 24, 26))
    dr = ImageDraw.Draw(im)
    dr.rectangle((3, 3, 124, 124), outline=(245, 198, 28), width=4)
    pts = [(32, 20), (66, 20), (102, 64), (66, 108), (32, 108), (68, 64)]
    if not point_right:
        pts = [(128 - x, y) for x, y in pts]
    dr.polygon(pts, fill=(248, 204, 28))
    return dds_dxt(im, 'DXT1')


def _brake_texture(dist: int) -> bytes:
    im = Image.new('RGB', (128, 128), (242, 242, 240))
    dr = ImageDraw.Draw(im)
    dr.rectangle((3, 3, 124, 124), outline=(28, 28, 30), width=4)
    bars = 3 if dist >= 150 else 2 if dist >= 100 else 1
    for i in range(bars):
        y = 18 + i * 24
        dr.polygon([(14, y + 14), (114, y), (114, y + 14), (14, y + 28)], fill=(195, 32, 26))
    dr.text((64, 100), str(dist), fill=(20, 20, 22), font=_font(30), anchor='mm')
    return dds_dxt(im, 'DXT1')


def build_sign_atlas(entries: list[tuple[str, str, str]]) -> tuple[bytes, list[tuple[float, float, float, float]]]:
    """Pack up to 64 highway/place/km signs into one 1024x1024 DXT1 atlas.

    Each entry is (kind, line1, line2) where kind is 'gantry', 'place', or 'km'.
    Returns (dds_bytes, list of (u0, v0, u1, v1) UV rects).
    """
    side = 1024
    cols, rows = 4, 16
    cw, ch = side // cols, side // rows  # 256 x 64
    atlas = Image.new('RGB', (side, side), (12, 78, 52))
    dr = ImageDraw.Draw(atlas)
    rects = []
    for idx, (kind, line1, line2) in enumerate(entries[:cols * rows]):
        c, r = idx % cols, idx // cols
        x0, y0 = c * cw, r * ch
        bg = (14, 92, 58) if kind == 'gantry' else (18, 66, 118) if kind == 'place' else (240, 240, 236)
        fg = (248, 250, 248) if kind != 'km' else (20, 24, 28)
        border = (248, 250, 248) if kind != 'km' else (24, 86, 54)
        dr.rectangle((x0, y0, x0 + cw - 1, y0 + ch - 1), fill=bg)
        dr.rounded_rectangle((x0 + 3, y0 + 3, x0 + cw - 4, y0 + ch - 4), radius=6, outline=border, width=3)
        t1 = ' '.join(line1.split())[:28]
        t2 = ' '.join(line2.split())[:30]
        if kind == 'km' or not t2:
            f1 = _font(30 if len(t1) <= 10 else 20)
            dr.text((x0 + cw // 2, y0 + ch // 2), t1, fill=fg, font=f1, anchor='mm')
        else:
            sz1 = 22 if len(t1) <= 14 else 17 if len(t1) <= 21 else 14
            dr.text((x0 + cw // 2, y0 + 22), t1, fill=fg, font=_font(sz1), anchor='mm')
            dr.text((x0 + cw // 2, y0 + 46), t2, fill=(228, 240, 232), font=_font(14), anchor='mm')
        rects.append(((x0 + 1.5) / side, (y0 + 1.5) / side, (x0 + cw - 1.5) / side, (y0 + ch - 1.5) / side))
    return dds_dxt(atlas, 'DXT1'), rects


def build_shared_assets() -> tuple[dict[str, MaterialDef], dict[str, bytes]]:
    """Build the shared PBR materials and DXT1/DXT5 textures used across a stage."""
    mats: dict[str, MaterialDef] = {}
    tex: dict[str, bytes] = {}

    def nm_mat(name: str, diff_im: Image.Image, nrm_im: Image.Image | None, rough_im: Image.Image | None,
               *, amb: float = 0.28, dif: float = 0.34, spec: float = 0.08, exp: float = 22.0,
               gloss: int = 45, strength: float = 1.0, diff_fmt: str = 'DXT1') -> None:
        dname, nname = f'{name}.dds', f'{name}_nm.dds'
        tex[dname] = dds_dxt(diff_im, diff_fmt)
        tex[nname] = dds_dxt(_pack_normal_gloss(nrm_im, rough_im, diff_im.size[0], gloss, strength),
                             'DXT5', is_normal=True)
        mats[name] = MaterialDef(
            name=name, shader='ksPerPixelNM',
            props={'ksAmbient': amb, 'ksDiffuse': dif, 'ksSpecular': spec,
                   'ksSpecularEXP': exp, 'ksEmissive': 0.0, 'ksAlphaRef': 0.0},
            textures=(('txDiffuse', 0, dname), ('txNormal', 1, nname)),
        )

    def flat_mat(name: str, dds_bytes: bytes, *, shader: str = 'ksPerPixel', alpha_tested: bool = False,
                 amb: float = 0.34, dif: float = 0.38, spec: float = 0.06, exp: float = 18.0,
                 emissive: float = 0.0, alpha_ref: float = 0.0) -> None:
        dname = f'{name}.dds'
        tex[dname] = dds_bytes
        mats[name] = MaterialDef(
            name=name, shader=shader, alpha_tested=alpha_tested,
            props={'ksAmbient': amb, 'ksDiffuse': dif, 'ksSpecular': spec,
                   'ksSpecularEXP': exp, 'ksEmissive': emissive, 'ksAlphaRef': alpha_ref},
            textures=(('txDiffuse', 0, dname),),
        )

    # Road & concrete (real CC0 Asphalt020L & Concrete045 with NormalDX + Roughness).
    asp_c = _load_scan('Asphalt', 'Color', 1024) or _noise_tile('asphalt', (84, 85, 86), 512, 16)
    asp_n = _load_scan('Asphalt', 'NormalDX', asp_c.size[0])
    asp_r = _load_scan('Asphalt', 'Roughness', asp_c.size[0])
    # Slightly deepen asphalt albedo for crisp contrast against white/yellow paint.
    asp_dark = _tint(asp_c, (78, 80, 82), preserve_chroma=0.45)
    nm_mat('asphalt', asp_dark, asp_n, asp_r, amb=0.25, dif=0.30, spec=0.14, exp=32.0, gloss=85, strength=0.85)
    # Darker, rougher shoulder & cross-road asphalt.
    sh_c = _tint(asp_c.resize((512, 512), Image.Resampling.LANCZOS), (62, 62, 60), preserve_chroma=0.35)
    sh_n = asp_n.resize((512, 512), Image.Resampling.LANCZOS) if asp_n else None
    sh_r = asp_r.resize((512, 512), Image.Resampling.LANCZOS) if asp_r else None
    nm_mat('shoulder', sh_c, sh_n, sh_r, amb=0.24, dif=0.28, spec=0.07, exp=16.0, gloss=40, strength=0.95)
    side_c = _tint(sh_c, (72, 74, 76), preserve_chroma=0.35)
    nm_mat('ACX_SIDE', side_c, sh_n, sh_r, amb=0.25, dif=0.28, spec=0.06, exp=16.0, gloss=38)

    con_c = _load_scan('Concrete', 'Color', 512) or _noise_tile('concrete', (168, 164, 156), 512, 12)
    con_n = _load_scan('Concrete', 'NormalDX', 512)
    con_r = _load_scan('Concrete', 'Roughness', 512)
    nm_mat('concrete', _tint(con_c, (162, 158, 150), 0.55), con_n, con_r, amb=0.28, dif=0.34, spec=0.07, exp=18.0)
    nm_mat('curb', _tint(con_c, (186, 182, 174), 0.45), con_n, con_r, amb=0.30, dif=0.36, spec=0.06, exp=16.0)
    nm_mat('tunnel_wall', _tint(con_c, (108, 108, 106), 0.45), con_n, con_r, amb=0.14, dif=0.22, spec=0.05, exp=14.0)

    # Lane paint (slightly weathered for realism).
    flat_mat('white', dds_dxt(_noise_tile('white', (232, 228, 214), 64, 6), 'DXT1'), amb=0.38, dif=0.46, spec=0.08, exp=24)
    flat_mat('yellow', dds_dxt(_noise_tile('yellow', (242, 178, 28), 64, 6), 'DXT1'), amb=0.38, dif=0.46, spec=0.08, exp=24)
    flat_mat('steel', dds_dxt(_noise_tile('steel', (134, 140, 146), 128, 9), 'DXT1'), amb=0.30, dif=0.34, spec=0.34, exp=64)
    flat_mat('ACX_STEEL', dds_dxt(_noise_tile('acx_steel', (118, 126, 134), 128, 9), 'DXT1'), amb=0.28, dif=0.32, spec=0.32, exp=60)
    flat_mat('tunnel_light', dds_dxt(Image.new('RGB', (32, 32), (255, 240, 210)), 'DXT1'), amb=0.95, dif=0.95, emissive=0.0)

    # Corrugated W-beam guardrail.
    gr_d, gr_n = _guardrail_textures(256)
    tex['guardrail.dds'], tex['guardrail_nm.dds'] = gr_d, gr_n
    mats['guardrail'] = MaterialDef(
        name='guardrail', shader='ksPerPixelNM',
        props={'ksAmbient': 0.28, 'ksDiffuse': 0.34, 'ksSpecular': 0.42, 'ksSpecularEXP': 72.0,
               'ksEmissive': 0.0, 'ksAlphaRef': 0.0},
        textures=(('txDiffuse', 0, 'guardrail.dds'), ('txNormal', 1, 'guardrail_nm.dds')),
    )

    # Architectural facades from real CC0 Plaster, Stone, Brick, Concrete & Roof scans.
    pl_c = _load_scan('Plaster', 'Color', 512) or _noise_tile('plaster', (224, 216, 202), 256, 10)
    pl_n, pl_r = _load_scan('Plaster', 'NormalDX', pl_c.size[0]), _load_scan('Plaster', 'Roughness', pl_c.size[0])
    st_c = _load_scan('Stone', 'Color', 512) or _noise_tile('stone', (168, 166, 160), 256, 14)
    st_n, st_r = _load_scan('Stone', 'NormalDX', st_c.size[0]), _load_scan('Stone', 'Roughness', st_c.size[0])
    br_c = _load_scan('Brick', 'Color', 512) or _noise_tile('brick', (168, 112, 86), 256, 14)
    br_n, br_r = _load_scan('Brick', 'NormalDX', br_c.size[0]), _load_scan('Brick', 'Roughness', br_c.size[0])
    rf_c = _load_scan('Roof', 'Color', 512) or _noise_tile('roof', (158, 84, 58), 256, 14)
    rf_n, rf_r = _load_scan('Roof', 'NormalDX', rf_c.size[0]), _load_scan('Roof', 'Roughness', rf_c.size[0])
    bk_c = _load_scan('Bark', 'Color', 256) or _noise_tile('bark', (92, 70, 50), 256, 14)
    bk_n, bk_r = _load_scan('Bark', 'NormalDX', 256), _load_scan('Bark', 'Roughness', 256)

    for key, tint, pc in (
        ('ACX_STUCCO_CREAM', (236, 228, 212), 0.12),
        ('ACX_STUCCO_WARM', (224, 198, 158), 0.12),
        ('ACX_STUCCO_TERRA', (208, 148, 112), 0.12),
    ):
        nm_mat(key, _tint(pl_c, tint, pc), pl_n, pl_r, amb=0.28, dif=0.35, spec=0.04, exp=12.0, strength=0.65)
    nm_mat('ACX_STONE', _tint(st_c, (176, 172, 162), 0.45), st_n, st_r, amb=0.27, dif=0.34, spec=0.05, exp=14.0)
    nm_mat('ACX_CONCRETE', _tint(con_c, (166, 168, 170), 0.35), con_n, con_r, amb=0.27, dif=0.33, spec=0.06, exp=16.0)
    nm_mat('ACX_BRICK_RED', _tint(br_c, (166, 98, 76), 0.45), br_n, br_r, amb=0.27, dif=0.34, spec=0.05, exp=14.0)
    nm_mat('ACX_BRICK_TAN', _tint(br_c, (188, 156, 118), 0.35), br_n, br_r, amb=0.28, dif=0.34, spec=0.05, exp=14.0)
    nm_mat('ACX_ROOF_TILE', _tint(rf_c, (164, 86, 60), 0.55), rf_n, rf_r, amb=0.26, dif=0.34, spec=0.06, exp=16.0)
    nm_mat('ACX_ROOF_SLATE', _tint(rf_c, (78, 84, 92), 0.20), rf_n, rf_r, amb=0.25, dif=0.32, spec=0.08, exp=22.0)
    nm_mat('ACX_ROOF_GRAVEL', _tint(con_c, (112, 112, 110), 0.30), con_n, con_r, amb=0.26, dif=0.31, spec=0.04, exp=12.0)
    nm_mat('ACX_TRUNK', _tint(bk_c, (96, 76, 56), 0.55), bk_n, bk_r, amb=0.24, dif=0.30, spec=0.03, exp=10.0)

    # Glass curtain-wall & residential windows.
    for key, curtain in (('ACX_GLASS', True), ('ACX_WIN_RES', False)):
        wd, wn = _window_textures(curtain, 512)
        tex[f'{key}.dds'], tex[f'{key}_nm.dds'] = wd, wn
        mats[key] = MaterialDef(
            name=key, shader='ksPerPixelNM',
            props={'ksAmbient': 0.28, 'ksDiffuse': 0.32, 'ksSpecular': 0.55 if curtain else 0.38,
                   'ksSpecularEXP': 96.0 if curtain else 64.0, 'ksEmissive': 0.0, 'ksAlphaRef': 0.0},
            textures=(('txDiffuse', 0, f'{key}.dds'), ('txNormal', 1, f'{key}_nm.dds')),
        )

    # Alpha-tested ksTree botanical foliage cards (with alpha-coverage-preserving mips).
    flat_mat('ACX_LEAF', _tree_leaf_texture(512), shader='ksTree', alpha_tested=True,
             amb=0.28, dif=0.34, spec=0.0, exp=10.0, alpha_ref=0.5)
    flat_mat('ACX_PINE', _tree_pine_texture(512), shader='ksTree', alpha_tested=True,
             amb=0.26, dif=0.32, spec=0.0, exp=10.0, alpha_ref=0.5)
    flat_mat('ACX_PALM', _tree_palm_texture(512), shader='ksTree', alpha_tested=True,
             amb=0.28, dif=0.36, spec=0.0, exp=10.0, alpha_ref=0.5)

    # Water (fallback ksPerPixelNM waves without CSP; CSP swaps to Material_Water via ext_config.ini).
    for key, base_rgb in (('ACX_SEA', (24, 86, 114)), ('ACX_RIVER', (44, 98, 102))):
        wy, wx = np.mgrid[0:256, 0:256].astype(np.float32) * (2 * math.pi / 256)
        h = (np.sin(wx * 5 + np.sin(wy * 3)) + 0.6 * np.cos(wy * 11 - wx * 4) + 0.3 * np.sin(wx * 19 + wy * 17))
        c = np.clip(np.asarray(base_rgb) + h[..., None] * 10.0, 0, 255).astype(np.uint8)
        gy, gx = np.gradient(h * 1.4)
        nz = np.sqrt(np.maximum(0.2, 1.0 - np.clip(gx * gx + gy * gy, 0, 0.8)))
        n_im = np.stack([(gx * 0.5 + 0.5) * 255, (gy * 0.5 + 0.5) * 255, (nz * 0.5 + 0.5) * 255], axis=-1).clip(0, 255).astype(np.uint8)
        nm_mat(key, Image.fromarray(c, 'RGB'), Image.fromarray(n_im, 'RGB'), None,
               amb=0.30, dif=0.34, spec=0.72, exp=110.0, gloss=220, strength=0.30)

    flat_mat('ACX_LAMP', dds_dxt(Image.new('RGB', (32, 32), (255, 236, 196)), 'DXT1'), amb=0.9, dif=0.9)
    flat_mat('ACX_SIGNAL', dds_dxt(Image.new('RGB', (32, 32), (62, 196, 112)), 'DXT1'), amb=0.85, dif=0.85)
    flat_mat('panelSTART', _panel_texture('START', False), amb=0.48, dif=0.48, spec=0.05)
    flat_mat('panelFINISH', _panel_texture('FINISH', True), amb=0.48, dif=0.48, spec=0.05)
    flat_mat('chevron_L', _chevron_texture(False), amb=0.52, dif=0.52, spec=0.10)
    flat_mat('chevron_R', _chevron_texture(True), amb=0.52, dif=0.52, spec=0.10)
    for d in (50, 100, 150, 200):
        flat_mat(f'brake_{d}', _brake_texture(d), amb=0.50, dif=0.50, spec=0.08)

    # Shared detail grains for ksMultilayer_fresnel_nm terrain (R=grass, G=forest, B=rock, A=gravel/sand).
    tex['detail_grass.dds'] = _detail_grain('Grass', (110, 130, 75), chroma=0.38, contrast=1.08)
    tex['detail_forest.dds'] = _detail_grain('Forest', (105, 96, 68), chroma=0.38, contrast=1.08)
    tex['detail_rock.dds'] = _detail_grain('Rock', (130, 128, 120), chroma=0.32, contrast=1.18)
    tex['detail_gravel.dds'] = _detail_grain('Gravel', (138, 134, 126), chroma=0.28, contrast=1.12)
    flat_nm = Image.new('RGBA', (64, 64), (128, 128, 255, 255))
    tex['flat_nm.dds'] = dds_dxt(flat_nm, 'DXT1')
    return mats, tex


def terrain_material(name: str, diff_dds: str, mask_dds: str) -> MaterialDef:
    """ksMultilayer_fresnel_nm material blending 4 CC0 detail textures over a macro/satellite map."""
    return MaterialDef(
        name=name,
        shader='ksMultilayer_fresnel_nm',
        props={
            'ksAmbient': 0.28, 'ksDiffuse': 0.30, 'ksSpecular': 0.0, 'ksSpecularEXP': 5.0,
            'ksEmissive': 0.0, 'ksAlphaRef': 0.0,
            'multR': 0.25, 'multG': 0.20, 'multB': 0.14, 'multA': 0.25,
            'magicMult': 1.0, 'fresnelC': 0.0, 'fresnelEXP': 2.0, 'fresnelMaxLevel': 0.0,
            'tarmacSpecularMultiplier': 0.0, 'detailNMMult': 0.0,
        },
        textures=(
            ('txDiffuse', 0, diff_dds),
            ('txMask', 1, mask_dds),
            ('txDetailR', 2, 'detail_grass.dds'),
            ('txDetailG', 3, 'detail_forest.dds'),
            ('txDetailB', 4, 'detail_rock.dds'),
            ('txDetailA', 5, 'detail_gravel.dds'),
            ('txDetailNM', 21, 'flat_nm.dds'),
        ),
    )
