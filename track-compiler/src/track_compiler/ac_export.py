"""One-way export of an original Apex stage into a single-car AC Practice track.

No game installation, downloaded cars, FBX or proprietary SDK is needed at build
time. Works fully offline by default (`aerial=False`); optional `--aerial` fetches
and caches EOX Sentinel-2 cloudless 2016 (CC BY 4.0) macro terrain color.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import re
import struct
import unicodedata
import zipfile

import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter
from scipy.spatial import cKDTree

from . import ac_kn5, ac_ortho, ac_road, ac_scenery, ac_textures, ac_ui
from .spline import SPLINE_STRIDE

# The 1WALL prefix is a solid, NOT a second driveable surface. Terrain, road
# markings, architecture, signs and trees are deliberately non-colliding.
SURFACES = b'''[SURFACE_0]
KEY=ROAD
FRICTION=0.99
DAMPING=0
WAV=
WAV_PITCH=0
FF_EFFECT=NULL
DIRT_ADDITIVE=0
IS_VALID_TRACK=1
BLACK_FLAG_TIME=0
SIN_HEIGHT=0
SIN_LENGTH=0
IS_PITLANE=0
VIBRATION_GAIN=0
VIBRATION_LENGTH=0
'''
_TERRAIN_TILE_M = 4000.0
_TERRAIN_PAD_M = 256.0
_TERRAIN_TEX = 512
_TERRAIN_GRID = 256


def ac_id(slug: str) -> str:
    if not isinstance(slug, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,79}', slug):
        raise ValueError('Invalid compiler stage ID')
    return 'apex_' + slug.replace('-', '_')


def _geom_name(g: ac_kn5.Geometry) -> str:
    return g.name if isinstance(g, ac_kn5.MeshSpec) else g[0]


def _geom_mat(g: ac_kn5.Geometry) -> str:
    return g.material if isinstance(g, ac_kn5.MeshSpec) else g[1]


def _ascii(text: str) -> str:
    clean = unicodedata.normalize('NFKD', text.replace('\u00a9', '(c)')).encode('ascii', 'ignore').decode('ascii')
    return ' '.join(clean.splitlines()).strip()


def _tile_tag(v: int) -> str:
    return f'p{v}' if v >= 0 else f'm{abs(v)}'


def _bytes(path: Path, limit: int) -> bytes:
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= limit:
        raise ValueError(f'Invalid or missing {path.name}')
    with path.open('rb') as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f'Oversized {path.name}')
    return data


def _load(folder: Path) -> tuple[dict, np.ndarray]:
    meta = json.loads(_bytes(folder / 'meta.json', 32 * 1024 * 1024))
    if not isinstance(meta, dict) or not isinstance(meta.get('name'), str):
        raise ValueError('Expected a named route')
    ac_id(meta.get('id'))
    raw = _bytes(folder / 'spline.bin', 125000 * SPLINE_STRIDE * 4)
    if len(raw) % (SPLINE_STRIDE * 4):
        raise ValueError('Incomplete road sample')
    a = np.frombuffer(raw, '<f4').reshape(-1, SPLINE_STRIDE)
    if (len(a) < 3 or len(a) != meta.get('sampleCount') or not np.isfinite(a).all()
            or a[0, 0] != 0 or a[-1, 0] < 240 or a[-1, 0] > 121000
            or abs(float(a[-1, 0]) - float(meta['lengthM'])) > 5 or np.any(np.diff(a[:, 0]) <= 0)
            or np.max(np.diff(a[:, 0])) > 4 or np.min(a[:, 16]) < 1.5 or np.max(a[:, 16]) > 25
            or np.min(a[:, 11]) < .65 or np.max(np.abs(a[:, 1:4])) > 150000):
        raise ValueError('Invalid, truncated or unsupported road geometry')
    basis = a[:, 4:13].reshape(-1, 3, 3)
    if np.max(np.abs(basis @ basis.transpose(0, 2, 1) - np.eye(3))) > .02:
        raise ValueError('Road frame is not orthonormal')
    return meta, a


def _world_macro_noise(wx: np.ndarray, wz: np.ndarray) -> np.ndarray:
    """Seamless multi-octave world-space variation so adjacent tiles never show borders."""
    n = np.zeros_like(wx, dtype=np.float32)
    for freq, amp, phase in (
        (0.0017, 0.42, 0.3),
        (0.0041, 0.28, 1.7),
        (0.0113, 0.18, 2.9),
        (0.0290, 0.12, 4.4),
    ):
        a = wx * freq + phase
        b = wz * (freq * 1.13) - phase * 0.7
        n += amp * (np.sin(a) * np.cos(b) + 0.5 * np.sin((a + b) * 0.79))
    return n


def _terrain(
    folder: Path,
    meta: dict,
    spline: np.ndarray,
    floor_y: float,
    ocean_y: float | None,
    *,
    aerial: bool = False,
    cache_dir: Path | None = None,
) -> tuple[list[ac_kn5.MeshSpec], dict[str, ac_kn5.MaterialDef], dict[str, bytes], bool]:
    """Build smooth 4 km ksMultilayer_fresnel_nm terrain tiles with macro/aerial color."""
    raw = _bytes(folder / 'terrain.bin', 96 * 1024 * 1024)
    if len(raw) < 16:
        raise ValueError('Truncated terrain header')
    tag, version, nv, ni = struct.unpack_from('<4sIII', raw)
    if (tag != b'RMTR' or version != 1 or nv < 3 or not ni or ni % 3
            or len(raw) != 16 + 36 * nv + 4 * ni):
        raise ValueError('Invalid terrain buffer')
    xyz, _, rgb = np.frombuffer(raw, '<f4', 9 * nv, 16).reshape(3, nv, 3)
    faces = np.frombuffer(raw, '<u4', ni, 16 + 36 * nv).reshape(-1, 3)
    if faces.max() >= nv or not np.isfinite(xyz).all() or not np.isfinite(rgb).all():
        raise ValueError('Invalid terrain indices or values')
    if float(xyz[:, 1].min()) < floor_y:
        xyz = xyz.copy()
        np.maximum(xyz[:, 1], floor_y, out=xyz[:, 1])

    # Assign each triangle to its centroid's 4 km tile; the 256 m apron keeps UVs in [0, 1].
    cx = xyz[faces, 0].mean(axis=1)
    cz = xyz[faces, 2].mean(axis=1)
    tx_arr = np.floor(cx / _TERRAIN_TILE_M).astype(np.int32)
    tz_arr = np.floor(cz / _TERRAIN_TILE_M).astype(np.int32)
    tile_keys = sorted(set(zip(tx_arr.tolist(), tz_arr.tolist())))

    terr_tree = cKDTree(xyz[:, [0, 2]].astype(np.float64))
    road_xz = spline[:, [1, 3]].astype(np.float64)
    road_hw = spline[:, 16].astype(np.float32) + 1.30
    road_tree = cKDTree(road_xz)
    k_nn = min(4, nv)

    provider = None
    origin_lat = meta.get('originLat')
    origin_lon = meta.get('originLon')
    if (aerial and isinstance(origin_lat, (int, float)) and isinstance(origin_lon, (int, float))
            and -85.0 <= origin_lat <= 85.0 and -180.0 <= origin_lon <= 180.0):
        base_cache = cache_dir if cache_dir is not None else folder.parents[1] / 'cache'
        provider = ac_ortho.Sentinel2Provider(base_cache, zoom=14)

    meshes: list[ac_kn5.MeshSpec] = []
    mats: dict[str, ac_kn5.MaterialDef] = {}
    texs: dict[str, bytes] = {}
    used_aerial = False

    def build_tile(tx: int, tz: int) -> tuple[ac_kn5.MeshSpec, ac_kn5.MaterialDef, str, bytes, str, bytes, bool]:
        nonlocal used_aerial
        sel = faces[(tx_arr == tx) & (tz_arr == tz)]
        used, inverse = np.unique(sel.ravel(), return_inverse=True)
        pts = xyz[used]
        x0 = tx * _TERRAIN_TILE_M - _TERRAIN_PAD_M
        x1 = (tx + 1) * _TERRAIN_TILE_M + _TERRAIN_PAD_M
        z0 = tz * _TERRAIN_TILE_M - _TERRAIN_PAD_M
        z1 = (tz + 1) * _TERRAIN_TILE_M + _TERRAIN_PAD_M
        span = x1 - x0
        step_m = span / _TERRAIN_GRID

        xs = np.linspace(x0 + 0.5 * step_m, x1 - 0.5 * step_m, _TERRAIN_GRID, dtype=np.float64)
        zs = np.linspace(z0 + 0.5 * step_m, z1 - 0.5 * step_m, _TERRAIN_GRID, dtype=np.float64)
        gx, gz = np.meshgrid(xs, zs)  # row 0 = z0 (north), col 0 = x0 (west)
        q = np.column_stack((gx.ravel(), gz.ravel()))

        # Smooth IDW rasterization of elevation & compiler biome color.
        dists, idxs = terr_tree.query(q, k=k_nn)
        if k_nn == 1:
            dists = dists[:, None]
            idxs = idxs[:, None]
        w = 1.0 / ((dists + 1.0) ** 2)
        w /= w.sum(axis=1, keepdims=True)
        gy = (w * xyz[idxs, 1]).sum(axis=1).reshape(_TERRAIN_GRID, _TERRAIN_GRID).astype(np.float32)
        grgb = (w[:, :, None] * rgb[idxs]).sum(axis=1).reshape(_TERRAIN_GRID, _TERRAIN_GRID, 3).astype(np.float32)
        gy = gaussian_filter(gy, sigma=1.1)
        for ch in range(3):
            grgb[..., ch] = gaussian_filter(grgb[..., ch], sigma=1.2)

        # Slope (rise/run) for realistic rock exposure on cliffs & road cuts.
        dy_z, dy_x = np.gradient(gy, step_m)
        slope = np.hypot(dy_x, dy_z)

        # Distance from road outer shoulder for a subtle gravel verge transition.
        rd, ri = road_tree.query(q, k=1)
        d_edge = (rd - road_hw[ri]).reshape(_TERRAIN_GRID, _TERRAIN_GRID).astype(np.float32)
        verge = np.clip(1.0 - d_edge / 18.0, 0.0, 1.0)

        # Seamless macro noise for organic variation across plains, slopes and ridges.
        noise = _world_macro_noise(gx.astype(np.float32), gz.astype(np.float32))

        # 4-channel blend mask: R=grass, G=forest, B=rock, A=gravel/sand/snow.
        r_c, g_c, b_c = grgb[..., 0], grgb[..., 1], grgb[..., 2]
        lum = 0.299 * r_c + 0.587 * g_c + 0.114 * b_c
        greenness = g_c - 0.5 * (r_c + b_c)
        warmth = r_c - b_c
        w_rock = np.clip((slope - 0.24) / 0.42, 0.0, 1.0) + np.clip(0.32 - greenness * 3.0, 0.0, 0.45) * np.clip(slope * 2.0, 0.0, 1.0)
        w_snow = np.clip((lum - 0.64) / 0.20, 0.0, 1.0)
        w_sand = np.clip((warmth - 0.12) / 0.16, 0.0, 1.0) * np.clip((lum - 0.34) / 0.20, 0.0, 1.0)
        if ocean_y is not None:
            w_sand = np.maximum(w_sand, np.clip(1.0 - (gy - ocean_y) / 6.0, 0.0, 0.85))
        w_forest = np.clip(greenness * 4.5, 0.0, 1.0) * np.clip((0.36 - lum) / 0.16, 0.0, 1.0) * (1.0 - w_rock * 0.7)
        w_grass = np.clip(greenness * 4.0 + 0.28 + noise * 0.15, 0.05, 1.0) * (1.0 - w_forest * 0.7) * (1.0 - w_rock * 0.85) * (1.0 - w_snow)
        w_gravel = np.clip(w_sand + w_snow * 0.9 + verge * 0.75 + np.clip(0.18 - np.abs(greenness) * 2.0, 0.0, 0.2), 0.02, 1.5)
        w_grass = gaussian_filter(w_grass, sigma=0.9)
        w_forest = gaussian_filter(w_forest, sigma=0.9)
        w_rock = gaussian_filter(w_rock, sigma=0.9)
        w_gravel = gaussian_filter(w_gravel, sigma=0.8)
        total = np.maximum(w_grass + w_forest + w_rock + w_gravel, 1e-5)
        mask_256 = np.stack((w_grass, w_forest, w_rock, w_gravel), axis=-1) / total[..., None]
        mask_im = Image.fromarray(np.clip(mask_256 * 255.0 + 0.5, 0, 255).astype(np.uint8), 'RGBA').resize(
            (_TERRAIN_TEX, _TERRAIN_TEX), Image.Resampling.BILINEAR)

        # Synthetic offline macro albedo (enhanced biome + slope rock + gravel verge + seamless noise).
        rock_col = np.array([0.46, 0.44, 0.41], dtype=np.float32)
        verge_col = np.array([0.52, 0.49, 0.43], dtype=np.float32)
        synth = grgb * (1.0 + noise[..., None] * 0.11)
        rock_mix = np.clip(w_rock * 0.55, 0.0, 0.65)[..., None] * (1.0 - w_snow[..., None])
        synth = synth * (1.0 - rock_mix) + rock_col * rock_mix
        verge_mix = (verge * 0.32)[..., None]
        synth = synth * (1.0 - verge_mix) + verge_col * verge_mix
        # Slight crevice contrast & lift so multiplying by GRAIN_MEAN (~0.82) keeps natural value.
        synth = np.clip(synth * 1.14, 0.03, 0.98)
        diff_im = Image.fromarray(np.clip(synth * 255.0 + 0.5, 0, 255).astype(np.uint8), 'RGB').resize(
            (_TERRAIN_TEX, _TERRAIN_TEX), Image.Resampling.BILINEAR)

        tile_aerial = False
        if provider is not None:
            patch = provider.sample_patch(float(origin_lat), float(origin_lon), x0, x1, z0, z1, size=_TERRAIN_TEX)
            if patch is not None:
                p = patch.astype(np.float32) / 255.0
                # Gentle shadow lift to offset GRAIN_MEAN (~0.88) without clipping alpine snow.
                p = np.clip((p ** 0.85) * 1.15, 0.03, 0.99)
                s_hi = np.asarray(diff_im, dtype=np.float32) / 255.0
                blended = p * 0.88 + s_hi * 0.12
                diff_im = Image.fromarray(np.clip(blended * 255.0 + 0.5, 0, 255).astype(np.uint8), 'RGB')
                tile_aerial = True

        tag_s = f'{_tile_tag(tx)}_{_tile_tag(tz)}'
        mat_name = f'terrain_{tag_s}'
        d_name = f'{mat_name}_d.dds'
        m_name = f'{mat_name}_m.dds'
        d_dds = ac_kn5.dds_dxt(diff_im, 'DXT1')
        m_dds = ac_kn5.dds_dxt(mask_im, 'DXT5')
        uv = np.column_stack((
            np.clip((pts[:, 0] - x0) / span, 0.001, 0.999),
            np.clip((pts[:, 2] - z0) / span, 0.001, 0.999),
        )).astype(np.float32)
        mesh = ac_kn5.MeshSpec(f'EARTH_{tag_s}', mat_name, pts, inverse.reshape(-1, 3), uv, cast_shadows=False)
        return mesh, ac_textures.terrain_material(mat_name, d_name, m_name), d_name, d_dds, m_name, m_dds, tile_aerial

    # Encode tiles concurrently when multiple tiles exist; cap workers to avoid oversubscription.
    with ThreadPoolExecutor(max_workers=min(4, max(1, len(tile_keys))), thread_name_prefix='apex-tile') as pool:
        results = list(pool.map(lambda k: build_tile(*k), tile_keys))
    for mesh, mat, d_name, d_dds, m_name, m_dds, tile_aerial in results:
        meshes.append(mesh)
        mats[mat.name] = mat
        texs[d_name] = d_dds
        texs[m_name] = m_dds
        used_aerial = used_aerial or tile_aerial
    return meshes, mats, texs, used_aerial


def _markers(a: np.ndarray, origin: np.ndarray) -> tuple[dict, list, dict]:
    limits = ac_road.road_limits(a)
    markers, boards, stations = {}, [], {}

    def add(name: str, index: int, shift: float, lift: float) -> None:
        row = a[index].astype(float)
        # AC local Z forward, Y up, X left. Translation is in the last row.
        matrix = np.eye(4)
        matrix[:3, :3] = [-row[7:10], row[10:13], row[4:7]]
        matrix[3, :3] = row[1:4] - origin + row[7:10] * shift + row[10:13] * lift
        markers[name] = matrix

    for label, station in [('AC_PIT_0', 8), ('AC_HOTLAP_START_0', 16), ('AC_START_0', 24)]:
        add(label, int(np.argmin(abs(a[:, 0] - station))), 0., .42)
    length = float(a[-1, 0])
    for key, station in [('START', 40.), ('FINISH', length - min(220., length * .1))]:
        i = int(np.argmin(abs(a[:, 0] - station)))
        row = a[i].astype(float)
        stations[key] = float(row[0])
        left, right = limits[i]
        add(f'AC_AB_{key}_L', i, -left - .35, 1.)
        add(f'AC_AB_{key}_R', i, right + .35, 1.)
        # A narrow line sits above the road but never adds a second collision plane.
        xyz, forward, across, up = row[1:4], row[4:7], row[7:10], row[10:13]
        front = np.array([[0, 1, 2], [0, 2, 3]], dtype=int)
        uv = np.array([[0., 1.], [1., 1.], [1., 0.], [0., 0.]])
        corners = np.array([xyz + across * r + forward * s + up * .018 for r, s in
                            [(-left, -.2), (right, -.2), (right, .2), (-left, .2)]])
        boards.append((key + '_LINE', 'white', corners, front, uv))
        # Visible boards on both verges. Omit tall placards in a covered bore.
        if int(row[18]) & 2:
            continue
        for side, offset in [('L', -left - .08), ('R', right + .08)]:
            center = xyz + across * offset + up * 2.2
            # across x up points back toward the driver.
            def plate(width, height, lift):
                return np.array([center + across * (x * width) + up * (y * height + lift)
                                 for x, y in [(-.5, -.5), (.5, -.5), (.5, .5), (-.5, .5)]])
            boards.append((key + side + '_BOARD', 'panel' + key, plate(2.9, .725, 0), front, uv))
            boards.append((key + side + '_POST', 'steel', plate(.10, 2.05, -1.38), front, uv))
    return markers, boards, stations


def _ext_config(
    meta: dict,
    terrain_mats: list[str],
    used_mats: set[str],
) -> bytes:
    """Optional Custom Shaders Patch config (ignored cleanly by stock Assetto Corsa)."""
    title = _ascii(meta.get('name', 'Apex Earth stage'))
    terr_csv = ', '.join(sorted(terrain_mats))
    lines = [
        '[ABOUT]',
        'AUTHOR = Apex Earth',
        'VERSION = 1.0',
        f'DESCRIPTION = {title}. OSM (ODbL) and Terrarium elevation.',
        '',
        '[INCLUDE]',
        'INCLUDE = common/conditions.ini',
        '',
        '[GRASS_FX]',
        f'GRASS_MATERIALS = {terr_csv}',
        'OCCLUDING_MESHES = 1ROAD_?, ACX_SIDE_?',
        'MASK_MAIN_THRESHOLD = 0.30',
        'MASK_RED_THRESHOLD = 0.22',
        'MASK_MIN_LUMINANCE = -1.0',
        'SHAPE_TIDY = 0.0',
        'SHAPE_CUT = 0.0',
        'SHAPE_WIDTH = 1.0',
        '',
        '[RAIN_FX]',
        'PUDDLES_MATERIALS = asphalt, shoulder',
        'SOAKING_MATERIALS = asphalt, shoulder, ACX_SIDE',
        'SMOOTH_MATERIALS = concrete, curb, guardrail',
        f'ROUGH_MATERIALS = {terr_csv}',
        'LINES_MATERIALS = white, yellow',
        '',
    ]
    water_mats = [m for m in ('ACX_SEA', 'ACX_RIVER') if m in used_mats]
    if water_mats:
        lines.extend([
            '[INCLUDE: common/materials_track.ini]',
            '',
            '[Material_Water]',
            f'Materials = {", ".join(water_mats)}',
            f'Type = {"SEA" if "ACX_SEA" in water_mats else "LAKE"}',
            'UseRecommendedTextures = 1',
            'UseRecommendedDetailTexture = 1',
            'UseNormalMapTwice = 1',
            '',
        ])
    adj = 0
    lser = 0
    if 'tunnel_light' in used_mats:
        lines.extend([
            f'[MATERIAL_ADJUSTMENT_{adj}]',
            'ACTIVE = 1',
            'DESCRIPTION = Tunnel crown luminaires',
            'MATERIALS = tunnel_light',
            'KEY_0 = ksEmissive',
            'VALUE_0 = 255, 232, 188, 1.4',
            '',
            f'[LIGHT_SERIES_{lser}]',
            'ACTIVE = 1',
            'DESCRIPTION = Tunnel crown illumination',
            'MATERIALS = tunnel_light',
            'OFFSET = 0, -0.2, 0',
            'DIRECTION = 0, -1, 0',
            'SPOT = 145',
            'SPOT_SHARPNESS = 0.35',
            'RANGE = 22',
            'RANGE_GRADIENT_OFFSET = 0.3',
            'FADE_AT = 450',
            'FADE_SMOOTH = 80',
            'CLUSTER_THRESHOLD = 4',
            'COLOR = 255, 224, 175, 0.09',
            '',
        ])
        adj += 1
        lser += 1
    if 'ACX_LAMP' in used_mats:
        lines.extend([
            f'[MATERIAL_ADJUSTMENT_{adj}]',
            'ACTIVE = 1',
            'DESCRIPTION = Street lamp glow at night',
            'MATERIALS = ACX_LAMP',
            'KEY_0 = ksEmissive',
            'VALUE_0 = 255, 190, 110, 0.9',
            'VALUE_0_OFF = 0, 0, 0',
            'CONDITION = NIGHT_SMOOTH',
            '',
            f'[LIGHT_SERIES_{lser}]',
            'ACTIVE = 1',
            'DESCRIPTION = Street lamp light pools',
            'MATERIALS = ACX_LAMP',
            'OFFSET = 0, -0.15, 0',
            'DIRECTION = 0, -1, 0',
            'SPOT = 150',
            'SPOT_SHARPNESS = 0.3',
            'RANGE = 30',
            'RANGE_GRADIENT_OFFSET = 0.3',
            'FADE_AT = 800',
            'FADE_SMOOTH = 100',
            'CLUSTER_THRESHOLD = 4',
            'COLOR = 255, 178, 92, 0.055',
            'COLOR_OFF = 0',
            'CONDITION = NIGHT_SMOOTH',
            '',
        ])
        adj += 1
        lser += 1
    if 'ACX_SIGNAL' in used_mats:
        lines.extend([
            f'[MATERIAL_ADJUSTMENT_{adj}]',
            'ACTIVE = 1',
            'DESCRIPTION = Traffic signal indicator',
            'MATERIALS = ACX_SIGNAL',
            'KEY_0 = ksEmissive',
            'VALUE_0 = 70, 220, 120, 0.8',
            '',
        ])
        adj += 1
    win_mats = [m for m in ('ACX_WIN_RES', 'ACX_GLASS') if m in used_mats]
    if win_mats:
        lines.extend([
            f'[MATERIAL_ADJUSTMENT_{adj}]',
            'ACTIVE = 1',
            'DESCRIPTION = Warm building windows after dusk',
            f'MATERIALS = {", ".join(win_mats)}',
            'KEY_0 = ksEmissive',
            'VALUE_0 = 255, 210, 145, 0.08',
            'VALUE_0_OFF = 0, 0, 0',
            'CONDITION = NIGHT_SMOOTH',
            '',
        ])
    return ('\n'.join(lines)).encode('utf-8')


def _notices(meta: dict, origin: np.ndarray, gates: dict, *, used_aerial: bool = False) -> bytes:
    aerial_line = (ac_ortho.S2_ATTRIBUTION + '\n') if used_aerial else ''
    return (
        f"Apex Earth | {meta['name']}\nOriginal Assetto Corsa (PC), Practice, one car.\n"
        f"Route: {meta['lengthM'] * .001:.3f} km. A-to-B gates at {gates['START']:.0f} m and {gates['FINISH']:.0f} m. "
        "Brake before the finish. The road ends after a short run-off. No AI line, traffic or multiplayer grid.\n"
        f"Origin: {meta['originLat']}, {meta['originLon']}. Subtracted XYZ metres (east, up, south): "
        + ', '.join(f'{x:.3f}' for x in origin) + '.\n'
        "The scenery, lane extents, barriers and banking are approximations. Never use this for navigation.\n"
        "Road and scenery data \u00a9 OpenStreetMap contributors, https://www.openstreetmap.org/copyright "
        "(ODbL 1.0, https://opendatacommons.org/licenses/odbl/1-0/). OpenFreeMap / VersaTiles.\n"
        "Elevation: AWS Terrain Tiles (Terrarium), https://registry.opendata.aws/terrain-tiles/ . "
        "Verify regional source licenses before redistribution.\n"
        f"{aerial_line}"
        "Surface art: procedural or derived from ambientCG CC0 1.0 scans (Asphalt020L, Concrete045, Grass004, "
        "Ground068, Rock051, Gravel021, Plaster003, Bricks076A, Bricks097, RoofingTiles012A, Bark014).\n"
        "Shaders: native ksPerPixel, ksPerPixelNM, ksTree and ksMultilayer_fresnel_nm; works without CSP. "
        "Optional extension/ext_config.ini enables GrassFX, Water, RainFX and lighting when CSP is installed.\n"
        "Independent community course; no Kunos vehicle files, Google/Street View imagery or third-party game assets included.\n"
    ).encode('utf-8')


def build_package(folder: Path, *, aerial: bool = False, cache_dir: Path | None = None) -> bytes:
    """Build only from a completed local stage; never auto-install from an HTTP request.

    Defaults to `aerial=False` (100% offline, deterministic). Pass `aerial=True` to
    blend cached EOX Sentinel-2 cloudless 2016 (CC BY 4.0) satellite ground color.
    """
    meta, a = _load(folder)
    name = ac_id(meta['id'])
    xyz = a[:, 1:4].astype(np.float64)
    origin = (xyz.min(0) + xyz.max(0)) * .5
    water = meta.get('water') if isinstance(meta.get('water'), dict) else {}
    raw_ocean_y = water.get('oceanLevelY') if water.get('hasOcean') else None
    ocean_y = float(raw_ocean_y) if isinstance(raw_ocean_y, (int, float)) else None
    floor_y = ocean_y - 25.0 if ocean_y is not None else float(xyz[:, 1].min()) - 1500.0
    sign_entries: list[tuple[str, str, str]] = []
    with ThreadPoolExecutor(max_workers=4, thread_name_prefix='apex-export') as workers:
        maps = workers.submit(ac_ui.ui_files, meta, a, name, origin)
        shared = workers.submit(ac_textures.build_shared_assets)
        earth = workers.submit(_terrain, folder, meta, a, floor_y, ocean_y, aerial=aerial, cache_dir=cache_dir)
        props = workers.submit(ac_scenery.scenery, meta, a, sign_entries)
        markers, boards, stations = _markers(a, origin)
        road_geom = ac_road.road_meshes(meta, a)
        terrain_geom, terrain_mats, terrain_texs, used_aerial = earth.result()
        scenery_geom = props.result()
        materials, textures = shared.result()
        files = maps.result()
    geometry = road_geom + boards + terrain_geom + scenery_geom
    materials.update(terrain_mats)
    textures.update(terrain_texs)
    used_mats = {_geom_mat(g) for g in geometry}
    if 'ACX_SIGNS' in used_mats:
        atlas_dds, _ = ac_textures.build_sign_atlas(sign_entries)
        textures['signs_atlas.dds'] = atlas_dds
        materials['ACX_SIGNS'] = ac_kn5.MaterialDef(
            name='ACX_SIGNS', shader='ksPerPixel',
            props={'ksAmbient': 0.50, 'ksDiffuse': 0.50, 'ksSpecular': 0.06,
                   'ksSpecularEXP': 18.0, 'ksEmissive': 0.0, 'ksAlphaRef': 0.0},
            textures=(('txDiffuse', 0, 'signs_atlas.dds'),),
        )
    files[name + '.kn5'] = ac_kn5.write_scene(geometry, markers, textures, origin, materials=materials)
    files['models.ini'] = f'[MODEL_0]\nFILE={name}.kn5\nPOSITION=0,0,0\nROTATION=0,0,0\n'.encode('ascii')
    files['data/surfaces.ini'] = SURFACES
    files['extension/ext_config.ini'] = _ext_config(meta, list(terrain_mats), used_mats)
    files['Apex-Earth.txt'] = _notices(meta, origin, stations, used_aerial=used_aerial)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        for item, data in sorted(files.items()):
            if not re.fullmatch(r'(?:data/|ui/|extension/)?[A-Za-z0-9_-]+[.](?:kn5|ini|json|png|txt)', item):
                raise ValueError(f'Unexpected track output name: {item}')
            info = zipfile.ZipInfo(f'content/tracks/{name}/{item}')
            info.create_system = 0
            info.external_attr = 0x20
            z.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=3)
    return buf.getvalue()
