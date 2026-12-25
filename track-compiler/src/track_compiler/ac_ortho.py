"""Optional open-license satellite orthophoto fetching for AC terrain macros.

Uses EOX Sentinel-2 cloudless 2016 (CC BY 4.0, https://s2maps.eu) only when the
caller explicitly opts in with `aerial=True`. Tiles are cached on disk under
`<base_dir>/cache/s2_2016/` to avoid repeated requests. Never scrapes Google,
Bing, Apple, or Street View.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import io
import math
from pathlib import Path
import urllib.request

import numpy as np
from PIL import Image

from .spline import enu_radii

S2_URL = 'https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless_3857/default/GoogleMapsCompatible/{z}/{y}/{x}.jpg'
S2_ATTRIBUTION = (
    'Satellite ground color: Sentinel-2 cloudless - https://s2maps.eu by EOX IT Services GmbH '
    '(Contains modified Copernicus Sentinel data 2016 & 2017), CC BY 4.0.'
)
_USER_AGENT = 'ApexEarth/1.0 (personal single-route track export)'
_MAX_TILES = 144


def _latlon_to_tile(lat: float, lon: float, z: int) -> tuple[float, float]:
    lat_r = math.radians(max(-85.0511, min(85.0511, lat)))
    n = float(1 << z)
    return (lon + 180.0) / 360.0 * n, (1.0 - math.asinh(math.tan(lat_r)) / math.pi) * 0.5 * n


class Sentinel2Provider:
    """Fetches and caches bounded Web Mercator Sentinel-2 cloudless 2016 tiles."""

    def __init__(self, cache_dir: Path, zoom: int = 13) -> None:
        self.zoom = zoom
        self.root = cache_dir / 's2_2016' / str(zoom)
        self.root.mkdir(parents=True, exist_ok=True)
        self._mem: dict[tuple[int, int], np.ndarray] = {}
        self.fetched_any = False

    def _tile(self, tx: int, ty: int) -> np.ndarray | None:
        key = (tx, ty)
        if key in self._mem:
            return self._mem[key]
        path = self.root / f'{ty}_{tx}.jpg'
        raw = None
        if path.is_file() and 100 < path.stat().st_size < 512_000:
            raw = path.read_bytes()
        else:
            url = S2_URL.format(z=self.zoom, y=ty, x=tx)
            try:
                req = urllib.request.Request(url, headers={'User-Agent': _USER_AGENT})
                with urllib.request.urlopen(req, timeout=10) as resp:
                    if resp.status == 200:
                        data = resp.read(512_001)
                        if 100 < len(data) <= 512_000 and data[:3] == b'\xff\xd8\xff':
                            raw = data
                            path.write_bytes(raw)
            except OSError:
                return None
        if raw is None:
            return None
        try:
            with Image.open(io.BytesIO(raw)) as im:
                arr = np.asarray(im.convert('RGB'), dtype=np.uint8)
        except OSError:
            return None
        if arr.shape != (256, 256, 3):
            return None
        self._mem[key] = arr
        self.fetched_any = True
        return arr

    def sample_patch(self, origin_lat: float, origin_lon: float,
                     x_min: float, x_max: float, z_min: float, z_max: float,
                     size: int = 512) -> np.ndarray | None:
        """Sample RGB uint8 (size, size, 3) with row 0 = z_min (north), col 0 = x_min (west)."""
        m_lon, m_lat = enu_radii(origin_lat)
        # Note: ENU z is south-positive, so z_min is north (max lat).
        lat_n = origin_lat - z_min / m_lat
        lat_s = origin_lat - z_max / m_lat
        lon_w = origin_lon + x_min / m_lon
        lon_e = origin_lon + x_max / m_lon
        tx0, ty0 = _latlon_to_tile(lat_n, lon_w, self.zoom)
        tx1, ty1 = _latlon_to_tile(lat_s, lon_e, self.zoom)
        ix0, ix1 = math.floor(min(tx0, tx1)), math.floor(max(tx0, tx1))
        iy0, iy1 = math.floor(min(ty0, ty1)), math.floor(max(ty0, ty1))
        nx, ny = ix1 - ix0 + 1, iy1 - iy0 + 1
        if nx * ny > _MAX_TILES:
            return None
        coords = [(ix, iy) for iy in range(iy0, iy1 + 1) for ix in range(ix0, ix1 + 1)]
        with ThreadPoolExecutor(max_workers=6) as pool:
            tiles = list(pool.map(lambda c: self._tile(*c), coords))
        if any(t is None for t in tiles):
            return None
        mosaic = np.empty((ny * 256, nx * 256, 3), dtype=np.uint8)
        for (ix, iy), arr in zip(coords, tiles):
            ry, rx = (iy - iy0) * 256, (ix - ix0) * 256
            mosaic[ry:ry + 256, rx:rx + 256] = arr
        # Map tile-grid pixel coordinates linearly in lat/lon -> Mercator.
        xs = np.linspace(tx0, tx1, size, dtype=np.float64) - ix0
        ys = np.linspace(ty0, ty1, size, dtype=np.float64) - iy0
        px = np.clip(xs * 256.0, 0.0, nx * 256 - 1.001)
        py = np.clip(ys * 256.0, 0.0, ny * 256 - 1.001)
        x0, y0 = px.astype(np.int32), py.astype(np.int32)
        fx, fy = (px - x0)[None, :, None], (py - y0)[:, None, None]
        c00 = mosaic[y0[:, None], x0[None, :]].astype(np.float32)
        c10 = mosaic[y0[:, None], x0[None, :] + 1].astype(np.float32)
        c01 = mosaic[y0[:, None] + 1, x0[None, :]].astype(np.float32)
        c11 = mosaic[y0[:, None] + 1, x0[None, :] + 1].astype(np.float32)
        out = (c00 * (1 - fx) + c10 * fx) * (1 - fy) + (c01 * (1 - fx) + c11 * fx) * fy
        return np.clip(out + 0.5, 0, 255).astype(np.uint8)
