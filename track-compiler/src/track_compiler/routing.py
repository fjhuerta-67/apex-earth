"""Global routing + OSM edge metadata ingestion via Valhalla (with OSRM fallback) & Nominatim."""

from __future__ import annotations

from collections import OrderedDict
from threading import Lock
import hashlib
import json
import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

USER_AGENT = "RealMapHardcoreSim/0.1 (real-map-track-compiler)"
VALHALLA_URL = "https://valhalla1.openstreetmap.de"
OSRM_URL = "https://router.project-osrm.org"
NOMINATIM_URL = "https://nominatim.openstreetmap.org"

# SurfaceType enum values (must match packages/physics/src/types.ts)
SURFACE_ASPHALT_SMOOTH = 0
SURFACE_ASPHALT_ROUGH = 1
SURFACE_GRAVEL = 4

CURATED_PRESETS: list[dict[str, Any]] = [
    {
        "id": "mexico-cuernavaca-95d",
        "name": "Autopista 95D Cuota · Tres Marías → La Pera → Cuernavaca",
        "region": "Morelos, Mexico",
        "summary": "Real 2–3 lane one-way toll motorway descending from 2,850 m through La Pera",
        "waypoints": [
            [19.0479, -99.2384],
            [19.0204, -99.1397],
            [18.9716, -99.2403],
        ],
    },
    {
        "id": "stelvio-pass-east",
        "name": "Passo dello Stelvio · East Ramp (SS38 Hairpins)",
        "region": "South Tyrol, Italy",
        "summary": "Iconic 2,757 m Alpine ascent packed with tight 1st-gear switchbacks",
        "waypoints": [
            [46.5467, 10.5067],
            [46.5287, 10.4531],
        ],
    },
    {
        "id": "tail-of-the-dragon",
        "name": "Tail of the Dragon · US-129 (Deals Gap)",
        "region": "NC / TN, USA",
        "summary": "318 technical curves in 11 miles through the Great Smoky Mountains",
        "waypoints": [
            [35.4668, -83.9195],
            [35.5416, -84.0110],
        ],
    },
    {
        "id": "hakone-turnpike",
        "name": "Hakone Turnpike (Mazda Turnpike)",
        "region": "Kanagawa, Japan",
        "summary": "Fast sweeping Japanese touge climb with elevation & left-hand drive",
        "waypoints": [
            [35.2392, 139.1394],
            [35.1823, 139.0488],
        ],
    },
    {
        "id": "col-de-turini",
        "name": "Col de Turini · Rallye Monte-Carlo Stage",
        "region": "Alpes-Maritimes, France",
        "summary": "Technical WRC tarmac switchbacks from Sospel up to 1,607 m",
        "waypoints": [
            [43.8780, 7.4480],
            [43.9773, 7.3915],
        ],
    },
    {
        "id": "malibu-pch-ocean",
        "name": "Pacific Coast Highway · Malibu Oceanfront",
        "region": "California, USA",
        "summary": "Iconic 4-lane coastal highway hugging Pacific Ocean beaches, coves & beachfront villas",
        "waypoints": [
            [34.0346, -118.6788],
            [34.0189, -118.8142],
        ],
    },
    {
        "id": "monaco-riviera-corniche",
        "name": "Monaco Harbour · Monte-Carlo & Riviera",
        "region": "Monaco / Côte d'Azur",
        "summary": "Mediterranean harbor, famous F1 tunnel, coastal high-rises & Riviera cliff bends",
        "waypoints": [
            [43.7339, 7.4216],
            [43.7486, 7.4392],
            [43.7605, 7.4655],
        ],
    },
    {
        "id": "stelvio-west-tunnels",
        "name": "Passo dello Stelvio · Bormio West Tunnels",
        "region": "Lombardy, Italy",
        "summary": "Alpine village start in Bormio climbing through 7 dramatic rock tunnels & viaducts",
        "waypoints": [
            [46.4692, 10.3718],
            [46.5286, 10.4534],
        ],
    },
    {
        "id": "angeles-crest",
        "name": "Angeles Crest Highway · CA-2 Canyon Run",
        "region": "California, USA",
        "summary": "Flowing high-speed canyon sweepers climbing the San Gabriel Mountains",
        "waypoints": [
            [34.2122, -118.1984],
            [34.2681, -118.0815],
        ],
    },
]


