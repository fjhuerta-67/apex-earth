"""Global real-world OSM scenery extractor via OpenFreeMap/VersaTiles MVT vector tiles.

Extracts recognizable real-world landmarks along any road corridor anywhere on Earth:
- Real homes, villas, alpine chalets, apartment blocks, commercial buildings & skyscrapers
- Real oceans/seas (with horizon-reaching coastline polygons & island cutouts), lakes, rivers
- Real landcover/landuse overlays (sandy beaches, urban neighborhoods, forests, farmland)
- Real town/neighborhood/mountain-pass signage & urban roadside streetlights
"""

from __future__ import annotations

import json
import math
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import mapbox_vector_tile
import numpy as np
from scipy.spatial import cKDTree
from shapely import Geometry, MultiPolygon, Polygon, STRtree, box, unary_union
from shapely.geometry import LineString, Point

from .elevation import TerrariumDEM
from .spline import CompiledSpline, FLAG_BRIDGE, FLAG_ONEWAY, FLAG_TUNNEL, enu_radii

OPENFREEMAP_TILEJSON = "https://tiles.openfreemap.org/planet"
VERSATILES_TILEJSON = "https://tiles.versatiles.org/tiles/osm/tiles.json"
USER_AGENT = "ApexEarth-RealMapSim/0.2 (+https://openstreetmap.org)"

_TILE_TEMPLATE_MEM: tuple[str, str] | None = None  # (template_url, schema: 'omt' | 'shortbread')

# Regional/archetype architectural palettes (crisp Gouraud/Lambert readable tones)
HOUSE_PALETTE_COASTAL = [
    "#f2eadf", "#e8d5bd", "#dce6ec", "#ebd9c5", "#e2dfd6", "#d8c4ae", "#f4efe6", "#d9e1df",
]
HOUSE_PALETTE_ALPINE = [
    "#efe7da", "#d7c4a8", "#e5d9c6", "#c6ad8f", "#f3efe8", "#dfd4c3", "#ceb89c", "#e8e2d8",
]
HOUSE_PALETTE_URBAN = [
    "#e5d8c5", "#d9c2a6", "#cfd4d8", "#dfc8b4", "#e8dfd2", "#c8b7a6", "#d5dadf", "#e0cbb5",
]
MIDRISE_PALETTE = [
    "#cfd4dc", "#c4beb5", "#b9c2cc", "#d3c6b8", "#b4bcc4", "#c8b8a8", "#bfc5cd", "#d0cdc6",
]
TOWER_PALETTE = [
    "#7ea1c4", "#6b8dad", "#8aa4bc", "#6f8299", "#819db8", "#7492ad", "#91a9bf", "#647a92",
]
WAREHOUSE_PALETTE = [
    "#a4abb3", "#98a0a8", "#b0b4b8", "#8f98a2", "#aab0b6", "#9da3aa",
]

NAMED_OSM_COLORS: dict[str, str] = {
    "white": "#f1f0ec",
    "beige": "#e4d5be",
    "cream": "#f0e6d2",
    "yellow": "#e8cf86",
    "orange": "#d9925b",
    "red": "#bf6154",
    "brown": "#9e7b60",
    "grey": "#adb4bc",
    "gray": "#adb4bc",
    "lightgrey": "#cfd4da",
    "lightgray": "#cfd4da",
    "darkgrey": "#7b838d",
    "blue": "#7c9ebd",
    "green": "#89a38c",
    "pink": "#dfb5ae",
    "tan": "#d6be9c",
    "terracotta": "#c97a5b",
}


@dataclass
class CompiledScenery:
    """Extracted real-world buildings, water/ocean meshes, signs, streetlights, cross-roads & landmarks."""

    buildings: list[dict[str, Any]] = field(default_factory=list)
    poly_buildings: list[dict[str, Any]] = field(default_factory=list)
    landmarks: list[dict[str, Any]] = field(default_factory=list)
    cross_roads: list[dict[str, Any]] = field(default_factory=list)
    intersections: list[dict[str, Any]] = field(default_factory=list)
    water: dict[str, Any] = field(
        default_factory=lambda: {
            "hasOcean": False,
            "oceanLevelY": 0.0,
            "oceanPolys": [],
            "inlandPolys": [],
        }
    )
    place_signs: list[dict[str, Any]] = field(default_factory=list)
    street_lights: list[dict[str, Any]] = field(default_factory=list)
    # Shapely overlays in ENU (x, z) used by terrain.py to depress water, paint beaches/urban & filter trees
    ocean_geoms: list[Polygon] = field(default_factory=list)
    inland_water_entries: list[tuple[Polygon, float]] = field(default_factory=list)
    sand_geoms: list[Polygon] = field(default_factory=list)
    urban_geoms: list[Polygon] = field(default_factory=list)
    wood_geoms: list[Polygon] = field(default_factory=list)
    farmland_geoms: list[Polygon] = field(default_factory=list)
    building_centers: np.ndarray = field(default_factory=lambda: np.empty((0, 2), dtype=np.float64))
    ocean_level_y: float = 0.0
    has_ocean: bool = False


def _latlon_to_tile(lat: float, lon: float, z: int) -> tuple[int, int]:
    n = 1 << z
    tx = int((lon + 180.0) / 360.0 * n)
    lat_c = max(-85.0511, min(85.0511, lat))
    lat_r = math.radians(lat_c)
    ty = int((1.0 - math.asinh(math.tan(lat_r)) / math.pi) / 2.0 * n)
    return max(0, min(n - 1, tx)), max(0, min(n - 1, ty))


