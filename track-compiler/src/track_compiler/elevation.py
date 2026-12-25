"""Global high-resolution DEM elevation sampling via AWS Terrarium tiles + bridge/tunnel smoothing."""

from __future__ import annotations

import io
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter1d, median_filter
from scipy.signal import savgol_filter

TERRARIUM_URL = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"
USER_AGENT = "RealMapHardcoreSim/0.1 (terrarium-dem)"


def latlon_to_tile_float(lat: float, lon: float, zoom: int) -> tuple[float, float]:
    """Converts WGS84 (lat, lon) to continuous Web Mercator tile coordinates (tx, ty)."""
    lat_rad = math.radians(max(-85.0511, min(85.0511, lat)))
    n = 1 << zoom
    tx = (lon + 180.0) / 360.0 * n
    ty = (1.0 - math.asinh(math.tan(lat_rad)) / math.pi) * 0.5 * n
    return tx, ty


class TerrariumDEM:
    """Fetches, caches on disk, and bilinearly samples global AWS Terrarium DEM tiles."""

    def __init__(self, cache_dir: Path, zoom: int = 13) -> None:
        self.tile_dir = cache_dir / "dem" / str(zoom)
        self.tile_dir.mkdir(parents=True, exist_ok=True)
        self.zoom = zoom
        self._mem_cache: dict[tuple[int, int], np.ndarray] = {}

    def _load_or_fetch_tile(self, x: int, y: int) -> tuple[tuple[int, int], np.ndarray]:
        key = (x, y)
        if key in self._mem_cache:
            return key, self._mem_cache[key]

        tile_path = self.tile_dir / f"{x}_{y}.png"
        if tile_path.exists():
            img = Image.open(tile_path).convert("RGB")
        else:
            url = TERRARIUM_URL.format(z=self.zoom, x=x, y=y)
            with httpx.Client(timeout=15.0, headers={"User-Agent": USER_AGENT}) as client:
                resp = client.get(url)
                resp.raise_for_status()
                raw_bytes = resp.content
            tile_path.write_bytes(raw_bytes)
            img = Image.open(io.BytesIO(raw_bytes)).convert("RGB")

        arr = np.asarray(img, dtype=np.float64)
        # Terrarium encoding: height_m = (R * 256 + G + B / 256) - 32768
        heights = (arr[:, :, 0] * 256.0 + arr[:, :, 1] + arr[:, :, 2] / 256.0) - 32768.0
        self._mem_cache[key] = heights
        return key, heights

    def prefetch_for_points(self, lats: np.ndarray, lons: np.ndarray) -> None:
        """Concurrently downloads all unique DEM tiles covering the given arrays of lat/lon."""
        n = 1 << self.zoom
        lat_rad = np.radians(np.clip(lats, -85.0511, 85.0511))
        tx = np.floor((lons + 180.0) / 360.0 * n).astype(np.int64)
        ty = np.floor((1.0 - np.arcsinh(np.tan(lat_rad)) / math.pi) * 0.5 * n).astype(np.int64)
        needed = set(zip(tx.tolist(), ty.tolist()))
        missing = [k for k in needed if k not in self._mem_cache]
        if not missing:
            return

        with ThreadPoolExecutor(max_workers=8) as pool:
            for key, arr in pool.map(lambda xy: self._load_or_fetch_tile(xy[0], xy[1]), missing):
                self._mem_cache[key] = arr

    def sample_points(self, lats: np.ndarray, lons: np.ndarray) -> np.ndarray:
        """Bilinearly samples elevation (meters above sea level) for arrays of (lat, lon)."""
        lats_arr = np.asarray(lats, dtype=np.float64)
        lons_arr = np.asarray(lons, dtype=np.float64)
        self.prefetch_for_points(lats_arr, lons_arr)

        n = 1 << self.zoom
        lat_rad = np.radians(np.clip(lats_arr, -85.0511, 85.0511))
        fx = (lons_arr + 180.0) / 360.0 * n
        fy = (1.0 - np.arcsinh(np.tan(lat_rad)) / math.pi) * 0.5 * n

        tx = np.floor(fx).astype(np.int64)
        ty = np.floor(fy).astype(np.int64)
        # Pixel coordinates within 256x256 tile
        px = (fx - tx) * 255.0
        py = (fy - ty) * 255.0

        x0 = np.clip(np.floor(px).astype(np.int64), 0, 254)
        y0 = np.clip(np.floor(py).astype(np.int64), 0, 254)
        wx = px - x0
        wy = py - y0

        out = np.empty_like(lats_arr, dtype=np.float64)
        # Group by tile for fast vectorized lookup
        unique_tiles = set(zip(tx.tolist(), ty.tolist()))
        for tile_x, tile_y in unique_tiles:
            mask = (tx == tile_x) & (ty == tile_y)
            grid = self._mem_cache[(tile_x, tile_y)]
            ix0 = x0[mask]
            iy0 = y0[mask]
            w_x = wx[mask]
            w_y = wy[mask]
            h00 = grid[iy0, ix0]
            h10 = grid[iy0, ix0 + 1]
            h01 = grid[iy0 + 1, ix0]
            h11 = grid[iy0 + 1, ix0 + 1]
            out[mask] = (
                h00 * (1 - w_x) * (1 - w_y)
                + h10 * w_x * (1 - w_y)
                + h01 * (1 - w_x) * w_y
                + h11 * w_x * w_y
            )
        return out