@dataclass
class EdgeMetadata:
    begin_index: int
    end_index: int
    way_id: int
    road_class: str
    surface_type: int
    lane_count: int      # Forward directional lane count from Valhalla
    total_lanes: int     # Total carriageway lanes (lane_count if oneway, else 2 * lane_count)
    oneway: bool         # True for divided motorway/one-way carriageways
    speed_limit_kmh: float
    bridge: bool
    tunnel: bool
    roundabout: bool
    drive_on_right: bool
    name: str


@dataclass
class RouteManeuver:
    """Turn-by-turn navigation cue & real freeway exit sign from Valhalla."""

    shape_index: int
    mtype: int
    arrow: str
    instruction: str
    street: str
    exit_num: str
    toward: str
    is_highway: bool


@dataclass
class RoutedPath:
    """Raw geographic path + per-edge real OSM metadata + real turn/exit maneuvers."""

    points_latlon: list[tuple[float, float]]
    edges: list[EdgeMetadata]
    length_km: float
    drive_on_right: bool = True
    primary_name: str = "Real Road Stage"
    source: str = "valhalla"
    waypoints: list[tuple[float, float]] = field(default_factory=list)
    maneuvers: list[RouteManeuver] = field(default_factory=list)


def _maneuver_arrow(mtype: int) -> str:
    """Maps Valhalla maneuver type enum to a crisp directional arrow icon."""
    if mtype in (9, 18, 20, 24):  # slight right, ramp right, exit right, stay right
        return "↗"
    if mtype in (10, 11):  # right, sharp right
        return "→"
    if mtype in (12, 13):  # U-turn
        return "↺"
    if mtype in (14, 15):  # sharp left, left
        return "←"
    if mtype in (16, 19, 21, 23):  # slight left, ramp left, exit left, stay left
        return "↖"
    if mtype in (26, 27):  # roundabout enter/exit
        return "↻"
    if mtype in (4, 5, 6):  # destination arrived
        return "🏁"
    return "↑"


def _parse_valhalla_maneuvers(leg: dict[str, Any], shape_offset: int) -> list[RouteManeuver]:
    """Extracts structured turn/exit/freeway-sign maneuvers from a Valhalla trip leg."""
    out: list[RouteManeuver] = []
    for m in leg.get("maneuvers", []):
        mtype = int(m.get("type", 0))
        idx = shape_offset + int(m.get("begin_shape_index", 0))
        instr = str(m.get("instruction") or "").strip()
        s_names = m.get("street_names") or []
        street = str(s_names[0]).strip() if s_names else ""
        sign = m.get("sign") or {}
        exit_nums = sign.get("exit_number_elements") or []
        exit_num = str(exit_nums[0].get("text", "")).strip() if exit_nums else ""
        branches = sign.get("exit_branch_elements") or []
        if not street and branches:
            street = str(branches[0].get("text", "")).strip()
        towards = sign.get("exit_toward_elements") or []
        toward = " / ".join(str(t.get("text", "")).strip() for t in towards[:2] if t.get("text"))
        is_hw = bool(m.get("highway") or m.get("toll") or exit_num or mtype in (18, 19, 20, 21, 25))
        out.append(
            RouteManeuver(
                shape_index=idx,
                mtype=mtype,
                arrow=_maneuver_arrow(mtype),
                instruction=instr,
                street=street,
                exit_num=exit_num,
                toward=toward,
                is_highway=is_hw,
            )
        )
    return out