def _resolve_tile_template(cache_dir: Path) -> tuple[str, str]:
    """Resolves the live OpenFreeMap planet MVT URL template (with 24h disk cache & VersaTiles fallback)."""
    global _TILE_TEMPLATE_MEM
    if _TILE_TEMPLATE_MEM is not None:
        return _TILE_TEMPLATE_MEM

    meta_cache = cache_dir / "mvt" / "tilejson_cache.json"
    meta_cache.parent.mkdir(parents=True, exist_ok=True)
    if meta_cache.is_file():
        try:
            age_s = time.time() - meta_cache.stat().st_mtime
            if age_s < 86400:
                cached = json.loads(meta_cache.read_text(encoding="utf-8"))
                if cached.get("template") and cached.get("schema"):
                    _TILE_TEMPLATE_MEM = (str(cached["template"]), str(cached["schema"]))
                    return _TILE_TEMPLATE_MEM
        except Exception:
            pass

    with httpx.Client(timeout=8.0, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as client:
        for url, schema in ((OPENFREEMAP_TILEJSON, "omt"), (VERSATILES_TILEJSON, "shortbread")):
            try:
                r = client.get(url)
                if r.status_code == 200:
                    tj = r.json()
                    tiles = tj.get("tiles") or []
                    if tiles:
                        tmpl = str(tiles[0])
                        _TILE_TEMPLATE_MEM = (tmpl, schema)
                        meta_cache.write_text(
                            json.dumps({"template": tmpl, "schema": schema}),
                            encoding="utf-8",
                        )
                        return _TILE_TEMPLATE_MEM
            except Exception:
                continue

    raise RuntimeError("Could not reach OpenFreeMap or VersaTiles vector tile metadata.")


def _fetch_mvt_tile(
    z: int,
    tx: int,
    ty: int,
    template: str,
    cache_dir: Path,
) -> dict[str, Any] | None:
    """Fetches (with persistent disk cache) and decodes a single MVT .pbf tile with y_coord_down=True."""
    tile_path = cache_dir / "mvt" / f"z{z}" / f"{tx}_{ty}.pbf"
    raw: bytes | None = None
    if tile_path.is_file() and tile_path.stat().st_size > 0:
        raw = tile_path.read_bytes()
    else:
        url = template.format(z=z, x=tx, y=ty)
        try:
            with httpx.Client(timeout=8.0, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as client:
                resp = client.get(url)
                if resp.status_code == 200 and len(resp.content) > 0:
                    raw = resp.content
                    tile_path.parent.mkdir(parents=True, exist_ok=True)
                    tile_path.write_bytes(raw)
                elif resp.status_code in (204, 404):
                    return {}
        except Exception:
            return None

    if not raw:
        return {}
    try:
        # Verified: y_coord_down=True puts px=(0,0) at NW tile corner and +Y southward!
        return mapbox_vector_tile.decode(raw, default_options={"y_coord_down": True})
    except Exception:
        return None


def _ring_to_enu(
    ring: list[list[float]] | list[tuple[float, float]],
    tx: int,
    ty: int,
    z: int,
    extent: float,
    origin_lat: float,
    origin_lon: float,
    m_per_lon: float,
    m_per_lat: float,
) -> np.ndarray:
    """Vectorized conversion of MVT tile pixel ring [(px, py), ...] -> ENU (x, z) float64 array."""
    arr = np.asarray(ring, dtype=np.float64)
    # This converter serves polygons and road / water lines. Callers check ring length.
    if arr.ndim != 2 or arr.shape[0] < 2:
        return np.empty((0, 2), dtype=np.float64)
    n = float(1 << z)
    inv_ext = 1.0 / extent
    lons = (tx + arr[:, 0] * inv_ext) / n * 360.0 - 180.0
    yf = (ty + arr[:, 1] * inv_ext) / n
    lats = np.degrees(np.arctan(np.sinh(np.pi * (1.0 - 2.0 * yf))))
    xs = (lons - origin_lon) * m_per_lon
    zs = -(lats - origin_lat) * m_per_lat
    return np.column_stack([xs, zs])


def _point_to_enu(
    px: float,
    py: float,
    tx: int,
    ty: int,
    z: int,
    extent: float,
    origin_lat: float,
    origin_lon: float,
    m_per_lon: float,
    m_per_lat: float,
) -> tuple[float, float]:
    n = float(1 << z)
    lon = (tx + px / extent) / n * 360.0 - 180.0
    lat = math.degrees(math.atan(math.sinh(math.pi * (1.0 - 2.0 * (ty + py / extent) / n))))
    return (lon - origin_lon) * m_per_lon, -(lat - origin_lat) * m_per_lat


def _iter_polygons(geom: dict[str, Any]) -> list[list[list[list[float]]]]:
    """Normalizes Polygon or MultiPolygon GeoJSON-like dict into a list of polygon ring lists."""
    gtype = geom.get("type")
    coords = geom.get("coordinates")
    if not coords:
        return []
    if gtype == "Polygon":
        return [coords]
    if gtype == "MultiPolygon":
        return coords
    return []


def _coords_to_shapely_poly(
    rings_px: list[list[list[float]]],
    tx: int,
    ty: int,
    z: int,
    extent: float,
    origin_lat: float,
    origin_lon: float,
    m_per_lon: float,
    m_per_lat: float,
) -> Polygon | None:
    if not rings_px:
        return None
    outer = _ring_to_enu(rings_px[0], tx, ty, z, extent, origin_lat, origin_lon, m_per_lon, m_per_lat)
    if len(outer) < 3:
        return None
    holes = []
    for h_ring in rings_px[1:]:
        h_enu = _ring_to_enu(h_ring, tx, ty, z, extent, origin_lat, origin_lon, m_per_lon, m_per_lat)
        if len(h_enu) >= 3:
            holes.append(h_enu)
    try:
        poly = Polygon(outer, holes if holes else None)
        if not poly.is_valid:
            poly = poly.buffer(0)
        if isinstance(poly, MultiPolygon):
            poly = max(poly.geoms, key=lambda g: g.area, default=None)
        if poly is None or poly.is_empty or poly.area < 4.0:
            return None
        return poly
    except Exception:
        return None


def _normalize_osm_color(raw: Any) -> str | None:
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip().lower()
    if s in NAMED_OSM_COLORS:
        return NAMED_OSM_COLORS[s]
    if len(s) == 7 and s.startswith("#") and all(ch in "0123456789abcdef" for ch in s[1:]):
        return s
    return None


def _poly_to_json_rings(poly: Polygon, simplify_tol: float = 7.0) -> dict[str, Any] | None:
    """Converts a Shapely Polygon into compact rounded JSON outer ring + optional island holes."""
    simp = poly.simplify(simplify_tol, preserve_topology=True)
    if simp.is_empty:
        return None
    if isinstance(simp, MultiPolygon):
        simp = max(simp.geoms, key=lambda g: g.area)
    if not isinstance(simp, Polygon) or simp.area < 180.0:
        return None
    ext = [[round(float(x), 1), round(float(z), 1)] for x, z in list(simp.exterior.coords)[:-1]]
    if len(ext) < 3:
        return None
    holes: list[list[list[float]]] = []
    for interior in simp.interiors:
        h_pts = [[round(float(x), 1), round(float(z), 1)] for x, z in list(interior.coords)[:-1]]
        if len(h_pts) >= 3:
            holes.append(h_pts)
    return {"outer": ext, "holes": holes}


def _collect_corridor_tiles(
    spline: CompiledSpline,
    z: int,
    pad_m: float,
    m_per_lon: float,
    m_per_lat: float,
) -> list[tuple[int, int]]:
    """Finds all MVT tiles at zoom `z` covering the road corridor + `pad_m` buffer."""
    tiles: set[tuple[int, int]] = set()
    # Sample every ~150 m along spline + bounding corners of each buffer square
    step = max(1, int(150.0 / max(0.5, spline.sample_spacing_m)))
    idxs = np.arange(0, len(spline.x), step)
    if idxs[-1] != len(spline.x) - 1:
        idxs = np.append(idxs, len(spline.x) - 1)

    d_lat = pad_m / m_per_lat
    d_lon = pad_m / m_per_lon
    for i in idxs:
        lat = float(spline.lats[i])
        lon = float(spline.lons[i])
        tx0, ty0 = _latlon_to_tile(lat + d_lat, lon - d_lon, z)
        tx1, ty1 = _latlon_to_tile(lat - d_lat, lon + d_lon, z)
        for tx in range(min(tx0, tx1), max(tx0, tx1) + 1):
            for ty in range(min(ty0, ty1), max(ty0, ty1) + 1):
                tiles.add((tx, ty))
    return sorted(tiles)


def _explode_polygons(geom: Geometry | None) -> list[Polygon]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom]
    if isinstance(geom, MultiPolygon):
        return [g for g in geom.geoms if isinstance(g, Polygon) and not g.is_empty]
    geoms = getattr(geom, "geoms", None)
    if geoms is not None:
        out: list[Polygon] = []
        for g in geoms:
            out.extend(_explode_polygons(g))
        return out
    return []


def _landmark_style(cls: str, sub: str, name: str) -> tuple[str, int, float] | None:
    """Use feature tags first. A hotel or bus stop near a castle is not a castle."""
    label = name.casefold()
    ride = cls in ('attraction', 'amusement_ride')
    if sub == 'ferris_wheel' or (ride and any(s in label for s in ('ferris wheel', 'pal-a-round', 'wonder wheel'))):
        return 'ferris_wheel', 110, 1.2
    if sub == 'roller_coaster' or (ride and any(s in label for s in ('coaster', 'matterhorn bobsleds', 'space mountain', 'thunder mountain railroad'))):
        return 'coaster', 105, 1.15
    if (cls == 'castle' and sub != 'ruins') or (ride and label.endswith(' castle')):
        return 'castle', 102, 1.15
    if cls == 'stadium' or sub == 'stadium':
        return 'stadium', 99, 1.1
    if sub in ('marina', 'yacht_club') or cls == 'marina':
        return 'marina', 95, 1.0
    if cls == 'lighthouse' or sub == 'lighthouse' or (ride and label.endswith(' lighthouse')):
        return 'lighthouse', 92, 1.0
    if cls == 'place_of_worship' and sub in ('christian', 'church', 'cathedral') and name:
        return 'church', 62, 1.0
    if cls == 'monument' or (ride and any(k in label for k in ('casino', 'opera house', 'monument', 'palace'))):
        return 'monument', 74, 1.0
    return None


def extract_corridor_scenery(
    spline: CompiledSpline,
    dem: TerrariumDEM,
    cache_dir: Path,
) -> CompiledScenery:
    """
    Fetches global OpenFreeMap MVT vector tiles along the road corridor and extracts:
    - Real buildings & homes with exact footprints, orientations, heights, & archetypes
    - Real oceans/seas (extended to horizon via z=12 tiles!) & inland lakes/rivers
    - Real beaches, urban zones, forests, farmland for terrain coloring & tree filtering
    - Real town/neighborhood/peak highway signs & urban roadside streetlights
    """
    result = CompiledScenery()
    m_per_lon, m_per_lat = enu_radii(spline.origin_lat)
    origin_lat = spline.origin_lat
    origin_lon = spline.origin_lon

    try:
        template, schema = _resolve_tile_template(cache_dir)
    except Exception:
        return result

    # 1. Fetch z=14 tiles covering the road corridor + 340 m buffer concurrently
    z14_tiles = _collect_corridor_tiles(spline, z=14, pad_m=340.0, m_per_lon=m_per_lon, m_per_lat=m_per_lat)
    # Hard safety cap for extreme cross-country routes
    if len(z14_tiles) > 64:
        z14_tiles = z14_tiles[:64]

    decoded_z14: list[tuple[int, int, dict[str, Any]]] = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = [
            (tx, ty, pool.submit(_fetch_mvt_tile, 14, tx, ty, template, cache_dir))
            for tx, ty in z14_tiles
        ]
        for tx, ty, fut in futs:
            data = fut.result()
            if data:
                decoded_z14.append((tx, ty, data))

    if not decoded_z14:
        return result

    # Road spatial index & corridor clipping box
    road_xz = np.column_stack([spline.x, spline.z])
    road_tree = cKDTree(road_xz)
    is_tunnel = (spline.flags & FLAG_TUNNEL) != 0
    is_bridge = (spline.flags & FLAG_BRIDGE) != 0
    is_oneway = (spline.flags & FLAG_ONEWAY) != 0
    lanes_arr = (spline.flags >> 8) & 0xF

    min_rx, max_rx = float(np.min(spline.x)), float(np.max(spline.x))
    min_rz, max_rz = float(np.min(spline.z)), float(np.max(spline.z))
    corridor_box = box(min_rx - 440.0, min_rz - 440.0, max_rx + 440.0, max_rz + 440.0)

    # 2. Extract landuse, landcover, water, places, and raw building candidates
    ocean_raw: list[Polygon] = []
    inland_lake_raw: list[Polygon] = []
    inland_river_raw: list[Polygon] = []
    sand_raw: list[Polygon] = []
    urban_res_raw: list[Polygon] = []
    urban_comm_raw: list[Polygon] = []
    urban_ind_raw: list[Polygon] = []
    wood_raw: list[Polygon] = []
    farm_raw: list[Polygon] = []
    raw_places: list[dict[str, Any]] = []
    raw_landmarks: list[dict[str, Any]] = []
    raw_cross_lines: list[tuple[np.ndarray, str]] = []
    raw_bldg_polys: list[tuple[Polygon, float, str | None]] = []

    for tx, ty, tile in decoded_z14:
        # --- Landuse ---
        lu_layer = tile.get("landuse") or tile.get("land") or {}
        lu_ext = float(lu_layer.get("extent", 4096))
        for feat in lu_layer.get("features", []):
            props = feat.get("properties") or {}
            cls = str(props.get("class") or props.get("kind") or "").lower()
            if cls not in (
                "residential", "neighbourhood", "suburb", "commercial", "retail",
                "industrial", "railway", "hospital", "school", "university", "college",
                "farmland", "orchard", "vineyard", "sand", "beach", "wood", "forest",
                "theme_park", "stadium",
            ):
                continue
            for rings_px in _iter_polygons(feat.get("geometry") or {}):
                poly = _coords_to_shapely_poly(
                    rings_px, tx, ty, 14, lu_ext, origin_lat, origin_lon, m_per_lon, m_per_lat
                )
                if poly is None or not poly.intersects(corridor_box):
                    continue
                if cls == "theme_park":
                    # Only mapped attractions inside the park get landmark geometry.
                    urban_comm_raw.append(poly)
                elif cls == "stadium":
                    c_st = poly.centroid
                    raw_landmarks.append({
                        "kind": "stadium",
                        "name": str(props.get("name:en") or props.get("name") or "Stadium"),
                        "x": float(c_st.x),
                        "z": float(c_st.y),
                        "scale": float(np.clip(math.sqrt(poly.area) / 95.0, 0.8, 1.8)),
                        "prio": 98,
                    })
                    urban_comm_raw.append(poly)
                elif cls in ("residential", "neighbourhood", "suburb"):
                    urban_res_raw.append(poly)
                elif cls in ("commercial", "retail", "hospital", "school", "university", "college"):
                    urban_comm_raw.append(poly)
                elif cls in ("industrial", "railway"):
                    urban_ind_raw.append(poly)
                elif cls in ("farmland", "orchard", "vineyard"):
                    farm_raw.append(poly)
                elif cls in ("sand", "beach"):
                    sand_raw.append(poly)
                elif cls in ("wood", "forest"):
                    wood_raw.append(poly)

        # --- Landcover ---
        lc_layer = tile.get("landcover") or {}
        lc_ext = float(lc_layer.get("extent", 4096))
        for feat in lc_layer.get("features", []):
            props = feat.get("properties") or {}
            cls = str(props.get("class") or "").lower()
            if cls not in ("wood", "sand", "farmland"):
                continue
            for rings_px in _iter_polygons(feat.get("geometry") or {}):
                poly = _coords_to_shapely_poly(
                    rings_px, tx, ty, 14, lc_ext, origin_lat, origin_lon, m_per_lon, m_per_lat
                )
                if poly is None or not poly.intersects(corridor_box):
                    continue
                if cls == "wood":
                    wood_raw.append(poly)
                elif cls == "sand":
                    sand_raw.append(poly)
                elif cls == "farmland":
                    farm_raw.append(poly)

        # --- Water (ocean / lake / river / reservoir) ---
        wat_layer = tile.get("water") or tile.get("water_polygons") or {}
        wat_ext = float(wat_layer.get("extent", 4096))
        for feat in wat_layer.get("features", []):
            props = feat.get("properties") or {}
            cls = str(props.get("class") or props.get("kind") or "lake").lower()
            if cls == "swimming_pool":
                continue
            for rings_px in _iter_polygons(feat.get("geometry") or {}):
                poly = _coords_to_shapely_poly(
                    rings_px, tx, ty, 14, wat_ext, origin_lat, origin_lon, m_per_lon, m_per_lat
                )
                if poly is None:
                    continue
                if cls in ("ocean", "sea"):
                    ocean_raw.append(poly)
                elif cls in ("river", "canal", "stream"):
                    if poly.intersects(corridor_box):
                        inland_river_raw.append(poly)
                else:
                    if poly.intersects(corridor_box) and poly.area >= 350.0:
                        inland_lake_raw.append(poly)

        # --- Linear Waterways (mountain rivers/canals without wide polygon) ---
        ww_layer = tile.get("waterway") or tile.get("water_lines") or {}
        ww_ext = float(ww_layer.get("extent", 4096))
        for feat in ww_layer.get("features", []):
            props = feat.get("properties") or {}
            cls = str(props.get("class") or props.get("kind") or "").lower()
            if cls not in ("river", "canal"):
                continue
            geom = feat.get("geometry") or {}
            gtype = geom.get("type")
            lines = [geom["coordinates"]] if gtype == "LineString" else (geom.get("coordinates") if gtype == "MultiLineString" else [])
            for ln in lines:
                pts = _ring_to_enu(ln, tx, ty, 14, ww_ext, origin_lat, origin_lon, m_per_lon, m_per_lat)
                if len(pts) >= 2:
                    ls = LineString(pts)
                    if ls.intersects(corridor_box):
                        buf = ls.buffer(7.5, cap_style="flat")
                        inland_river_raw.extend(_explode_polygons(buf))

        # --- Places & Mountain Peaks (for real road signage!) ---
        for layer_name, is_peak in (("place", False), ("place_labels", False), ("mountain_peak", True)):
            pl_layer = tile.get(layer_name) or {}
            pl_ext = float(pl_layer.get("extent", 4096))
            for feat in pl_layer.get("features", []):
                props = feat.get("properties") or {}
                nm = props.get("name:en") or props.get("name:latin") or props.get("name")
                if not nm or not isinstance(nm, str):
                    continue
                nm = nm.strip()
                if len(nm) < 2 or len(nm) > 32:
                    continue
                cls = str(props.get("class") or props.get("kind") or ("peak" if is_peak else "")).lower()
                if not is_peak and cls not in ("city", "town", "village", "suburb", "neighbourhood", "hamlet", "quarter"):
                    continue
                geom = feat.get("geometry") or {}
                if geom.get("type") != "Point":
                    continue
                px, py = geom["coordinates"][0], geom["coordinates"][1]
                ex, ez = _point_to_enu(px, py, tx, ty, 14, pl_ext, origin_lat, origin_lon, m_per_lon, m_per_lat)
                raw_places.append({
                    "name": nm,
                    "cls": "peak" if is_peak else cls,
                    "ele": props.get("ele"),
                    "x": ex,
                    "z": ez,
                })

        # --- Real-World POI Landmarks (Theme Parks, Stadiums, Marinas, Castles, Churches, Lighthouses) ---
        poi_layer = tile.get("poi") or {}
        poi_ext = float(poi_layer.get("extent", 4096))
        for feat in poi_layer.get("features", []):
            geom = feat.get("geometry") or {}
            if geom.get("type") != "Point":
                continue
            props = feat.get("properties") or {}
            cls = str(props.get("class") or "").lower()
            sub = str(props.get("subclass") or "").lower()
            nm = str(props.get("name:en") or props.get("name:latin") or props.get("name") or "").strip()
            style = _landmark_style(cls, sub, nm)
            if style is not None:
                lm_kind, lm_prio, lm_scale = style
                px, py = geom["coordinates"][0], geom["coordinates"][1]
                ex, ez = _point_to_enu(px, py, tx, ty, 14, poi_ext, origin_lat, origin_lon, m_per_lon, m_per_lat)
                if min_rx - 520.0 <= ex <= max_rx + 520.0 and min_rz - 520.0 <= ez <= max_rz + 520.0:
                    raw_landmarks.append({
                        "kind": lm_kind,
                        "name": nm[:34] if nm else lm_kind.replace("_", " ").title(),
                        "x": ex,
                        "z": ez,
                        "scale": lm_scale,
                        "prio": lm_prio,
                    })

        # --- Aeroway (Airports / Helipads) ---
        aero_layer = tile.get("aeroway") or {}
        aero_ext = float(aero_layer.get("extent", 4096))
        for feat in aero_layer.get("features", []):
            props = feat.get("properties") or {}
            cls = str(props.get("class") or "").lower()
            if cls not in ("aerodrome", "control_tower"):
                continue
            geom = feat.get("geometry") or {}
            gtype = geom.get("type")
            ex, ez = None, None
            if gtype == "Point":
                ex, ez = _point_to_enu(
                    geom["coordinates"][0], geom["coordinates"][1],
                    tx, ty, 14, aero_ext, origin_lat, origin_lon, m_per_lon, m_per_lat,
                )
            elif gtype in ("Polygon", "MultiPolygon"):
                polys_a = _iter_polygons(geom)
                if polys_a:
                    pa = _coords_to_shapely_poly(
                        polys_a[0], tx, ty, 14, aero_ext, origin_lat, origin_lon, m_per_lon, m_per_lat
                    )
                    if pa is not None:
                        ex, ez = float(pa.centroid.x), float(pa.centroid.y)
            if ex is not None and ez is not None:
                if min_rx - 450.0 <= ex <= max_rx + 450.0 and min_rz - 450.0 <= ez <= max_rz + 450.0:
                    raw_landmarks.append({
                        "kind": "airport",
                        "name": str(props.get("name") or "Airfield")[:32],
                        "x": ex,
                        "z": ez,
                        "scale": 1.25,
                        "prio": 72,
                    })

        # --- Intersecting Cross-Streets & Freeway Ramps ---
        tr_layer = tile.get("transportation") or {}
        tr_ext = float(tr_layer.get("extent", 4096))
        for feat in tr_layer.get("features", []):
            props = feat.get("properties") or {}
            cls = str(props.get("class") or "").lower()
            if cls not in ("motorway", "trunk", "primary", "secondary", "tertiary", "minor"):
                continue
            if props.get("brunnel") == "tunnel":
                continue
            geom = feat.get("geometry") or {}
            gtype = geom.get("type")
            lines = (
                [geom["coordinates"]]
                if gtype == "LineString"
                else (geom.get("coordinates") if gtype == "MultiLineString" else [])
            )
            for ln in lines:
                pts = _ring_to_enu(ln, tx, ty, 14, tr_ext, origin_lat, origin_lon, m_per_lon, m_per_lat)
                if len(pts) < 2:
                    continue
                # Fast bounding pre-check
                if (
                    float(np.max(pts[:, 0])) < min_rx - 140.0
                    or float(np.min(pts[:, 0])) > max_rx + 140.0
                    or float(np.max(pts[:, 1])) < min_rz - 140.0
                    or float(np.min(pts[:, 1])) > max_rz + 140.0
                ):
                    continue
                raw_cross_lines.append((pts, cls))

        # --- Real Buildings & Homes ---
        bld_layer = tile.get("building") or tile.get("buildings") or {}
        bld_ext = float(bld_layer.get("extent", 4096))
        for feat in bld_layer.get("features", []):
            props = feat.get("properties") or {}
            if props.get("hide_3d"):
                continue
            rh = float(props.get("render_height") or props.get("height") or 0.0)
            col = _normalize_osm_color(props.get("colour") or props.get("color"))
            for rings_px in _iter_polygons(feat.get("geometry") or {}):
                outer = _ring_to_enu(
                    rings_px[0], tx, ty, 14, bld_ext, origin_lat, origin_lon, m_per_lon, m_per_lat
                )
                if len(outer) < 3:
                    continue
                # Fast bounding-box pre-filter before constructing Shapely objects
                cx = float(np.mean(outer[:, 0]))
                cz = float(np.mean(outer[:, 1]))
                if cx < min_rx - 280.0 or cx > max_rx + 280.0 or cz < min_rz - 280.0 or cz > max_rz + 280.0:
                    continue
                try:
                    poly = Polygon(outer)
                    if not poly.is_valid:
                        poly = poly.buffer(0)
                    if isinstance(poly, MultiPolygon):
                        poly = max(poly.geoms, key=lambda g: g.area, default=None)
                    if poly is None or poly.is_empty:
                        continue
                    area = poly.area
                    if area < 14.0 or area > 45000.0:
                        continue
                    raw_bldg_polys.append((poly, rh, col))
                except Exception:
                    continue

    # 3. Ocean / Sea: if ocean exists near route, fetch z=12 tiles (+2.4 km horizon!) for seamless open sea
    has_ocean = len(ocean_raw) > 0
    ocean_level_y = round(0.0 - spline.base_altitude_m + 0.15, 2)
    result.has_ocean = has_ocean
    result.ocean_level_y = ocean_level_y

    if has_ocean:
        horizon_box = box(min_rx - 2400.0, min_rz - 2400.0, max_rx + 2400.0, max_rz + 2400.0)
        z12_tiles = _collect_corridor_tiles(spline, z=12, pad_m=2400.0, m_per_lon=m_per_lon, m_per_lat=m_per_lat)
        if len(z12_tiles) <= 24:
            with ThreadPoolExecutor(max_workers=8) as pool:
                futs12 = [
                    (tx, ty, pool.submit(_fetch_mvt_tile, 12, tx, ty, template, cache_dir))
                    for tx, ty in z12_tiles
                ]
                for tx, ty, fut in futs12:
                    t12 = fut.result()
                    if not t12:
                        continue
                    w12 = t12.get("water") or t12.get("water_polygons") or {}
                    w12_ext = float(w12.get("extent", 4096))
                    for feat in w12.get("features", []):
                        props = feat.get("properties") or {}
                        cls = str(props.get("class") or props.get("kind") or "").lower()
                        if cls not in ("ocean", "sea"):
                            continue
                        for rings_px in _iter_polygons(feat.get("geometry") or {}):
                            poly = _coords_to_shapely_poly(
                                rings_px, tx, ty, 12, w12_ext, origin_lat, origin_lon, m_per_lon, m_per_lat
                            )
                            if poly is not None:
                                ocean_raw.append(poly)
        try:
            merged_ocean = unary_union(ocean_raw).intersection(horizon_box)
            ocean_polys = [p for p in _explode_polygons(merged_ocean) if p.area >= 400.0]
        except Exception:
            ocean_polys = [p for p in ocean_raw if p.area >= 400.0]
        result.ocean_geoms = ocean_polys

        ocean_json: list[dict[str, Any]] = []
        for op in ocean_polys:
            jr = _poly_to_json_rings(op, simplify_tol=9.0)
            if jr is not None:
                ocean_json.append(jr)
    else:
        ocean_json = []

    # 4. Inland Lakes & Rivers: union, clip, sample true valley DEM elevation (kept under bridges!)
    inland_json: list[dict[str, Any]] = []
    inland_entries: list[tuple[Polygon, float]] = []

    def _process_inland_group(polys: list[Polygon], is_river: bool) -> None:
        if not polys:
            return
        try:
            merged = unary_union(polys).intersection(corridor_box)
            if result.ocean_geoms:
                merged = merged.difference(unary_union(result.ocean_geoms))
            exploded = _explode_polygons(merged)
        except Exception:
            exploded = polys

        for p in exploded:
            if p.area < 400.0:
                continue
            jr = _poly_to_json_rings(p, simplify_tol=7.0)
            if jr is None:
                continue
            # Sample DEM at interior/boundary vertices to compute realistic local water elevation
            sample_coords = list(p.exterior.coords)[::max(1, len(p.exterior.coords) // 16)]
            rp = p.representative_point()
            sample_coords.append((rp.x, rp.y))
            arr = np.asarray(sample_coords, dtype=np.float64)
            s_lats = origin_lat - arr[:, 1] / m_per_lat
            s_lons = origin_lon + arr[:, 0] / m_per_lon
            dem_y = dem.sample_points(s_lats, s_lons) - spline.base_altitude_m
            water_y = float(np.percentile(dem_y, 25)) + 0.15

            # Keep rivers/lakes strictly below any nearby road/bridge deck!
            d_road, n_road = road_tree.query(arr)
            near_m = d_road < (spline.half_width[n_road] + 6.0)
            if np.any(near_m):
                min_road_y = float(np.min(spline.y[n_road[near_m]]))
                water_y = min(water_y, min_road_y - 2.6)

            inland_entries.append((p, water_y))
            inland_json.append({
                "y": round(water_y, 2),
                "isRiver": is_river,
                "outer": jr["outer"],
                "holes": jr["holes"],
            })

    _process_inland_group(inland_lake_raw, is_river=False)
    _process_inland_group(inland_river_raw, is_river=True)
    result.inland_water_entries = inland_entries
    result.water = {
        "hasOcean": has_ocean,
        "oceanLevelY": ocean_level_y,
        "oceanPolys": ocean_json,
        "inlandPolys": inland_json,
    }

    # Build STRtrees for fast landuse/water containment queries
    res_tree = STRtree(urban_res_raw) if urban_res_raw else None
    ind_tree = STRtree(urban_ind_raw) if urban_ind_raw else None
    all_water_geoms = list(result.ocean_geoms) + [p for p, _ in inland_entries]
    water_tree = STRtree(all_water_geoms) if all_water_geoms else None

    result.sand_geoms = sand_raw
    result.urban_geoms = urban_res_raw + urban_comm_raw + urban_ind_raw
    result.wood_geoms = wood_raw
    result.farmland_geoms = farm_raw

    # 5. Classify & Orient Real Buildings + Homes (zero overlap with road or tunnels!)
    # Pick regional home palette flavor (coastal vs high alpine vs general urban)
    avg_alt = spline.base_altitude_m + float(np.mean(spline.y))
    if has_ocean:
        house_palette = HOUSE_PALETTE_COASTAL
    elif avg_alt > 1050.0:
        house_palette = HOUSE_PALETTE_ALPINE
    else:
        house_palette = HOUSE_PALETTE_URBAN

    # Helper to check containment in an STRtree of polygons
    def _point_in_tree(tree: STRtree | None, geoms: list[Polygon], pt: Point) -> bool:
        if tree is None:
            return False
        for idx in tree.query(pt):
            if geoms[int(idx)].contains(pt):
                return True
        return False

    bldg_candidates: list[tuple[float, dict[str, Any]]] = []
    poly_bldg_candidates: list[tuple[float, dict[str, Any]]] = []
    mapped_centers: list[tuple[float, float]] = []

    for poly, rh, osm_col in raw_bldg_polys:
        c = poly.centroid
        cx, cz = float(c.x), float(c.y)
        d_c, n_c = road_tree.query([cx, cz])
        d_c = float(d_c)
        n_ci = int(n_c)
        if d_c > 250.0:
            continue
        # Reject buildings sitting inside water bodies
        if _point_in_tree(water_tree, all_water_geoms, c):
            continue

        # Compute exact rotated footprint box via shapely minimum_rotated_rectangle
        mrr = poly.minimum_rotated_rectangle
        if not isinstance(mrr, Polygon):
            continue
        mc = list(mrr.exterior.coords)
        if len(mc) < 4:
            continue
        p0, p1, p2, p3 = mc[0], mc[1], mc[2], mc[3]
        e1x, e1z = p1[0] - p0[0], p1[1] - p0[1]
        e2x, e2z = p2[0] - p1[0], p2[1] - p1[1]
        len1 = math.hypot(e1x, e1z)
        len2 = math.hypot(e2x, e2z)
        if len1 < 3.0 or len2 < 3.0:
            continue

        # Orient local width (X) along the longer horizontal edge so gabled roof ridge runs along the long axis!
        if len1 >= len2:
            w, d_len = len1, len2
            yaw = math.atan2(-e1z, e1x)
        else:
            w, d_len = len2, len1
            yaw = math.atan2(-e2z, e2x)

        w = float(np.clip(w, 4.5, 95.0))
        d_len = float(np.clip(d_len, 4.0, 75.0))

        # Check all 4 corners + center against ALL road segments (prevents clipping curved roads/tunnels!)
        corners = np.array([[p0[0], p0[1]], [p1[0], p1[1]], [p2[0], p2[1]], [p3[0], p3[1]], [cx, cz]])
        dc_arr, nc_arr = road_tree.query(corners)
        min_clear = spline.half_width[nc_arr] + np.where(is_tunnel[nc_arr], 5.5, 2.8)
        if np.any(dc_arr < min_clear):
            continue

        # Deterministic per-building hash for natural height/color variety
        h_seed = abs(int(round(cx * 13.7)) * 73856093 ^ int(round(cz * 17.3)) * 19349663)
        in_res = _point_in_tree(res_tree, urban_res_raw, c)
        in_ind = _point_in_tree(ind_tree, urban_ind_raw, c)
        area = w * d_len

        if rh >= 21.0:
            kind = 2  # High-rise glass tower
            height = float(np.clip(rh, 21.0, 150.0))
            col = osm_col or TOWER_PALETTE[h_seed % len(TOWER_PALETTE)]
        elif (in_ind and area > 220.0) or (area > 620.0 and rh <= 12.0):
            kind = 3  # Industrial / big-box warehouse
            height = float(np.clip(rh if rh > 4.0 else 6.5 + (h_seed % 5) * 0.9, 5.5, 13.0))
            col = osm_col or WAREHOUSE_PALETTE[h_seed % len(WAREHOUSE_PALETTE)]
        elif (rh <= 8.5 and area <= 310.0) or (in_res and rh <= 9.5 and area <= 420.0):
            kind = 0  # Home / Villa / Chalet (pitched roof!)
            height = float(np.clip(rh if rh > 2.6 else 4.2 + (h_seed % 5) * 0.85, 3.8, 8.4))
            col = osm_col or house_palette[h_seed % len(house_palette)]
        else:
            kind = 1  # Mid-rise apartment / commercial building
            height = float(np.clip(rh if rh > 5.0 else 9.0 + (h_seed % 8) * 1.3, 7.5, 20.5))
            col = osm_col or MIDRISE_PALETTE[h_seed % len(MIDRISE_PALETTE)]

        # Priority favors roadside buildings & prominent tall skyline structures
        priority = d_c - height * 1.9

        # Exact-silhouette extruded OSM polygon for large/iconic non-rectangular footprints
        fill_ratio = poly.area / max(1.0, mrr.area)
        is_complex = (poly.area >= 320.0 and fill_ratio < 0.80) or (height >= 18.0 and poly.area >= 260.0 and fill_ratio < 0.86)
        if is_complex:
            simp_p = poly.simplify(1.8, preserve_topology=True)
            if isinstance(simp_p, MultiPolygon):
                simp_p = max(simp_p.geoms, key=lambda g: g.area)
            if isinstance(simp_p, Polygon) and not simp_p.is_empty:
                ring_pts = [[round(float(x), 1), round(float(z), 1)] for x, z in list(simp_p.exterior.coords)[:-1]]
                if 5 <= len(ring_pts) <= 28:
                    # Verify every polygon vertex also clears the road!
                    rp_arr = np.asarray(ring_pts, dtype=np.float64)
                    dp_arr, np_arr = road_tree.query(rp_arr)
                    if not np.any(dp_arr < (spline.half_width[np_arr] + 2.6)):
                        poly_bldg_candidates.append((
                            priority - 15.0,
                            {
                                "x": round(cx, 2),
                                "y": 0.0,
                                "z": round(cz, 2),
                                "h": round(height, 2),
                                "k": kind,
                                "c": col,
                                "outer": ring_pts,
                                "_corners": rp_arr,
                            },
                        ))
                        mapped_centers.append((cx, cz))
                        continue

        bldg_candidates.append((
            priority,
            {
                "x": round(cx, 2),
                "y": 0.0,  # populated in batch DEM/ground pass below
                "z": round(cz, 2),
                "w": round(w, 2),
                "d": round(d_len, 2),
                "h": round(height, 2),
                "yaw": round(yaw, 3),
                "k": kind,
                "c": col,
                "_corners": corners[:4],
            },
        ))
        mapped_centers.append((cx, cz))

    # 6. Smart Residential Gap-Fill: if a real OSM landuse=residential zone lacks individual footprints
    #    (common in suburban Mexico / LATAM / rural towns), populate realistic neighborhood homes inside it!
    if urban_res_raw:
        mapped_tree = cKDTree(np.asarray(mapped_centers, dtype=np.float64)) if mapped_centers else None
        rng = np.random.default_rng(1337)
        try:
            merged_res = unary_union(urban_res_raw).intersection(corridor_box)
            res_polys = _explode_polygons(merged_res)
        except Exception:
            res_polys = urban_res_raw

        fill_budget = 650
        fill_added = 0
        for rp in res_polys:
            if fill_added >= fill_budget or rp.area < 1600.0:
                continue
            bx0, bz0, bx1, bz1 = rp.bounds
            step_g = 24.0
            xs_g = np.arange(bx0 + 10.0, bx1 - 6.0, step_g)
            zs_g = np.arange(bz0 + 10.0, bz1 - 6.0, step_g)
            if len(xs_g) == 0 or len(zs_g) == 0:
                continue
            for gx in xs_g:
                if fill_added >= fill_budget:
                    break
                for gz in zs_g:
                    if fill_added >= fill_budget:
                        break
                    jx = float(gx + rng.uniform(-5.5, 5.5))
                    jz = float(gz + rng.uniform(-5.5, 5.5))
                    d_r, n_r = road_tree.query([jx, jz])
                    d_r = float(d_r)
                    n_ri = int(n_r)
                    if d_r < float(spline.half_width[n_ri]) + 11.0 or d_r > 135.0:
                        continue
                    if is_tunnel[n_ri] or is_bridge[n_ri]:
                        continue
                    pt = Point(jx, jz)
                    if not rp.contains(pt):
                        continue
                    if _point_in_tree(water_tree, all_water_geoms, pt):
                        continue
                    if mapped_tree is not None:
                        dm, _ = mapped_tree.query([jx, jz])
                        if float(dm) < 22.0:
                            continue
                    # Align house frontage naturally parallel to the adjacent road!
                    tx_r, tz_r = float(spline.tx[n_ri]), float(spline.tz[n_ri])
                    yaw = math.atan2(-tz_r, tx_r) + float(rng.uniform(-0.08, 0.08))
                    w = float(rng.uniform(7.5, 13.0))
                    d_len = float(rng.uniform(6.5, 10.5))
                    height = float(rng.uniform(4.2, 7.2))
                    col = house_palette[int(rng.integers(0, len(house_palette)))]
                    bldg_candidates.append((
                        d_r + 18.0,  # slightly lower priority than real OSM footprints
                        {
                            "x": round(jx, 2),
                            "y": 0.0,
                            "z": round(jz, 2),
                            "w": round(w, 2),
                            "d": round(d_len, 2),
                            "h": round(height, 2),
                            "yaw": round(yaw, 3),
                            "k": 0,
                            "c": col,
                            "_corners": np.array([[jx, jz]]),
                        },
                    ))
                    fill_added += 1

    # Keep top 2,400 highest-priority buildings & batch-sample DEM ground elevation at lowest corner
    bldg_candidates.sort(key=lambda pair: pair[0])
    kept_bldgs = [b for _, b in bldg_candidates[:2400]]

    if kept_bldgs:
        # Sample DEM for every building center + footprint corners in one fast vectorized batch!
        sample_pts: list[np.ndarray] = []
        counts: list[int] = []
        for b in kept_bldgs:
            pts_b = b.pop("_corners")
            sample_pts.append(pts_b)
            counts.append(len(pts_b))
        all_pts = np.vstack(sample_pts)
        b_lats = origin_lat - all_pts[:, 1] / m_per_lat
        b_lons = origin_lon + all_pts[:, 0] / m_per_lon
        b_dem_y = dem.sample_points(b_lats, b_lons) - spline.base_altitude_m

        # Also query road proximity to match conformed ground near roadside shoulders!
        centers_xy = np.array([[b["x"], b["z"]] for b in kept_bldgs], dtype=np.float64)
        cdists, cidxs = road_tree.query(centers_xy)
        cursor = 0
        final_buildings: list[dict[str, Any]] = []
        final_centers: list[list[float]] = []

        for idx_b, b in enumerate(kept_bldgs):
            cnt = counts[idx_b]
            low_y = float(np.min(b_dem_y[cursor : cursor + cnt]))
            cursor += cnt
            # Blend smoothly with road bed height when close to the road (matches terrain.py conformation!)
            dc = float(cdists[idx_b])
            ri = int(cidxs[idx_b])
            r_hw = float(spline.half_width[ri])
            if dc < r_hw + 24.0:
                t_b = float(np.clip((dc - (r_hw + 3.5)) / 22.0, 0.0, 1.0))
                t_b = t_b * t_b * (3.0 - 2.0 * t_b)
                road_bed = float(spline.y[ri]) - 0.65
                low_y = road_bed * (1.0 - t_b) + low_y * t_b
            # Never sink below ocean level on coastal lots
            if has_ocean:
                low_y = max(low_y, ocean_level_y + 0.1)
            b["y"] = round(low_y - 0.35, 2)
            final_buildings.append(b)
            final_centers.append([b["x"], b["z"]])

        result.buildings = final_buildings
        result.building_centers = np.asarray(final_centers, dtype=np.float64)

    # 6b. Batch-sample ground height for exact-silhouette complex buildings (up to 140)
    if poly_bldg_candidates:
        poly_bldg_candidates.sort(key=lambda pair: pair[0])
        kept_poly = [b for _, b in poly_bldg_candidates[:140]]
        p_pts_list: list[np.ndarray] = []
        p_cnts: list[int] = []
        for pb in kept_poly:
            arr_p = pb.pop("_corners")
            p_pts_list.append(arr_p)
            p_cnts.append(len(arr_p))
        all_pp = np.vstack(p_pts_list)
        p_dem_y = dem.sample_points(
            origin_lat - all_pp[:, 1] / m_per_lat,
            origin_lon + all_pp[:, 0] / m_per_lon,
        ) - spline.base_altitude_m
        p_centers = np.array([[pb["x"], pb["z"]] for pb in kept_poly], dtype=np.float64)
        pdists, pidxs = road_tree.query(p_centers)
        p_cur = 0
        final_poly_bldgs: list[dict[str, Any]] = []
        for idx_p, pb in enumerate(kept_poly):
            cnt = p_cnts[idx_p]
            low_y = float(np.min(p_dem_y[p_cur : p_cur + cnt]))
            p_cur += cnt
            dc = float(pdists[idx_p])
            ri = int(pidxs[idx_p])
            r_hw = float(spline.half_width[ri])
            if dc < r_hw + 24.0:
                t_b = float(np.clip((dc - (r_hw + 3.5)) / 22.0, 0.0, 1.0))
                t_b = t_b * t_b * (3.0 - 2.0 * t_b)
                low_y = (float(spline.y[ri]) - 0.65) * (1.0 - t_b) + low_y * t_b
            if has_ocean:
                low_y = max(low_y, ocean_level_y + 0.1)
            pb["y"] = round(low_y - 0.45, 2)
            final_poly_bldgs.append(pb)
        result.poly_buildings = final_poly_bldgs
        if len(final_poly_bldgs) > 0:
            extra_c = np.array([[pb["x"], pb["z"]] for pb in final_poly_bldgs], dtype=np.float64)
            if len(result.building_centers) > 0:
                result.building_centers = np.vstack([result.building_centers, extra_c])
            else:
                result.building_centers = extra_c

    # 6c. Deduplicate & Place Iconic OSM POI Landmarks (up to 32)
    if raw_landmarks:
        raw_landmarks.sort(key=lambda d: d["prio"], reverse=True)
        kept_lm: list[dict[str, Any]] = []
        for lm in raw_landmarks:
            if len(kept_lm) >= 32:
                break
            lx, lz = float(lm["x"]), float(lm["z"])
            d_r, n_r = road_tree.query([lx, lz])
            d_r = float(d_r)
            n_ri = int(n_r)
            max_lm_dist = 520.0 if lm["kind"] in ("castle", "ferris_wheel", "coaster", "stadium", "marina") else 280.0
            if d_r > max_lm_dist:
                continue
            # Keep the proxy footprint, not just its origin, off the carriageway.
            radius = {"stadium": 44, "marina": 46, "castle": 19, "coaster": 34, "ferris_wheel": 20}.get(lm["kind"], 14)
            if d_r < float(spline.half_width[n_ri]) + radius * lm["scale"]:
                continue
            if lm["kind"] == "marina" and not any(ocean.covers(Point(lx, lz)) for ocean in result.ocean_geoms):
                continue
            # Deduplicate nearby landmarks of the same archetype
            min_sep = 160.0 if lm["kind"] in ("church", "monument") else 120.0
            if any(
                (k["kind"] == lm["kind"] and math.hypot(k["x"] - lx, k["z"] - lz) < min_sep)
                or math.hypot(k["x"] - lx, k["z"] - lz) < 42.0
                for k in kept_lm
            ):
                continue
            tx_r, tz_r = float(spline.tx[n_ri]), float(spline.tz[n_ri])
            yaw_lm = math.atan2(-tz_r, tx_r)
            kept_lm.append({
                "kind": lm["kind"],
                "name": lm["name"],
                "x": round(lx, 2),
                "y": 0.0,
                "z": round(lz, 2),
                "yaw": round(yaw_lm, 3),
                "scale": round(float(lm["scale"]), 2),
            })
        if kept_lm:
            lm_xy = np.array([[k["x"], k["z"]] for k in kept_lm], dtype=np.float64)
            lm_dem = dem.sample_points(
                origin_lat - lm_xy[:, 1] / m_per_lat,
                origin_lon + lm_xy[:, 0] / m_per_lon,
            ) - spline.base_altitude_m
            for idx_l, lm in enumerate(kept_lm):
                if lm["kind"] == "marina" and has_ocean:
                    lm["y"] = round(ocean_level_y, 2)
                else:
                    y_val = float(lm_dem[idx_l])
                    if has_ocean:
                        y_val = max(y_val, ocean_level_y + 0.15)
                    lm["y"] = round(y_val - 0.25, 2)
            result.landmarks = kept_lm

    # 6d. Mapped cross streets with inferred (not surveyed) signal positions.
    if raw_cross_lines:
        class_width_map = {
            "motorway": 10.5,
            "trunk": 9.5,
            "primary": 8.5,
            "secondary": 7.6,
            "tertiary": 6.8,
            "minor": 5.8,
        }
        cross_roads_out: list[dict[str, Any]] = []
        intersections_out: list[dict[str, Any]] = []
        inter_s_used: list[float] = []
        cross_centers_used: list[tuple[float, float]] = []

        for pts, cls in raw_cross_lines:
            if len(cross_roads_out) >= 85:
                break
            d_arr, idx_arr = road_tree.query(pts)
            min_d = float(np.min(d_arr))
            max_d = float(np.max(d_arr))
            nearest_pt_i = int(np.argmin(d_arr))
            sp_i = int(idx_arr[nearest_pt_i])
            if is_tunnel[sp_i] or is_bridge[sp_i]:
                continue
            hw_here = float(spline.half_width[sp_i])
            # Must actually meet/cross our road corridor AND branch outside our carriageway!
            if min_d > hw_here + 6.5 or max_d < hw_here + 12.0:
                continue

            # Check crossing angle against our road tangent so we skip parallel segments of our own road!
            p_near = pts[nearest_pt_i]
            p_far = pts[int(np.argmax(d_arr))]
            vx, vz = float(p_far[0] - p_near[0]), float(p_far[1] - p_near[1])
            vlen = math.hypot(vx, vz)
            if vlen < 12.0:
                continue
            tx_h, tz_h = float(spline.tx[sp_i]), float(spline.tz[sp_i])
            cos_ang = abs((vx * tx_h + vz * tz_h) / vlen)
            if cos_ang > 0.86:
                continue

            # Clip polyline points to within 115 m of our road and densify smoothly for ground following
            keep_mask = d_arr <= 115.0
            clipped = pts[keep_mask]
            if len(clipped) < 2:
                continue
            mid_x, mid_z = float(np.mean(clipped[:, 0])), float(np.mean(clipped[:, 1]))
            if any(math.hypot(mid_x - cx0, mid_z - cz0) < 16.0 for cx0, cz0 in cross_centers_used):
                continue
            cross_centers_used.append((mid_x, mid_z))

            # Resample line every ~14 m so it drapes cleanly over terrain and meets our road flush
            ls_cr = LineString(clipped)
            total_l = min(float(ls_cr.length), 140.0)
            if total_l < 14.0:
                continue
            n_sub = max(2, min(14, int(round(total_l / 12.0)) + 1))
            sample_coords = [ls_cr.interpolate(f * total_l).coords[0] for f in np.linspace(0.0, 1.0, n_sub)]
            cr_arr = np.asarray(sample_coords, dtype=np.float64)
            cd_s, ci_s = road_tree.query(cr_arr)
            cr_dem_y = dem.sample_points(
                origin_lat - cr_arr[:, 1] / m_per_lat,
                origin_lon + cr_arr[:, 0] / m_per_lon,
            ) - spline.base_altitude_m

            pts_3d: list[list[float]] = []
            for k_pt in range(len(cr_arr)):
                dk = float(cd_s[k_pt])
                rik = int(ci_s[k_pt])
                hwk = float(spline.half_width[rik])
                # Inside road junction: sit 0.08 m below main road crown to avoid Z-fighting;
                # outside road: blend seamlessly onto DEM ground (+0.14 m road bed lift)
                road_y_k = float(spline.y[rik]) - 0.08
                dem_y_k = float(cr_dem_y[k_pt]) + 0.14
                t_m = float(np.clip((dk - (hwk + 1.5)) / 18.0, 0.0, 1.0))
                t_m = t_m * t_m * (3.0 - 2.0 * t_m)
                yk = road_y_k * (1.0 - t_m) + dem_y_k * t_m
                pts_3d.append([round(float(cr_arr[k_pt, 0]), 2), round(yk, 2), round(float(cr_arr[k_pt, 1]), 2)])

            cross_roads_out.append({
                "cls": cls,
                "w": class_width_map.get(cls, 6.4),
                "pts": pts_3d,
            })

            # Infer signal placement for major intersections, spaced >= 180 m.
            s_here = float(spline.s[sp_i])
            if (
                len(intersections_out) < 28
                and cls in ("primary", "secondary", "tertiary")
                and (not is_oneway[sp_i] or lanes_arr[sp_i] <= 3)
                and cos_ang < 0.55
                and 90.0 < s_here < spline.length_m - 90.0
                and all(abs(s_here - s0) >= 180.0 for s0 in inter_s_used)
            ):
                inter_s_used.append(s_here)
                intersections_out.append({
                    "s": round(s_here, 1),
                    "x": round(float(spline.x[sp_i]), 2),
                    "y": round(float(spline.y[sp_i]), 2),
                    "z": round(float(spline.z[sp_i]), 2),
                    "yaw": round(math.atan2(tx_h, tz_h), 3),
                    "hw": round(hw_here, 2),
                })

        result.cross_roads = cross_roads_out
        result.intersections = intersections_out

    # 7. Real Place / Town / Mountain Pass Highway Signs
    if raw_places:
        seen_names: dict[str, tuple[float, dict[str, Any]]] = {}
        for pl in raw_places:
            d_p, n_p = road_tree.query([pl["x"], pl["z"]])
            d_p = float(d_p)
            n_pi = int(n_p)
            max_dist = 1400.0 if pl["cls"] in ("city", "town", "peak") else 750.0
            if d_p > max_dist or is_tunnel[n_pi]:
                continue
            key = pl["name"].lower()
            if key not in seen_names or d_p < seen_names[key][0]:
                seen_names[key] = (d_p, {**pl, "s_idx": n_pi, "dist": d_p})

        # Sort by route station s and keep cleanly spaced signs (>= 650 m apart, skip start/finish 120 m)
        ranked = sorted(seen_names.values(), key=lambda pair: float(spline.s[pair[1]["s_idx"]]))
        placed_s: list[float] = []
        for _, pl in ranked:
            si = int(pl["s_idx"])
            s_m = float(spline.s[si])
            if s_m < 120.0 or s_m > spline.length_m - 120.0:
                continue
            if any(abs(s_m - ps) < 650.0 for ps in placed_s):
                continue
            placed_s.append(s_m)
            tx_s, tz_s = float(spline.tx[si]), float(spline.tz[si])
            rx_s, ry_s, rz_s = float(spline.rx[si]), float(spline.ry[si]), float(spline.rz[si])
            hw_s = float(spline.half_width[si])
            yaw_s = math.atan2(tx_s, tz_s)
            is_gantry = bool(is_oneway[si] or lanes_arr[si] >= 4)
            alt_here = int(round(spline.base_altitude_m + float(spline.y[si])))
            if pl["cls"] == "peak" and pl.get("ele"):
                sub = f"ELEV {int(round(float(pl['ele'])))} m"
            else:
                sub = f"KM {s_m / 1000.0:.1f} · {alt_here} m"

            if is_gantry:
                px_s, py_s, pz_s = float(spline.x[si]), float(spline.y[si]), float(spline.z[si])
            else:
                side = 1.0 if spline.drive_on_right else -1.0
                off = hw_s + 2.6
                px_s = float(spline.x[si]) + rx_s * side * off
                py_s = float(spline.y[si]) + ry_s * side * off
                pz_s = float(spline.z[si]) + rz_s * side * off

            result.place_signs.append({
                "name": pl["name"],
                "subtitle": sub,
                "x": round(px_s, 2),
                "y": round(py_s, 2),
                "z": round(pz_s, 2),
                "yaw": round(yaw_s, 3),
                "hw": round(hw_s, 2),
                "gantry": is_gantry,
            })
            if len(result.place_signs) >= 24:
                break

    # 8. Urban & Village Roadside Streetlights (automatically placed where buildings line the road!)
    if len(result.building_centers) > 0:
        bldg_tree = cKDTree(result.building_centers)
        stride_l = max(1, int(round(38.0 / max(0.5, spline.sample_spacing_m))))
        lights: list[dict[str, Any]] = []
        for i in range(stride_l // 2, len(spline.s) - stride_l // 2, stride_l):
            if len(lights) >= 650:
                break
            if is_tunnel[i]:
                continue
            sx, sy, sz = float(spline.x[i]), float(spline.y[i]), float(spline.z[i])
            db, nb = bldg_tree.query([sx, sz])
            if float(db) > 65.0:
                continue
            rx_i, ry_i, rz_i = float(spline.rx[i]), float(spline.ry[i]), float(spline.rz[i])
            tx_i, tz_i = float(spline.tx[i]), float(spline.tz[i])
            hw_i = float(spline.half_width[i])
            # Place light on side facing nearest building (or alternating on wide avenues)
            bx, bz = float(result.building_centers[int(nb), 0]), float(result.building_centers[int(nb), 1])
            side = 1.0 if ((bx - sx) * rx_i + (bz - sz) * rz_i) >= 0 else -1.0
            off = hw_i + 1.45
            lights.append({
                "x": round(sx + rx_i * side * off, 2),
                "y": round(sy + ry_i * side * off, 2),
                "z": round(sz + rz_i * side * off, 2),
                "yaw": round(math.atan2(tx_i, tz_i), 3),
                "side": int(side),
            })
        result.street_lights = lights

    return result
