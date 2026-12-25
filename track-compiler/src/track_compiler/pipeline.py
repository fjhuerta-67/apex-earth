"""End-to-end global real-map track compilation pipeline."""

from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any

import numpy as np

from .elevation import TerrariumDEM
from .exporters import write_rmtrack_bundle
from .routing import fetch_route, fetch_route_from_polylines, selected_fallback
from .scenery import extract_corridor_scenery
from .spline import build_compiled_spline
from .terrain import build_corridor_terrain


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:36] or "road"


def compile_route(
    waypoints: list[tuple[float, float]],
    base_dir: Path,
    name: str | None = None,
    avoid_highways: bool = False,
    dem_zoom: int = 13,
    encoded_polylines: list[str] | None = None,
    maneuvers_raw: list[dict[str, Any]] | None = None,
    require_selected_path: bool = False,
    fallback_key: str | None = None,
) -> dict[str, Any]:
    """
    Compiles any real-world road anywhere on Earth from [(lat, lon), ...] — or from a specific
    pre-selected Waze candidate's polyline6 legs — into a cached .rmtrack bundle.
    """
    t0 = time.perf_counter()
    cache_dir = base_dir / "cache"
    compiled_dir = base_dir / "compiled"
    compiled_dir.mkdir(parents=True, exist_ok=True)

    # 1. Fetch real road geometry + OSM metadata (exact selected route OR Valhalla -> OSRM fallback)
    if fallback_key:
        if encoded_polylines:
            raise ValueError("Choose a single route source.")
        routed = selected_fallback(fallback_key, waypoints)
    elif encoded_polylines:
        try:
            routed = fetch_route_from_polylines(
                encoded_polylines, waypoints, cache_dir=cache_dir, maneuvers_raw=maneuvers_raw
            )
        except Exception as exc:
            if require_selected_path:
                raise ValueError("Selected route could not be matched. Preview again or select another path.") from exc
            routed = fetch_route(waypoints, cache_dir=cache_dir, avoid_highways=avoid_highways)
    elif require_selected_path:
        raise ValueError("Select a route from the preview before compiling.")
    else:
        routed = fetch_route(waypoints, cache_dir=cache_dir, avoid_highways=avoid_highways)

    if not 0.25 <= routed.length_km <= 120.0:
        raise ValueError("Choose a drivable stage between 250 m and 120 km.")

    # 2. Sample global Terrarium DEM & fit hairpin-safe C² splines + banking + pacenotes
    dem = TerrariumDEM(cache_dir=cache_dir, zoom=dem_zoom)
    spline = build_compiled_spline(routed, dem=dem, sample_spacing_m=2.0)

    # 3. Extract real-world OSM buildings, homes, ocean/lakes/rivers, town signs & streetlights
    scenery = extract_corridor_scenery(spline, dem=dem, cache_dir=cache_dir)

    # 4. Build conformed topographic corridor terrain & roadside props with real water/urban biomes
    terrain = build_corridor_terrain(spline, dem=dem, longitudinal_step_m=12.0, scenery=scenery)

    # Build deterministic track ID (distinct per selected alternate route!)
    id_seed = encoded_polylines if encoded_polylines else [[round(a, 5), round(b, 5)] for a, b in waypoints]
    wp_hash = hashlib.sha256(json.dumps(fallback_key or id_seed).encode()).hexdigest()[:8]
    display_name = (name or "").strip() or routed.primary_name or "Real Road Stage"
    track_id = f"{_slugify(display_name)}-{wp_hash}"

    # Downsampled lat/lon polyline & elevation profile for fast UI map & preview rendering
    n_pts = len(spline.s)
    preview_stride = max(1, n_pts // 280)
    preview_idx = np.arange(0, n_pts, preview_stride)
    if preview_idx[-1] != n_pts - 1:
        preview_idx = np.append(preview_idx, n_pts - 1)

    map_polyline = [
        [round(float(spline.lats[i]), 6), round(float(spline.lons[i]), 6)] for i in preview_idx
    ]
    elev_profile = [
        [round(float(spline.s[i]), 1), round(float(spline.base_altitude_m + spline.y[i]), 1)]
        for i in preview_idx
    ]

    elapsed_s = round(time.perf_counter() - t0, 2)
    meta: dict[str, Any] = {
        "id": track_id,
        "name": display_name,
        "primaryRoadName": routed.primary_name,
        "routingSource": routed.source,
        "compileTimeS": elapsed_s,
        "waypoints": [[round(a, 6), round(b, 6)] for a, b in waypoints],
        "originLat": round(spline.origin_lat, 6),
        "originLon": round(spline.origin_lon, 6),
        "lengthM": spline.length_m,
        "sampleSpacingM": spline.sample_spacing_m,
        "sampleCount": int(spline.packed.shape[0]),
        "baseAltitudeM": spline.base_altitude_m,
        "minAltitudeM": spline.min_altitude_m,
        "maxAltitudeM": spline.max_altitude_m,
        "elevationGainM": round(float(np.sum(np.maximum(0.0, np.diff(spline.y)))), 1),
        "elevationLossM": round(float(np.sum(np.maximum(0.0, -np.diff(spline.y)))), 1),
        "maxGradePct": spline.max_grade_pct,
        "minRadiusM": spline.min_radius_m,
        "cornerCount": spline.corner_count,
        "minLanes": spline.min_lanes,
        "maxLanes": spline.max_lanes,
        "dominantLanes": spline.dominant_lanes,
        "driveOnRight": spline.drive_on_right,
        "isClosedLoop": spline.is_closed_loop,
        "sectorSplitsM": spline.sector_splits_m,
        "roughnessSeed": int(wp_hash, 16) % 10000,
        "pacenotes": spline.pacenotes,
        "brakingBoards": spline.braking_boards,
        "chevrons": spline.chevrons,
        "roadSegments": spline.road_segments,
        "navCues": spline.nav_cues,
        "trees": terrain.trees,
        "kmPosts": terrain.km_posts,
        "buildings": scenery.buildings,
        "polyBuildings": scenery.poly_buildings,
        "landmarks": scenery.landmarks,
        "crossRoads": scenery.cross_roads,
        "intersections": scenery.intersections,
        "water": scenery.water,
        "placeSigns": scenery.place_signs,
        "streetLights": scenery.street_lights,
        "mapPolyline": map_polyline,
        "elevationProfile": elev_profile,
    }

    write_rmtrack_bundle(compiled_dir / track_id, meta=meta, spline=spline, terrain=terrain)
    return meta


def list_compiled_tracks(base_dir: Path) -> list[dict[str, Any]]:
    """Lists all compiled .rmtrack bundles sorted by modification time (newest first)."""
    compiled_dir = base_dir / "compiled"
    if not compiled_dir.exists():
        return []
    entries: list[tuple[float, dict[str, Any]]] = []
    for sub in compiled_dir.iterdir():
        meta_path = sub / "meta.json"
        if meta_path.is_file():
            try:
                m = json.loads(meta_path.read_text(encoding="utf-8"))
                entries.append((meta_path.stat().st_mtime, _summary_view(m)))
            except Exception:
                continue
    entries.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in entries]


def _summary_view(meta: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": meta["id"],
        "name": meta["name"],
        "lengthM": meta["lengthM"],
        "minAltitudeM": meta["minAltitudeM"],
        "maxAltitudeM": meta["maxAltitudeM"],
        "maxGradePct": meta["maxGradePct"],
        "minRadiusM": meta["minRadiusM"],
        "cornerCount": meta["cornerCount"],
        "minLanes": meta.get("minLanes", 2),
        "maxLanes": meta.get("maxLanes", 2),
        "dominantLanes": meta.get("dominantLanes", 2),
        "driveOnRight": meta["driveOnRight"],
        "waypoints": meta.get("waypoints", []),
        "mapPolyline": meta.get("mapPolyline", []),
        "elevationProfile": meta.get("elevationProfile", []),
    }