def _infer_edge_lanes(
    e: dict[str, Any],
    rc: str,
    is_oneway: bool,
    prev_rc: str,
    prev_total: int,
) -> tuple[int, int]:
    """
    Computes realistic carriageway lane counts from Valhalla edge metadata.
    When an OSM way omits `lanes=*` (common on short highway bridges/overpasses), inherits
    matching adjacent road-class lane counts or infers civil-engineering defaults instead of
    dropping a 6-lane Interstate down to 1 lane!
    """
    use = str(e.get("use", "road")).lower()
    raw_lc = e.get("lane_count")
    has_explicit_lc = raw_lc is not None and int(raw_lc) > 0

    if has_explicit_lc:
        fwd_lanes = max(1, int(raw_lc))
    elif use in ("ramp", "turn_channel", "service_other"):
        fwd_lanes = 1
    elif rc == prev_rc and prev_total > 0:
        fwd_lanes = prev_total if is_oneway else max(1, prev_total // 2)
    elif rc == "motorway":
        fwd_lanes = 3 if is_oneway else 2
    elif rc in ("trunk", "primary"):
        fwd_lanes = 2
    else:
        fwd_lanes = 1

    if is_oneway:
        total_lanes = max(1, min(8, fwd_lanes))
    elif rc in ("service_other", "track") and fwd_lanes == 1:
        total_lanes = 1
    else:
        total_lanes = max(2, min(8, fwd_lanes * 2))
    return fwd_lanes, total_lanes


def _trace_leg_attributes(client: httpx.Client, leg_shape_enc: str) -> dict[str, Any]:
    """Calls Valhalla /trace_attributes using walk_or_snap (never fails on multi-waypoint toll junctions!)."""
    attrs_filter = {
        "attributes": [
            "edge.way_id",
            "edge.road_class",
            "edge.use",
            "edge.surface",
            "edge.speed_limit",
            "edge.lane_count",
            "edge.traversability",
            "edge.bridge",
            "edge.tunnel",
            "edge.roundabout",
            "edge.begin_shape_index",
            "edge.end_shape_index",
            "edge.names",
            "edge.drive_on_right",
        ],
        "action": "include",
    }
    for mode in ("walk_or_snap", "map_snap"):
        resp = client.post(
            f"{VALHALLA_URL}/trace_attributes",
            json={
                "encoded_polyline": leg_shape_enc,
                "costing": "auto",
                "shape_match": mode,
                "filters": attrs_filter,
            },
        )
        if resp.status_code == 200:
            return resp.json()
    resp.raise_for_status()
    return {}


def _synthesize_maneuvers_from_edges(edges: list[EdgeMetadata], n_pts: int) -> list[RouteManeuver]:
    """Fallback maneuver builder when compiling directly from polylines without trip maneuvers."""
    out: list[RouteManeuver] = []
    last_name = ""
    for e in edges:
        nm = (e.name or "").strip()
        if nm and nm != last_name:
            is_hw = e.road_class in ("motorway", "trunk")
            out.append(
                RouteManeuver(
                    shape_index=e.begin_index,
                    mtype=1 if not out else 8,
                    arrow="↑",
                    instruction=f"Continue on {nm}" if out else f"Start on {nm}",
                    street=nm,
                    exit_num="",
                    toward="",
                    is_highway=is_hw,
                )
            )
            last_name = nm
    if n_pts > 1:
        out.append(
            RouteManeuver(
                shape_index=n_pts - 1,
                mtype=4,
                arrow="🏁",
                instruction="Finish",
                street=last_name,
                exit_num="",
                toward="",
                is_highway=False,
            )
        )
    return out


def decode_polyline6(encoded: str, precision: int = 6) -> list[tuple[float, float]]:
    """Decodes a Google/Valhalla encoded polyline into [(lat, lon), ...]."""
    inv = 1.0 / (10**precision)
    points: list[tuple[float, float]] = []
    lat = 0
    lon = 0
    i = 0
    n = len(encoded)
    while i < n:
        shift = 0
        result = 0
        while True:
            b = ord(encoded[i]) - 63
            i += 1
            result |= (b & 0x1F) << shift
            shift += 5
            if b < 0x20:
                break
        lat += ~(result >> 1) if (result & 1) else (result >> 1)

        shift = 0
        result = 0
        while True:
            b = ord(encoded[i]) - 63
            i += 1
            result |= (b & 0x1F) << shift
            shift += 5
            if b < 0x20:
                break
        lon += ~(result >> 1) if (result & 1) else (result >> 1)
        points.append((lat * inv, lon * inv))
    return points


def _map_surface(valhalla_surface: str | None) -> int:
    if not valhalla_surface:
        return SURFACE_ASPHALT_SMOOTH
    s = valhalla_surface.lower()
    if s in ("paved_smooth", "paved"):
        return SURFACE_ASPHALT_SMOOTH
    if s in ("paved_rough", "cobblestone"):
        return SURFACE_ASPHALT_ROUGH
    return SURFACE_GRAVEL


_SEARCH_CACHE: dict[str, list[dict[str, Any]]] = {}


def search_places(query: str, limit: int = 6) -> list[dict[str, Any]]:
    """Searches global places/roads via Nominatim with simple in-memory caching."""
    q = query.strip()
    if not q:
        return []
    key = f"{q.lower()}:{limit}"
    if key in _SEARCH_CACHE:
        return _SEARCH_CACHE[key]
    with httpx.Client(timeout=10.0, headers={"User-Agent": USER_AGENT}) as client:
        resp = client.get(
            f"{NOMINATIM_URL}/search",
            params={"q": q, "format": "jsonv2", "limit": str(limit)},
        )
        resp.raise_for_status()
        rows = resp.json()
    results = [
        {
            "name": r.get("display_name", q),
            "lat": float(r["lat"]),
            "lon": float(r["lon"]),
            "type": r.get("type", ""),
        }
        for r in rows
    ]
    if len(_SEARCH_CACHE) > 256:
        _SEARCH_CACHE.clear()
    _SEARCH_CACHE[key] = results
    return results


def _analyze_trip_candidate(
    trip: dict[str, Any],
    tag: str,
    avoid_highways: bool,
) -> dict[str, Any] | None:
    """Extracts road summary, preview polyline, and racing twistiness score from a Valhalla trip."""
    length_km = float(trip["summary"]["length"])
    time_s = float(trip["summary"]["time"])
    if length_km < 0.25 or length_km > 120.0:
        return None

    encoded_legs: list[str] = []
    all_pts: list[tuple[float, float]] = []
    all_maneuvers: list[dict[str, Any]] = []
    street_dist: dict[str, float] = {}
    has_toll = False
    has_highway = False

    for leg in trip.get("legs", []):
        enc = leg["shape"]
        encoded_legs.append(enc)
        pts = decode_polyline6(enc, precision=6)
        offset = len(all_pts) - 1 if (all_pts and pts) else len(all_pts)
        for mv in _parse_valhalla_maneuvers(leg, offset):
            all_maneuvers.append(mv.__dict__)
        if all_pts and pts:
            all_pts.extend(pts[1:])
        else:
            all_pts.extend(pts)
        for m in leg.get("maneuvers", []):
            if m.get("toll"):
                has_toll = True
            if m.get("highway"):
                has_highway = True
            names = m.get("street_names") or []
            if names:
                nm = str(names[0])
                street_dist[nm] = street_dist.get(nm, 0.0) + float(m.get("length", 0.0))

    if len(all_pts) < 3:
        return None

    # Compute real racing twistiness (cumulative heading change deg/km + significant bends)
    cum_turn_deg = 0.0
    bends = 0
    in_bend = False
    prev_bearing: float | None = None
    # Subsample every ~30-50 m along polyline so micro GPS jitter doesn't inflate turn angles
    step = max(1, len(all_pts) // max(20, int(length_km * 28)))
    sub_pts = all_pts[::step]
    if sub_pts[-1] != all_pts[-1]:
        sub_pts.append(all_pts[-1])

    for i in range(1, len(sub_pts)):
        lat1, lon1 = sub_pts[i - 1]
        lat2, lon2 = sub_pts[i]
        dy = lat2 - lat1
        dx = (lon2 - lon1) * math.cos(math.radians(lat1))
        if math.hypot(dx, dy) < 1e-6:
            continue
        brg = math.atan2(dx, dy)
        if prev_bearing is not None:
            diff = abs(math.degrees(math.atan2(math.sin(brg - prev_bearing), math.cos(brg - prev_bearing))))
            cum_turn_deg += diff
            if diff >= 14.0 and not in_bend:
                bends += 1
                in_bend = True
            elif diff < 7.0:
                in_bend = False
        prev_bearing = brg

    deg_per_km = cum_turn_deg / max(0.3, length_km)
    # 0 deg/km = arrow straight; 220+ deg/km = Stelvio / Tail of the Dragon hardcore twisties
    twistiness = int(max(5, min(100, round((deg_per_km / 220.0) * 100.0))))

    primary_road = (
        max(street_dist.items(), key=lambda kv: kv[1])[0]
        if street_dist
        else "Real Road Route"
    )

    # Downsample preview polyline (~240 vertices max for snappy Leaflet drawing)
    p_stride = max(1, len(all_pts) // 240)
    preview = [[round(a, 5), round(b, 5)] for a, b in all_pts[::p_stride]]
    if preview[-1] != [round(all_pts[-1][0], 5), round(all_pts[-1][1], 5)]:
        preview.append([round(all_pts[-1][0], 5), round(all_pts[-1][1], 5)])

    cid = hashlib.sha256("|".join(encoded_legs).encode()).hexdigest()[:12]
    mid = all_pts[len(all_pts) // 2]

    return {
        "id": cid,
        "tag": tag,
        "primaryRoad": primary_road,
        "lengthKm": round(length_km, 2),
        "estMinutes": round(time_s / 60.0, 1),
        "twistiness": twistiness,
        "estBends": bends,
        "hasToll": has_toll,
        "hasHighway": has_highway,
        "avoidHighways": avoid_highways,
        "encodedPolylines": encoded_legs,
        "maneuvers": all_maneuvers,
        "previewCoords": preview,
        "_mid": mid,
    }


# OSRM fallback has no Valhalla polyline. Keep a bounded, server-local copy of
# the exact open-data path rather than silently rerouting a selected preview.
_FALLBACKS: OrderedDict[str, RoutedPath] = OrderedDict()
_FALLBACK_LOCK = Lock()


def _remember_fallback(route: RoutedPath) -> str:
    key = hashlib.sha256(json.dumps([route.waypoints, route.points_latlon]).encode()).hexdigest()[:24]
    with _FALLBACK_LOCK:
        _FALLBACKS[key] = route
        _FALLBACKS.move_to_end(key)
        if len(_FALLBACKS) > 16:
            _FALLBACKS.popitem(last=False)
    return key


def selected_fallback(key: str, waypoints: list[tuple[float, float]]) -> RoutedPath:
    with _FALLBACK_LOCK:
        route = _FALLBACKS.get(key)
    if route is None or route.waypoints != waypoints:
        raise ValueError("Route preview expired or endpoints changed. Preview the route again.")
    return route


def fetch_route_candidates(waypoints: list[tuple[float, float]]) -> list[dict[str, Any]]:
    """
    Fetches up to 3 distinct real-world route options for Waze-style route selection:
    queries Valhalla primary + alternates alongside a parallel twisty-backroads query,
    ranks & deduplicates them, and falls back to OSRM if needed.
    """
    if len(waypoints) < 2:
        raise ValueError("Set both Starting Point (A) and Ending Point (B).")

    locations = []
    for idx, (lat, lon) in enumerate(waypoints):
        loc: dict[str, Any] = {"lat": lat, "lon": lon}
        if 0 < idx < len(waypoints) - 1:
            loc["type"] = "through"
        locations.append(loc)

    def _call_valhalla(alternates: int, avoid_hw: bool) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {
            "locations": locations,
            "costing": "auto",
            "units": "kilometers",
        }
        if alternates > 0:
            payload["alternates"] = alternates
        if avoid_hw:
            payload["costing_options"] = {"auto": {"use_highways": 0.05, "use_tolls": 0.05}}
        with httpx.Client(timeout=18.0, headers={"User-Agent": USER_AGENT}) as client:
            resp = client.post(f"{VALHALLA_URL}/route", json=payload)
            resp.raise_for_status()
            data = resp.json()
        out: list[dict[str, Any]] = []
        primary = _analyze_trip_candidate(
            data["trip"],
            "Twisty Backroad" if avoid_hw else "Fastest Route",
            avoid_hw,
        )
        if primary:
            out.append(primary)
        for i, alt in enumerate(data.get("alternates", [])):
            if "trip" in alt:
                c = _analyze_trip_candidate(alt["trip"], f"Alternate {i + 1}", avoid_hw)
                if c:
                    out.append(c)
        return out

    raw_candidates: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_fast = pool.submit(_call_valhalla, 2, False)
        f_back = pool.submit(_call_valhalla, 0, True)
        for fut in (f_fast, f_back):
            try:
                raw_candidates.extend(fut.result())
            except Exception:
                continue

    # Deduplicate visually identical routes (same midpoint within ~150 m and length within 3%)
    unique: list[dict[str, Any]] = []
    for cand in raw_candidates:
        mid = cand["_mid"]
        is_dup = False
        for existing in unique:
            emid = existing["_mid"]
            d_deg = math.hypot(mid[0] - emid[0], mid[1] - emid[1])
            len_ratio = abs(cand["lengthKm"] - existing["lengthKm"]) / max(0.5, existing["lengthKm"])
            if d_deg < 0.0018 and len_ratio < 0.035:
                is_dup = True
                break
        if not is_dup:
            unique.append(cand)
        if len(unique) >= 3:
            break

    # Fallback to OSRM if Valhalla returned nothing
    if not unique:
        routed = _fetch_via_osrm(waypoints)
        p_stride = max(1, len(routed.points_latlon) // 240)
        preview = [[round(a, 5), round(b, 5)] for a, b in routed.points_latlon[::p_stride]]
        return [
            {
                "id": hashlib.sha256(str(waypoints).encode()).hexdigest()[:12],
                "tag": "Direct Route",
                "fallbackKey": _remember_fallback(routed),
                "primaryRoad": routed.primary_name,
                "lengthKm": round(routed.length_km, 2),
                "estMinutes": round(routed.length_km * 0.9, 1),
                "twistiness": 45,
                "estBends": max(1, int(routed.length_km * 2)),
                "hasToll": False,
                "hasHighway": True,
                "avoidHighways": False,
                "encodedPolylines": [],
                "previewCoords": preview,
            }
        ]

    # Strip internal _mid helper and assign clean motorsport tags
    for idx, c in enumerate(unique):
        c.pop("_mid", None)
        if idx == 0:
            c["tag"] = "Fastest · Motorway" if c["hasHighway"] else "Fastest Route"
        elif c["avoidHighways"] or c["twistiness"] >= unique[0]["twistiness"] + 10:
            c["tag"] = "Twisty Backroad" if not c["hasToll"] else "Scenic Alternate"
        else:
            c["tag"] = f"Alternate Route {idx}"

    return unique


def fetch_route_from_polylines(
    encoded_polylines: list[str],
    waypoints: list[tuple[float, float]],
    cache_dir: Path,
    maneuvers_raw: list[dict[str, Any]] | None = None,
) -> RoutedPath:
    """
    Hydrates an exact pre-selected Waze candidate's polyline6 legs with full per-edge OSM
    metadata (lanes, one-way, bridges, tunnels, surfaces) via Valhalla trace_attributes.
    """
    route_cache_dir = cache_dir / "routes"
    route_cache_dir.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(
        json.dumps({"v": 4, "p": encoded_polylines, "m": bool(maneuvers_raw)}).encode()
    ).hexdigest()[:16]
    cache_file = route_cache_dir / f"sel_{key}.json"
    if cache_file.exists():
        return _deserialize_routed_path(json.loads(cache_file.read_text(encoding="utf-8")))

    all_points: list[tuple[float, float]] = []
    all_edges: list[EdgeMetadata] = []
    drive_on_right = True
    name_counts: dict[str, int] = {}
    prev_rc = ""
    prev_total_lanes = 0

    with httpx.Client(timeout=20.0, headers={"User-Agent": USER_AGENT}) as client:
        for leg_shape_enc in encoded_polylines:
            leg_pts = decode_polyline6(leg_shape_enc, precision=6)
            offset = len(all_points)
            attrs = _trace_leg_attributes(client, leg_shape_enc)

            if offset > 0 and leg_pts:
                offset -= 1
                all_points.extend(leg_pts[1:])
            else:
                all_points.extend(leg_pts)

            for e in attrs.get("edges", []):
                names = e.get("names") or []
                ename = names[0] if names else ""
                if ename:
                    span = max(1, int(e.get("end_shape_index", 0)) - int(e.get("begin_shape_index", 0)))
                    name_counts[ename] = name_counts.get(ename, 0) + span
                dor = bool(e.get("drive_on_right", True))
                drive_on_right = dor
                rc = str(e.get("road_class", "primary"))
                trav = str(e.get("traversability", "both")).lower()
                is_oneway = trav == "forward"
                fwd_lanes, total_lanes = _infer_edge_lanes(e, rc, is_oneway, prev_rc, prev_total_lanes)
                prev_rc = rc
                prev_total_lanes = total_lanes

                all_edges.append(
                    EdgeMetadata(
                        begin_index=offset + int(e.get("begin_shape_index", 0)),
                        end_index=offset + int(e.get("end_shape_index", 0)),
                        way_id=int(e.get("way_id", 0)),
                        road_class=rc,
                        surface_type=_map_surface(e.get("surface")),
                        lane_count=fwd_lanes,
                        total_lanes=total_lanes,
                        oneway=is_oneway,
                        speed_limit_kmh=float(e.get("speed_limit", 80)),
                        bridge=bool(e.get("bridge", False)),
                        tunnel=bool(e.get("tunnel", False)),
                        roundabout=bool(e.get("roundabout", False)),
                        drive_on_right=dor,
                        name=ename,
                    )
                )

    # Approximate total km from points
    total_km = 0.0
    for i in range(1, len(all_points)):
        lat1, lon1 = all_points[i - 1]
        lat2, lon2 = all_points[i]
        dlat = (lat2 - lat1) * 111.32
        dlon = (lon2 - lon1) * 111.32 * math.cos(math.radians(lat1))
        total_km += math.hypot(dlat, dlon)

    primary_name = (
        max(name_counts.items(), key=lambda kv: kv[1])[0]
        if name_counts
        else "Real Road Stage"
    )
    maneuvers: list[RouteManeuver] = []
    if maneuvers_raw:
        for mr in maneuvers_raw:
            try:
                maneuvers.append(RouteManeuver(**mr))
            except Exception:
                continue
    if not maneuvers:
        maneuvers = _synthesize_maneuvers_from_edges(all_edges, len(all_points))

    routed = RoutedPath(
        points_latlon=all_points,
        edges=all_edges,
        length_km=total_km,
        drive_on_right=drive_on_right,
        primary_name=primary_name,
        source="valhalla-selected",
        waypoints=list(waypoints),
        maneuvers=maneuvers,
    )
    cache_file.write_text(json.dumps(_serialize_routed_path(routed)), encoding="utf-8")
    return routed


def _cache_key(waypoints: list[tuple[float, float]], avoid_highways: bool) -> str:
    payload = json.dumps(
        {"v": 4, "w": [[round(a, 5), round(b, 5)] for a, b in waypoints], "ah": avoid_highways},
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def fetch_route(
    waypoints: list[tuple[float, float]],
    cache_dir: Path,
    avoid_highways: bool = False,
) -> RoutedPath:
    """
    Routes between arbitrary global waypoints using Valhalla + trace_attributes (OSM metadata),
    falling back seamlessly to OSRM if Valhalla is unreachable. Results are cached on disk.
    """
    if len(waypoints) < 2:
        raise ValueError("At least 2 waypoints (start and finish) are required.")

    route_cache_dir = cache_dir / "routes"
    route_cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = route_cache_dir / f"{_cache_key(waypoints, avoid_highways)}.json"

    if cache_file.exists():
        raw = json.loads(cache_file.read_text(encoding="utf-8"))
        return _deserialize_routed_path(raw)

    try:
        routed = _fetch_via_valhalla(waypoints, avoid_highways)
    except ValueError:
        raise
    except Exception:
        try:
            routed = _fetch_via_osrm(waypoints)
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(
                "Could not find a drivable road between those pins. Try placing Start (A) and Finish (B) directly on roads."
            ) from exc

    cache_file.write_text(json.dumps(_serialize_routed_path(routed)), encoding="utf-8")
    return routed


def _fetch_via_valhalla(
    waypoints: list[tuple[float, float]],
    avoid_highways: bool,
) -> RoutedPath:
    locations = []
    for idx, (lat, lon) in enumerate(waypoints):
        loc: dict[str, Any] = {"lat": lat, "lon": lon}
        if 0 < idx < len(waypoints) - 1:
            loc["type"] = "through"
        locations.append(loc)

    costing_options: dict[str, Any] = {}
    if avoid_highways:
        costing_options["auto"] = {"use_highways": 0.15}

    with httpx.Client(timeout=20.0, headers={"User-Agent": USER_AGENT}) as client:
        r_resp = client.post(
            f"{VALHALLA_URL}/route",
            json={
                "locations": locations,
                "costing": "auto",
                "costing_options": costing_options,
                "units": "kilometers",
            },
        )
        r_resp.raise_for_status()
        trip = r_resp.json()["trip"]
        length_km = float(trip["summary"]["length"])
        if length_km > 120.0:
            raise ValueError(
                f"Route is {length_km:.1f} km — please keep stages under 120 km for fast compilation."
            )
        if length_km < 0.25:
            raise ValueError("Route is too short (< 250 m). Place start and finish farther apart.")

        all_points: list[tuple[float, float]] = []
        all_edges: list[EdgeMetadata] = []
        all_maneuvers: list[RouteManeuver] = []
        drive_on_right = True
        name_counts: dict[str, int] = {}
        prev_rc = ""
        prev_total_lanes = 0

        for leg in trip["legs"]:
            leg_shape_enc = leg["shape"]
            leg_pts = decode_polyline6(leg_shape_enc, precision=6)
            offset = len(all_points)

            # Query exact OSM edge attributes via walk_or_snap (handles toll plazas & divided junctions cleanly!)
            attrs = _trace_leg_attributes(client, leg_shape_enc)

            # Stitch consecutive legs without duplicating the junction vertex
            if offset > 0 and leg_pts:
                offset -= 1
                all_points.extend(leg_pts[1:])
            else:
                all_points.extend(leg_pts)

            all_maneuvers.extend(_parse_valhalla_maneuvers(leg, offset))

            for e in attrs.get("edges", []):
                names = e.get("names") or []
                ename = names[0] if names else ""
                if ename:
                    span = max(1, int(e.get("end_shape_index", 0)) - int(e.get("begin_shape_index", 0)))
                    name_counts[ename] = name_counts.get(ename, 0) + span
                dor = bool(e.get("drive_on_right", True))
                drive_on_right = dor
                rc = str(e.get("road_class", "primary"))
                trav = str(e.get("traversability", "both")).lower()
                is_oneway = trav == "forward"
                fwd_lanes, total_lanes = _infer_edge_lanes(e, rc, is_oneway, prev_rc, prev_total_lanes)
                prev_rc = rc
                prev_total_lanes = total_lanes

                all_edges.append(
                    EdgeMetadata(
                        begin_index=offset + int(e.get("begin_shape_index", 0)),
                        end_index=offset + int(e.get("end_shape_index", 0)),
                        way_id=int(e.get("way_id", 0)),
                        road_class=rc,
                        surface_type=_map_surface(e.get("surface")),
                        lane_count=fwd_lanes,
                        total_lanes=total_lanes,
                        oneway=is_oneway,
                        speed_limit_kmh=float(e.get("speed_limit", 80)),
                        bridge=bool(e.get("bridge", False)),
                        tunnel=bool(e.get("tunnel", False)),
                        roundabout=bool(e.get("roundabout", False)),
                        drive_on_right=dor,
                        name=ename,
                    )
                )

        primary_name = (
            max(name_counts.items(), key=lambda kv: kv[1])[0]
            if name_counts
            else "Real Road Stage"
        )
        return RoutedPath(
            points_latlon=all_points,
            edges=all_edges,
            length_km=length_km,
            drive_on_right=drive_on_right,
            primary_name=primary_name,
            source="valhalla",
            waypoints=list(waypoints),
            maneuvers=all_maneuvers,
        )


def _fetch_via_osrm(waypoints: list[tuple[float, float]]) -> RoutedPath:
    coord_str = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in waypoints)
    with httpx.Client(timeout=20.0, headers={"User-Agent": USER_AGENT}) as client:
        resp = client.get(
            f"{OSRM_URL}/route/v1/driving/{coord_str}",
            params={"overview": "full", "geometries": "geojson"},
        )
        resp.raise_for_status()
        data = resp.json()
        route = data["routes"][0]
        length_km = float(route["distance"]) / 1000.0
        if length_km > 120.0:
            raise ValueError(f"Route is {length_km:.1f} km — please keep stages under 120 km.")
        if length_km < 0.25:
            raise ValueError("Route is too short (< 250 m). Place start and finish farther apart.")
        coords = route["geometry"]["coordinates"]
        pts = [(float(lat), float(lon)) for lon, lat in coords]
        edge = EdgeMetadata(
            begin_index=0,
            end_index=max(0, len(pts) - 1),
            way_id=0,
            road_class="primary",
            surface_type=SURFACE_ASPHALT_SMOOTH,
            lane_count=1,
            total_lanes=2,
            oneway=False,
            speed_limit_kmh=80.0,
            bridge=False,
            tunnel=False,
            roundabout=False,
            drive_on_right=True,
            name="OSRM Route",
        )
        return RoutedPath(
            points_latlon=pts,
            edges=[edge],
            length_km=length_km,
            drive_on_right=True,
            primary_name="Real Road Stage",
            source="osrm",
            waypoints=list(waypoints),
        )


def _serialize_routed_path(rp: RoutedPath) -> dict[str, Any]:
    return {
        "points_latlon": rp.points_latlon,
        "edges": [e.__dict__ for e in rp.edges],
        "length_km": rp.length_km,
        "drive_on_right": rp.drive_on_right,
        "primary_name": rp.primary_name,
        "source": rp.source,
        "waypoints": rp.waypoints,
        "maneuvers": [m.__dict__ for m in rp.maneuvers],
    }


def _deserialize_routed_path(raw: dict[str, Any]) -> RoutedPath:
    return RoutedPath(
        points_latlon=[(float(a), float(b)) for a, b in raw["points_latlon"]],
        edges=[EdgeMetadata(**e) for e in raw["edges"]],
        length_km=float(raw["length_km"]),
        drive_on_right=bool(raw.get("drive_on_right", True)),
        primary_name=str(raw.get("primary_name", "Real Road Stage")),
        source=str(raw.get("source", "valhalla")),
        waypoints=[(float(a), float(b)) for a, b in raw.get("waypoints", [])],
        maneuvers=[RouteManeuver(**m) for m in raw.get("maneuvers", [])],
    )
