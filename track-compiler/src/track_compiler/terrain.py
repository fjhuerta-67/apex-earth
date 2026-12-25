"""Non-overlapping 2D world-space topographic heightfield terrain + cKDTree road conformation."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
from scipy.spatial import cKDTree
import shapely
from shapely import unary_union

from .elevation import TerrariumDEM
from .scenery import CompiledScenery
from .spline import CompiledSpline, FLAG_BRIDGE, FLAG_TUNNEL, enu_radii


@dataclass
class CompiledTerrain:
    """Packed non-overlapping topographic terrain mesh + stylized roadside props."""

    positions: np.ndarray  # float32 (V, 3)
    normals: np.ndarray    # float32 (V, 3)
    colors: np.ndarray     # float32 (V, 3) RGB 0..1
    indices: np.ndarray    # uint32 (T * 3,)
    trees: list[dict[str, float]]
    km_posts: list[dict[str, Any]]


def _biome_color(abs_alt_m: np.ndarray, slope_mag: np.ndarray) -> np.ndarray:
    """
    Computes crisp, high-contrast stylized motorsport topographic colors from real elevation & slope:
    - Lowland/valley: lush olive/meadow green
    - Mid-mountain (1500–2400 m): deep pine / chaparral
    - High alpine (> 2600 m): slate/tundra -> snow-dusted ridges > 3150 m
    - Steep slopes (> 26°): warm granite/basalt cliff faces
    """
    n = len(abs_alt_m)
    rgb = np.empty((n, 3), dtype=np.float32)

    t_mid = np.clip((abs_alt_m - 600.0) / 1400.0, 0.0, 1.0)
    t_high = np.clip((abs_alt_m - 2200.0) / 1000.0, 0.0, 1.0)
    t_snow = np.clip((abs_alt_m - 3100.0) / 450.0, 0.0, 1.0)

    r = 0.24 * (1 - t_mid) + 0.18 * t_mid
    g = 0.39 * (1 - t_mid) + 0.31 * t_mid
    b = 0.19 * (1 - t_mid) + 0.17 * t_mid

    r = r * (1 - t_high) + 0.34 * t_high
    g = g * (1 - t_high) + 0.35 * t_high
    b = b * (1 - t_high) + 0.31 * t_high

    rock_t = np.clip((slope_mag - 0.35) / 0.42, 0.0, 1.0)
    r = r * (1 - rock_t) + 0.46 * rock_t
    g = g * (1 - rock_t) + 0.42 * rock_t
    b = b * (1 - rock_t) + 0.37 * rock_t

    snow_t = t_snow * (1.0 - rock_t * 0.6)
    r = r * (1 - snow_t) + 0.86 * snow_t
    g = g * (1 - snow_t) + 0.89 * snow_t
    b = b * (1 - snow_t) + 0.92 * snow_t

    contour = np.abs(((abs_alt_m % 25.0) / 25.0) - 0.5)
    contour_line = np.where(contour > 0.465, 0.89, 1.0)

    rgb[:, 0] = np.clip(r * contour_line, 0.0, 1.0)
    rgb[:, 1] = np.clip(g * contour_line, 0.0, 1.0)
    rgb[:, 2] = np.clip(b * contour_line, 0.0, 1.0)
    return rgb


def _mask_points_in_geoms(geoms: list[Any], xs: np.ndarray, zs: np.ndarray) -> np.ndarray:
    """Fast vectorized C-level Shapely containment mask for terrain vertices."""
    if not geoms or len(xs) == 0:
        return np.zeros(len(xs), dtype=bool)
    try:
        merged = unary_union(geoms)
        if merged.is_empty:
            return np.zeros(len(xs), dtype=bool)
        shapely.prepare(merged)
        return np.asarray(shapely.contains_xy(merged, xs, zs), dtype=bool)
    except Exception:
        return np.zeros(len(xs), dtype=bool)


def build_corridor_terrain(
    spline: CompiledSpline,
    dem: TerrariumDEM,
    longitudinal_step_m: float = 12.0,  # kept for signature compatibility
    scenery: CompiledScenery | None = None,
) -> CompiledTerrain:
    """
    Builds a single, non-overlapping 2D world-space topographic heightfield grid covering
    the entire road corridor + mountain buffer, then conforms grid heights around ALL road
    segments via cKDTree so even 48 stacked hairpins (Passo dello Stelvio) NEVER overlap
    or bury the asphalt!
    """
    _ = longitudinal_step_m
    m_per_lon, m_per_lat = enu_radii(spline.origin_lat)

    # 1. Build spatial index over road centerline (every 2 m) for exact global road clearance
    road_xz = np.column_stack([spline.x, spline.z])
    road_tree = cKDTree(road_xz)
    is_bridge = (spline.flags & FLAG_BRIDGE) != 0
    is_tunnel = (spline.flags & FLAG_TUNNEL) != 0

    # 2. Construct non-overlapping 2D grid covering bounding box + 320 m mountain margin
    pad_m = 320.0
    min_x = float(np.min(spline.x)) - pad_m
    max_x = float(np.max(spline.x)) + pad_m
    min_z = float(np.min(spline.z)) - pad_m
    max_z = float(np.max(spline.z)) + pad_m

    span_x = max(200.0, max_x - min_x)
    span_z = max(200.0, max_z - min_z)
    area = span_x * span_z

    # Pick grid spacing so active corridor stays crisp (~8-22 m) without exceeding ~60k verts
    # For long diagonal highways, we only keep cells within 420 m of the road (sparse corridor culling!)
    corridor_keep_m = 420.0
    # Estimate active corridor area (~length * 840 m) vs full bbox
    est_active_area = min(area, spline.length_m * (corridor_keep_m * 2.0) + pad_m * pad_m * 4.0)
    target_verts = 36000.0
    grid_step = float(np.clip(math.sqrt(est_active_area / target_verts), 7.5, 22.0))

    nx = max(10, int(math.ceil(span_x / grid_step)) + 1)
    nz = max(10, int(math.ceil(span_z / grid_step)) + 1)
    # Hard cap grid dimensions for ultra-long stages
    if nx * nz > 1_800_000:
        scale = math.sqrt((nx * nz) / 1_500_000.0)
        grid_step *= scale
        nx = max(10, int(math.ceil(span_x / grid_step)) + 1)
        nz = max(10, int(math.ceil(span_z / grid_step)) + 1)

    xs = np.linspace(min_x, max_x, nx, dtype=np.float64)
    zs = np.linspace(min_z, max_z, nz, dtype=np.float64)
    gx_full, gz_full = np.meshgrid(xs, zs)  # shape (nz, nx)

    # Query distance from every grid point to nearest road segment
    pts_xz = np.column_stack([gx_full.ravel(), gz_full.ravel()])
    dists, nearest_idx = road_tree.query(pts_xz, workers=-1)
    dists_2d = dists.reshape(nz, nx)
    nearest_2d = nearest_idx.reshape(nz, nx)

    # Keep only active vertices within corridor_keep_m of the road (+ 1-cell border for valid quads)
    active_v = dists_2d <= corridor_keep_m
    # Quad is active if all 4 corner vertices are active
    active_quad = active_v[:-1, :-1] & active_v[:-1, 1:] & active_v[1:, :-1] & active_v[1:, 1:]
    # Mark vertices referenced by at least one active quad
    used_v = np.zeros((nz, nx), dtype=bool)
    used_v[:-1, :-1] |= active_quad
    used_v[:-1, 1:] |= active_quad
    used_v[1:, :-1] |= active_quad
    used_v[1:, 1:] |= active_quad

    # Sample Terrarium DEM ONLY for used vertices (fast even for 50 km diagonal highways!)
    gy_full = np.zeros((nz, nx), dtype=np.float64)
    used_flat = used_v.ravel()
    used_x = gx_full.ravel()[used_flat]
    used_z = gz_full.ravel()[used_flat]
    used_lats = spline.origin_lat - used_z / m_per_lat
    used_lons = spline.origin_lon + used_x / m_per_lon
    dem_alt_used = dem.sample_points(used_lats, used_lons)
    gy_dem_used = dem_alt_used - spline.base_altitude_m

    # Conform terrain smoothly around EVERY road segment (including stacked hairpins!)
    n_idx_used = nearest_2d.ravel()[used_flat]
    d_used = dists_2d.ravel()[used_flat]
    r_y = spline.y[n_idx_used]
    r_hw = spline.half_width[n_idx_used]
    r_bank = spline.banking[n_idx_used]
    r_rx = spline.rx[n_idx_used]
    r_rz = spline.rz[n_idx_used]
    r_bridge = is_bridge[n_idx_used]
    r_tunnel = is_tunnel[n_idx_used]

    # Signed lateral offset from nearest road centerline for banking-accurate shoulder elevation
    dx_r = used_x - spline.x[n_idx_used]
    dz_r = used_z - spline.z[n_idx_used]
    r_hlen = np.maximum(np.hypot(r_rx, r_rz), 1e-6)
    signed_n = (dx_r * r_rx + dz_r * r_rz) / r_hlen
    edge_n = np.clip(signed_n, -(r_hw + 2.5), r_hw + 2.5)
    road_edge_y = r_y + edge_n * np.sin(r_bank)

    # Clear margin: terrain stays strictly BELOW road surface within road_hw + 3.5 m,
    # then smoothly blends into natural DEM over the next 28 m!
    clear_dist = r_hw + 3.5
    blend_width = max(24.0, grid_step * 2.2)
    t_blend = np.clip((d_used - clear_dist) / blend_width, 0.0, 1.0)
    t_blend = t_blend * t_blend * (3.0 - 2.0 * t_blend)  # smoothstep

    # Under-road bed sits 0.75 m below road edge so flat triangles on sharp crests/hairpins never poke through
    bed_y = road_edge_y - 0.75 - 0.03 * np.maximum(0.0, d_used - r_hw)
    gy_conf = bed_y * (1.0 - t_blend) + gy_dem_used * t_blend

    # On bridges: keep terrain down in the gorge underneath the bridge deck
    gy_conf = np.where(r_bridge & (d_used < clear_dist + 12.0), np.minimum(gy_dem_used, road_edge_y - 4.5), gy_conf)
    # On tunnels: keep EVERY triangle touching the road/tunnel bore strictly below the asphalt
    # (a grid quad can span sqrt(2) * grid_step diagonally!), while allowing mountain flanks to
    # rise steeply outside the bore clearance buffer so portals sit nestled in rock cliffs.
    tunnel_clear = r_hw + grid_step * 1.55 + 2.0
    gy_conf = np.where(
        r_tunnel & (d_used >= tunnel_clear) & (d_used < tunnel_clear + 26.0),
        np.maximum(gy_conf, road_edge_y + 5.5),
        gy_conf,
    )

    # Universal safety guard: any vertex whose triangles can touch the road edge or tunnel bore
    # must stay strictly below road_edge_y - 0.65 m so sloping terrain triangles NEVER poke into
    # asphalt shoulders or tunnel walls/portals!
    near_road = d_used < np.where(r_tunnel, tunnel_clear, r_hw + grid_step * 1.35 + 1.2)
    gy_conf = np.where(near_road, np.minimum(gy_conf, road_edge_y - 0.65), gy_conf)

    # Depress terrain cleanly under real ocean/sea & inland lakes/rivers (never affecting roads!)
    ocean_mask = np.zeros(len(used_x), dtype=bool)
    inland_water_mask = np.zeros(len(used_x), dtype=bool)
    if scenery is not None:
        if scenery.has_ocean and scenery.ocean_geoms:
            ocean_mask = _mask_points_in_geoms(scenery.ocean_geoms, used_x, used_z)
            gy_conf = np.where(
                ocean_mask & (~near_road),
                np.minimum(gy_conf, scenery.ocean_level_y - 3.2),
                gy_conf,
            )
        for w_poly, w_y in scenery.inland_water_entries:
            try:
                shapely.prepare(w_poly)
                wm = np.asarray(shapely.contains_xy(w_poly, used_x, used_z), dtype=bool)
                inland_water_mask |= wm
                gy_conf = np.where(
                    wm & (~near_road),
                    np.minimum(gy_conf, w_y - 1.5),
                    gy_conf,
                )
            except Exception:
                continue

    # Multi-switchback safety pass: on stacked mountain hairpins (e.g. Stelvio), a terrain grid
    # quad can span between an upper hairpin and a lower hairpin 12 m below. Ensure EVERY vertex
    # touching any road segment stays strictly below the LOWEST nearby road segment too!
    sp_step = 3
    sub_xz = road_xz[::sp_step]
    sub_y = spline.y[::sp_step]
    sub_hw = spline.half_width[::sp_step]
    sub_bank = spline.banking[::sp_step]
    sub_tree = cKDTree(sub_xz)
    max_clamp_r = float(np.max(sub_hw)) + grid_step * 1.45 + 1.5
    near_any_idx = np.nonzero(d_used < max_clamp_r)[0]
    if len(near_any_idx) > 0:
        cand_xz = np.column_stack([used_x[near_any_idx], used_z[near_any_idx]])
        ball_hits = sub_tree.query_ball_point(cand_xz, r=max_clamp_r, workers=-1)
        sub_edge_low = sub_y - np.abs(sub_hw * np.sin(sub_bank)) - 0.65
        for loc_i, hits in enumerate(ball_hits):
            if len(hits) <= 1:
                continue
            vi = near_any_idx[loc_i]
            h_arr = np.asarray(hits, dtype=np.int32)
            dx_h = used_x[vi] - sub_xz[h_arr, 0]
            dz_h = used_z[vi] - sub_xz[h_arr, 1]
            dist_h = np.hypot(dx_h, dz_h)
            lim_h = sub_hw[h_arr] + grid_step * 1.25 + 1.0
            m_h = dist_h < lim_h
            if np.any(m_h):
                cap_y = float(np.min(sub_edge_low[h_arr[m_h]]))
                if gy_conf[vi] > cap_y:
                    gy_conf[vi] = cap_y

    gy_full.ravel()[used_flat] = gy_conf

    # Compute smooth vertex normals on the regular 2D grid (accurate Gouraud shading!)
    # dz/dy finite differences in world meters
    dy_dx = np.gradient(gy_full, grid_step, axis=1)
    dy_dz = np.gradient(gy_full, grid_step, axis=0)
    # Normal of y = f(x, z) is normalize(-dy/dx, 1, -dy/dz)
    nx_arr = -dy_dx
    ny_arr = np.ones_like(gy_full)
    nz_arr = -dy_dz
    n_len = np.sqrt(nx_arr * nx_arr + ny_arr * ny_arr + nz_arr * nz_arr)
    nx_arr /= n_len
    ny_arr /= n_len
    nz_arr /= n_len

    # Compact used vertices into dense arrays + triangle index buffer
    vert_id_map = np.full((nz, nx), -1, dtype=np.int32)
    n_verts = int(np.count_nonzero(used_v))
    vert_id_map[used_v] = np.arange(n_verts, dtype=np.int32)

    positions = np.column_stack([
        gx_full[used_v],
        gy_full[used_v],
        gz_full[used_v],
    ]).astype(np.float32)

    normals = np.column_stack([
        nx_arr[used_v],
        ny_arr[used_v],
        nz_arr[used_v],
    ]).astype(np.float32)

    slope_mag = np.sqrt(np.maximum(0.0, 1.0 - np.clip(normals[:, 1], 0.0, 1.0) ** 2))
    abs_alt = positions[:, 1].astype(np.float64) + spline.base_altitude_m
    colors = _biome_color(abs_alt, slope_mag)

    # Tint terrain vertices with real OSM landcover & landuse (beaches, urban grounds, farmland, woods!)
    sand_mask = np.zeros(len(used_x), dtype=bool)
    urban_mask = np.zeros(len(used_x), dtype=bool)
    wood_mask = np.zeros(len(used_x), dtype=bool)
    if scenery is not None:
        sand_mask = _mask_points_in_geoms(scenery.sand_geoms, used_x, used_z)
        urban_mask = _mask_points_in_geoms(scenery.urban_geoms, used_x, used_z)
        wood_mask = _mask_points_in_geoms(scenery.wood_geoms, used_x, used_z)
        farm_mask = _mask_points_in_geoms(scenery.farmland_geoms, used_x, used_z)

        # Coastal shoreline beaches: low-altitude ground right beside the ocean turns warm golden sand
        if scenery.has_ocean:
            coastal_strip = (~ocean_mask) & (abs_alt < 5.5) & (slope_mag < 0.30)
            sand_mask = sand_mask | coastal_strip

        # Apply farmland golden-olive patchwork
        if np.any(farm_mask):
            colors[farm_mask, 0] = colors[farm_mask, 0] * 0.45 + 0.44 * 0.55
            colors[farm_mask, 1] = colors[farm_mask, 1] * 0.45 + 0.46 * 0.55
            colors[farm_mask, 2] = colors[farm_mask, 2] * 0.45 + 0.24 * 0.55

        # Deepen real OSM forest floors
        if np.any(wood_mask):
            colors[wood_mask, 0] *= 0.84
            colors[wood_mask, 1] *= 0.94
            colors[wood_mask, 2] *= 0.84

        # Urban neighborhoods & commercial zones: subtle slate-concrete / manicured ground tone
        if np.any(urban_mask):
            flat_u = urban_mask & (slope_mag < 0.42)
            colors[flat_u, 0] = colors[flat_u, 0] * 0.38 + 0.42 * 0.62
            colors[flat_u, 1] = colors[flat_u, 1] * 0.38 + 0.43 * 0.62
            colors[flat_u, 2] = colors[flat_u, 2] * 0.38 + 0.40 * 0.62

        # Warm golden beach sand & coastal dunes
        if np.any(sand_mask):
            colors[sand_mask, 0] = 0.82
            colors[sand_mask, 1] = 0.74
            colors[sand_mask, 2] = 0.54

        # Underwater seabed / riverbed tint so shallow water edges look turquoise & realistic
        any_water = ocean_mask | inland_water_mask
        if np.any(any_water):
            colors[any_water, 0] = 0.14
            colors[any_water, 1] = 0.26
            colors[any_water, 2] = 0.34

    # Emit 2 CCW upward-facing triangles per active quad
    q_r, q_c = np.nonzero(active_quad)
    v00 = vert_id_map[q_r, q_c].astype(np.uint32)
    v10 = vert_id_map[q_r + 1, q_c].astype(np.uint32)
    v01 = vert_id_map[q_r, q_c + 1].astype(np.uint32)
    v11 = vert_id_map[q_r + 1, q_c + 1].astype(np.uint32)

    # Check winding: +X is col+1 (v01), +Z is row+1 (v10). (v10 - v00) x (v01 - v00) = (+Z) x (+X) = +Y (UP)!
    t1 = np.stack([v00, v10, v01], axis=-1)
    t2 = np.stack([v01, v10, v11], axis=-1)
    indices = np.concatenate([t1, t2], axis=0).ravel().astype(np.uint32)

    # 3. Scatter stylized trees strictly off-road, off-water, off-beach, and clear of real buildings!
    bldg_tree = (
        cKDTree(scenery.building_centers)
        if (scenery is not None and len(scenery.building_centers) > 0)
        else None
    )
    trees: list[dict[str, float]] = []
    rng = np.random.default_rng(42)
    cand_mask = (
        (d_used >= (r_hw + 7.5))
        & (d_used <= 125.0)
        & (~r_bridge)
        & (~r_tunnel)
        & (~ocean_mask)
        & (~inland_water_mask)
        & (~sand_mask)
    )
    cand_idx = np.nonzero(cand_mask)[0]
    if len(cand_idx) > 0:
        rng.shuffle(cand_idx)
        for ci in cand_idx:
            if len(trees) >= 2400:
                break
            alt_c = float(abs_alt[ci])
            if alt_c > 3200.0 or float(slope_mag[ci]) > 0.50:
                continue
            # Keep urban areas lightly treed (yard/park trees) while preserving dense forests!
            if urban_mask[ci] and (not wood_mask[ci]) and rng.random() > 0.22:
                continue
            tx = float(positions[ci, 0] + rng.uniform(-grid_step * 0.35, grid_step * 0.35))
            tz = float(positions[ci, 2] + rng.uniform(-grid_step * 0.35, grid_step * 0.35))
            # Double-check jittered tree stays clear of ALL road curves & real buildings
            d_chk, nr_chk = road_tree.query([tx, tz])
            if float(d_chk) < float(spline.half_width[nr_chk]) + 6.0:
                continue
            if bldg_tree is not None:
                db_chk, _ = bldg_tree.query([tx, tz])
                if float(db_chk) < 11.0:
                    continue
            # Regional flora archetype: 2 = coastal/subtropical palm, 1 = alpine pine, 0 = oak/cypress
            warm_palm_zone = (
                abs(spline.origin_lat) < 44.5
                and alt_c < 450.0
                and ((scenery is not None and scenery.has_ocean) or abs(spline.origin_lat) < 35.5)
            )
            if warm_palm_zone and rng.random() < 0.58:
                tree_kind = 2
            elif alt_c > 1250.0 or (abs(spline.origin_lat) > 45.0 and rng.random() < 0.65):
                tree_kind = 1
            else:
                tree_kind = 0
            trees.append(
                {
                    "x": round(tx, 2),
                    "y": round(float(positions[ci, 1]) - 0.25, 2),
                    "z": round(tz, 2),
                    "s": round(float(rng.uniform(0.75, 1.55)), 2),
                    "pine": 1.0 if tree_kind == 1 else 0.0,
                    "kind": tree_kind,
                }
            )

    # 4. Kilometer marker posts along the right shoulder every 1000 m
    km_posts: list[dict[str, Any]] = []
    n_km = int(spline.length_m // 1000.0)
    for km in range(1, n_km + 1):
        si = int(np.clip(round((km * 1000.0) / spline.sample_spacing_m), 0, len(spline.s) - 1))
        if spline.flags[si] & FLAG_TUNNEL:
            continue
        side = 1.0 if spline.drive_on_right else -1.0
        off = float(spline.half_width[si]) + 2.2
        km_posts.append(
            {
                "km": km,
                "x": round(float(spline.x[si] + spline.rx[si] * side * off), 2),
                "y": round(float(spline.y[si]), 2),
                "z": round(float(spline.z[si] + spline.rz[si] * side * off), 2),
                "yaw": round(math.atan2(float(spline.tx[si]), float(spline.tz[si])), 4),
            }
        )

    return CompiledTerrain(
        positions=positions,
        normals=normals,
        colors=colors,
        indices=indices,
        trees=trees,
        km_posts=km_posts,
    )