def smooth_road_elevation(
    s_m: np.ndarray,
    raw_elev_m: np.ndarray,
    is_bridge: np.ndarray,
    is_tunnel: np.ndarray,
    sample_spacing_m: float = 2.0,
    road_class_code: np.ndarray | None = None,
) -> np.ndarray:
    """
    Produces a civil-engineering-accurate, grade-faithful road elevation profile:
    1. Linearly spans across OSM bridges (avoiding river/ravine DEM dips) and tunnels
       (avoiding mountain-peak DEM spikes).
    2. Strips single-pixel overpass / coastal-cliff / building DEM anomalies with a median
       spike filter so flat Interstates (I-5) and cliffside highways (PCH, Autopista 95D)
       never turn into fake rollercoasters.
    3. Applies road-class-aware vertical curve smoothing & civil-engineering grade caps
       (<= 6.8% on motorways/trunks, <= 9.5% on primary highways, <= 13.8% on mountain passes).
    """
    elev = raw_elev_m.astype(np.float64).copy()
    n = len(elev)
    if n < 5:
        return elev

    # 1. Span across bridges and tunnels linearly between their portal/abutment elevations
    span_mask = is_bridge | is_tunnel
    i = 0
    while i < n:
        if span_mask[i]:
            start = i
            while i < n and span_mask[i]:
                i += 1
            end = i - 1
            a = max(0, start - 1)
            b = min(n - 1, end + 1)
            if b > a:
                s0, s1 = s_m[a], s_m[b]
                h0, h1 = elev[a], elev[b]
                t = (s_m[a : b + 1] - s0) / max(1e-6, s1 - s0)
                elev[a : b + 1] = h0 + (h1 - h0) * t
        else:
            i += 1

    # 2. Median pre-filter removes narrow DEM cliff/overpass/building outliers without distorting true climbs
    med_size = max(5, int(round(36.0 / sample_spacing_m)) | 1)
    med_size = min(med_size, n if n % 2 == 1 else n - 1)
    if med_size >= 5:
        med_elev = median_filter(elev, size=med_size, mode="nearest")
        # Blend strongly toward median on highways/coastal roads; keep sharper detail on mountain hairpins
        if road_class_code is not None:
            med_w = np.where(road_class_code == 0, 0.90, np.where(road_class_code == 1, 0.72, 0.40))
            elev = elev * (1.0 - med_w) + med_elev * med_w
        else:
            elev = elev * 0.35 + med_elev * 0.65

    # 3. Zero-phase Savitzky-Golay filter removes 15-20 m DEM stair-stepping
    window = int(round(92.0 / sample_spacing_m))
    if window % 2 == 0:
        window += 1
    window = max(7, min(window, n if n % 2 == 1 else n - 1))
    if window >= 7:
        elev = savgol_filter(elev, window_length=window, polyorder=3)

    # 4. Road-class-aware civil-engineering grade caps & vertical curve smoothing
    if road_class_code is not None:
        max_grade_arr = np.where(
            road_class_code == 0,
            0.068,  # Motorway / trunk (Interstate, Autopista Cuota): <= 6.8%
            np.where(road_class_code == 1, 0.095, 0.138),  # Primary <= 9.5%, Alpine/local <= 13.8%
        )
    else:
        max_grade_arr = np.full(n, 0.135, dtype=np.float64)

    # Forward + backward symmetric grade-cap pass prevents directional elevation bias!
    fwd = elev.copy()
    for k in range(1, n):
        lim = max_grade_arr[k] * sample_spacing_m
        dy = fwd[k] - fwd[k - 1]
        if dy > lim:
            fwd[k] = fwd[k - 1] + lim
        elif dy < -lim:
            fwd[k] = fwd[k - 1] - lim

    bwd = elev.copy()
    for k in range(n - 2, -1, -1):
        lim = max_grade_arr[k] * sample_spacing_m
        dy = bwd[k] - bwd[k + 1]
        if dy > lim:
            bwd[k] = bwd[k + 1] + lim
        elif dy < -lim:
            bwd[k] = bwd[k + 1] - lim

    elev = 0.5 * (fwd + bwd)

    # Final non-negative Gaussian vertical curve smoothing (wider on fast highways, crisp on mountain passes)
    smooth_hw = gaussian_filter1d(elev, sigma=38.0 / sample_spacing_m, mode="nearest")
    smooth_pri = gaussian_filter1d(elev, sigma=22.0 / sample_spacing_m, mode="nearest")
    smooth_mtn = gaussian_filter1d(elev, sigma=12.0 / sample_spacing_m, mode="nearest")
    if road_class_code is not None:
        w_hw = gaussian_filter1d((road_class_code == 0).astype(np.float64), sigma=20.0 / sample_spacing_m)
        w_pri = gaussian_filter1d((road_class_code == 1).astype(np.float64), sigma=20.0 / sample_spacing_m)
        w_mtn = np.maximum(0.0, 1.0 - w_hw - w_pri)
        elev = smooth_hw * w_hw + smooth_pri * w_pri + smooth_mtn * w_mtn
    else:
        elev = smooth_mtn

    return elev
