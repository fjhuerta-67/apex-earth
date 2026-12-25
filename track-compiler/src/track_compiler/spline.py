"""WGS84->ENU projection, hairpin-safe C² cubic spline fitting, banking, & auto pacenotes."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
from scipy.interpolate import CubicSpline, PchipInterpolator
from scipy.ndimage import gaussian_filter1d

from .elevation import TerrariumDEM, smooth_road_elevation
from .routing import EdgeMetadata, RoutedPath, SURFACE_ASPHALT_SMOOTH

# Must match packages/physics/src/types.ts
SPLINE_STRIDE = 19
FLAG_BRIDGE = 1 << 0
FLAG_TUNNEL = 1 << 1
FLAG_ROUNDABOUT = 1 << 2
FLAG_GUARDRAIL_LEFT = 1 << 3
FLAG_GUARDRAIL_RIGHT = 1 << 4
FLAG_ONEWAY = 1 << 5
FLAG_LANES_SHIFT = 8  # 4-bit exact total lane count (1..8) stored in bits 8..11

# WGS84 ellipsoid constants
WGS84_A = 6378137.0
WGS84_E2 = 0.00669437999014


@dataclass
class CompiledSpline:
    """Arc-length resampled road geometry ready for 1000 Hz physics & 3D rendering."""

    sample_spacing_m: float
    length_m: float
    origin_lat: float
    origin_lon: float
    base_altitude_m: float
    min_altitude_m: float
    max_altitude_m: float
    max_grade_pct: float
    min_radius_m: float
    corner_count: int
    min_lanes: int
    max_lanes: int
    dominant_lanes: int
    drive_on_right: bool
    is_closed_loop: bool
    # Packed Float32 array: shape (N, 19)
    packed: np.ndarray
    # Unpacked convenience arrays for terrain/scenery generation
    s: np.ndarray
    x: np.ndarray
    y: np.ndarray
    z: np.ndarray
    tx: np.ndarray
    ty: np.ndarray
    tz: np.ndarray
    rx: np.ndarray
    ry: np.ndarray
    rz: np.ndarray
    ux: np.ndarray
    uy: np.ndarray
    uz: np.ndarray
    curvature: np.ndarray
    grade: np.ndarray
    banking: np.ndarray
    half_width: np.ndarray
    surface_type: np.ndarray
    flags: np.ndarray
    lats: np.ndarray
    lons: np.ndarray
    sector_splits_m: list[float]
    pacenotes: list[dict[str, Any]]
    braking_boards: list[dict[str, Any]]
    chevrons: list[dict[str, Any]]
    road_segments: list[dict[str, Any]]
    nav_cues: list[dict[str, Any]]


def enu_radii(lat0_deg: float) -> tuple[float, float]:
    """Returns ellipsoidal (meters_per_deg_lon, meters_per_deg_lat) at origin latitude."""
    lat_rad = math.radians(lat0_deg)
    sin_lat = math.sin(lat_rad)
    cos_lat = math.cos(lat_rad)
    denom = math.sqrt(1.0 - WGS84_E2 * sin_lat * sin_lat)
    r_n = WGS84_A / denom
    r_m = WGS84_A * (1.0 - WGS84_E2) / (denom**3)
    m_per_deg_lon = math.radians(1.0) * r_n * cos_lat
    m_per_deg_lat = math.radians(1.0) * r_m
    return m_per_deg_lon, m_per_deg_lat


def _half_width_from_edge(edge: EdgeMetadata) -> float:
    """Computes true civil-engineering half-width (meters) from real OSM total lane count & road class."""
    total_lanes = max(1, min(8, edge.total_lanes))
    rc = edge.road_class.lower()
    if rc in ("motorway", "trunk"):
        lane_w = 3.65  # Standard Interstate / Autopista 12 ft lane
    elif rc in ("primary", "secondary"):
        lane_w = 3.35
    elif rc in ("tertiary", "unclassified", "residential"):
        lane_w = 3.05
    else:
        lane_w = 2.85
    # Slight minimum drivable width on single-track mountain roads
    return float(np.clip((total_lanes * lane_w) * 0.5, 2.2, 15.5))


def build_compiled_spline(
    routed: RoutedPath,
    dem: TerrariumDEM,
    sample_spacing_m: float = 2.0,
) -> CompiledSpline:
    """
    Compiles raw OSM geographic waypoints & edge metadata into a hairpin-safe C² cubic spline
    with real elevation, bridge/tunnel handling, banking, road widths, and corner pacenotes.
    """
    pts = routed.points_latlon
    n_raw = len(pts)
    if n_raw < 3:
        raise ValueError("Route has fewer than 3 vertices.")

    origin_lat, origin_lon = pts[0]
    m_per_lon, m_per_lat = enu_radii(origin_lat)

    raw_x = np.array([(lon - origin_lon) * m_per_lon for _, lon in pts], dtype=np.float64)
    raw_z = np.array([-(lat - origin_lat) * m_per_lat for lat, _ in pts], dtype=np.float64)

    # Expand per-edge attributes onto raw vertices
    v_half_w = np.full(n_raw, 3.35, dtype=np.float64)
    v_lanes = np.full(n_raw, 2, dtype=np.int32)
    v_oneway = np.zeros(n_raw, dtype=bool)
    v_surface = np.full(n_raw, SURFACE_ASPHALT_SMOOTH, dtype=np.int32)
    v_bridge = np.zeros(n_raw, dtype=bool)
    v_tunnel = np.zeros(n_raw, dtype=bool)
    v_roundabout = np.zeros(n_raw, dtype=bool)
    v_speed = np.full(n_raw, 80.0, dtype=np.float64)
    # 0 = motorway/trunk (smooth <= 6.8%), 1 = primary/secondary (<= 9.5%), 2 = local/mountain (<= 13.8%)
    v_rc_code = np.full(n_raw, 1, dtype=np.int32)
    v_road_names: list[str] = [routed.primary_name or "Real Road"] * n_raw
    v_road_classes: list[str] = ["primary"] * n_raw

    for e in routed.edges:
        a = max(0, min(n_raw - 1, e.begin_index))
        b = max(a, min(n_raw - 1, e.end_index))
        hw = _half_width_from_edge(e)
        v_half_w[a : b + 1] = hw
        v_lanes[a : b + 1] = max(1, min(8, e.total_lanes))
        if e.oneway:
            v_oneway[a : b + 1] = True
        v_surface[a : b + 1] = e.surface_type
        if e.bridge:
            v_bridge[a : b + 1] = True
        if e.tunnel:
            v_tunnel[a : b + 1] = True
        if e.roundabout:
            v_roundabout[a : b + 1] = True
        v_speed[a : b + 1] = max(30.0, e.speed_limit_kmh)
        rc_l = e.road_class.lower()
        rc_code = 0 if rc_l in ("motorway", "trunk") else (1 if rc_l in ("primary", "secondary") else 2)
        v_rc_code[a : b + 1] = rc_code
        ename = (e.name or "").strip()
        for vi in range(a, b + 1):
            v_road_classes[vi] = rc_l
            if ename:
                v_road_names[vi] = ename

    # Deduplicate consecutive near-identical GPS points (< 1.2 m)
    keep = [0]
    raw_to_keep = np.zeros(n_raw, dtype=np.int64)
    for i in range(1, n_raw):
        if math.hypot(raw_x[i] - raw_x[keep[-1]], raw_z[i] - raw_z[keep[-1]]) >= 1.2:
            keep.append(i)
        raw_to_keep[i] = len(keep) - 1
    if keep[-1] != n_raw - 1:
        keep.append(n_raw - 1)
        raw_to_keep[n_raw - 1] = len(keep) - 1
    idx = np.array(keep, dtype=np.int64)

    kx = raw_x[idx]
    kz = raw_z[idx]
    k_hw = v_half_w[idx]
    k_lanes = v_lanes[idx]
    k_oneway = v_oneway[idx]
    k_surf = v_surface[idx]
    k_bridge = v_bridge[idx]
    k_tunnel = v_tunnel[idx]
    k_round = v_roundabout[idx]
    k_speed = v_speed[idx]
    k_rc_code = v_rc_code[idx]
    k_names = [v_road_names[int(i)] for i in idx]
    k_classes = [v_road_classes[int(i)] for i in idx]

    # Cumulative chord arc length along raw road
    seg_len = np.hypot(np.diff(kx), np.diff(kz))
    s_raw = np.concatenate([[0.0], np.cumsum(seg_len)])
    total_len = float(s_raw[-1])
    if total_len < 150.0:
        raise ValueError("Route length after projection is under 150 m.")

    # Step 1: PCHIP interpolation to uniform 2 m samples (ZERO overshoot on tight 180° hairpins!)
    n_samples = int(math.floor(total_len / sample_spacing_m)) + 1
    s = np.linspace(0.0, (n_samples - 1) * sample_spacing_m, n_samples, dtype=np.float64)

    pchip_x = PchipInterpolator(s_raw, kx)
    pchip_z = PchipInterpolator(s_raw, kz)
    x_u = pchip_x(s)
    z_u = pchip_z(s)

    # Step 2: Light Gaussian smoothing (~sigma = 3.5 m) removes polygonal OSM node kinks while
    # faithfully preserving tight 12–15 m hairpin apexes (like Passo dello Stelvio!)
    sigma_samples = 3.2 / sample_spacing_m
    x_s = gaussian_filter1d(x_u, sigma=sigma_samples, mode="nearest")
    z_s = gaussian_filter1d(z_u, sigma=sigma_samples, mode="nearest")
    # Pin exact endpoints
    x_s[0], z_s[0] = x_u[0], z_u[0]
    x_s[-1], z_s[-1] = x_u[-1], z_u[-1]

    # Re-parameterize cleanly by exact arc length after smoothing & fit C² CubicSpline
    ds_smooth = np.hypot(np.diff(x_s), np.diff(z_s))
    s_smooth = np.concatenate([[0.0], np.cumsum(ds_smooth)])
    final_len = float(s_smooth[-1])
    n_final = int(math.floor(final_len / sample_spacing_m)) + 1
    s_final = np.linspace(0.0, (n_final - 1) * sample_spacing_m, n_final, dtype=np.float64)

    cs_x = CubicSpline(s_smooth, x_s)
    cs_z = CubicSpline(s_smooth, z_s)
    x = cs_x(s_final)
    z = cs_z(s_final)
    dx_ds = cs_x(s_final, 1)
    dz_ds = cs_z(s_final, 1)
    d2x_ds2 = cs_x(s_final, 2)
    d2z_ds2 = cs_z(s_final, 2)

    # Map OSM edge attributes to uniform arc-length samples via nearest raw s
    s_ratio = np.clip(s_final * (total_len / max(1.0, final_len)), 0.0, total_len)
    raw_idx = np.clip(np.searchsorted(s_raw, s_ratio, side="right") - 1, 0, len(s_raw) - 1)
    half_width = gaussian_filter1d(k_hw[raw_idx], sigma=8.0 / sample_spacing_m, mode="nearest")
    lanes = k_lanes[raw_idx]
    is_oneway = k_oneway[raw_idx]
    surface_type = k_surf[raw_idx]
    is_bridge = k_bridge[raw_idx]
    is_tunnel = k_tunnel[raw_idx]
    is_roundabout = k_round[raw_idx]
    speed_kmh = k_speed[raw_idx]
    rc_code_arr = k_rc_code[raw_idx]

    # Step 3: Back-project smoothed (x, z) -> (lat, lon) and sample real global Terrarium DEM
    lats = origin_lat - z / m_per_lat
    lons = origin_lon + x / m_per_lon
    raw_alt_m = dem.sample_points(lats, lons)
    smooth_alt_m = smooth_road_elevation(
        s_final, raw_alt_m, is_bridge, is_tunnel, sample_spacing_m, road_class_code=rc_code_arr
    )

    base_alt_m = float(smooth_alt_m[0])
    y = smooth_alt_m - base_alt_m

    cs_y = CubicSpline(s_final, y)
    dy_ds = cs_y(s_final, 1)
    grade = np.clip(dy_ds, -0.24, 0.24)

    # Step 4: Unit tangent T(s), horizontal curvature κ(s), and civil-engineering superelevation
    t_len = np.sqrt(dx_ds * dx_ds + dy_ds * dy_ds + dz_ds * dz_ds)
    t_len = np.maximum(t_len, 1e-8)
    tx = dx_ds / t_len
    ty = dy_ds / t_len
    tz = dz_ds / t_len

    # Signed horizontal curvature: positive = turning RIGHT (+X when heading -Z)
    horiz_spd = np.maximum(np.hypot(dx_ds, dz_ds), 1e-6)
    curvature = (dx_ds * d2z_ds2 - dz_ds * d2x_ds2) / (horiz_spd**3)
    curvature = np.clip(curvature, -0.14, 0.14)  # min radius ~7 m

    # Superelevation (banking): right turn (κ > 0) lowers right edge -> negative bankingRad
    # Scaled smoothly by curvature & design speed, capped at +/- 6.8 degrees (0.118 rad)
    v_design = np.clip(speed_kmh / 3.6, 12.0, 32.0)
    raw_bank = -np.clip(curvature * (v_design**2) / 9.81 * 0.22, -0.118, 0.118)
    # Zero banking on roundabouts & smooth transition ramps
    raw_bank = np.where(is_roundabout, 0.0, raw_bank)
    banking = gaussian_filter1d(raw_bank, sigma=14.0 / sample_spacing_m, mode="nearest")

    # Orthonormal road right R(s) and road surface normal U(s) incorporating grade + banking
    # Flat horizontal right vector = normalize(T x WorldUp(0,1,0)) = (-tz, 0, tx) / hypot(tx, tz)
    h_norm = np.maximum(np.hypot(tx, tz), 1e-8)
    r0x = -tz / h_norm
    r0z = tx / h_norm
    # Flat road-perpendicular up vector: U0 = R0 x T
    u0x = -r0z * ty
    u0y = r0z * tx - r0x * tz
    u0z = r0x * ty
    u0_len = np.maximum(np.sqrt(u0x * u0x + u0y * u0y + u0z * u0z), 1e-8)
    u0x /= u0_len
    u0y /= u0_len
    u0z /= u0_len

    # Rotate (R0, U0) around tangent T by banking angle:
    # R = cos(b)*R0 + sin(b)*U0,  U = -sin(b)*R0 + cos(b)*U0
    cos_b = np.cos(banking)
    sin_b = np.sin(banking)
    rx = cos_b * r0x + sin_b * u0x
    ry = sin_b * u0y
    rz = cos_b * r0z + sin_b * u0z
    ux = -sin_b * r0x + cos_b * u0x
    uy = cos_b * u0y
    uz = -sin_b * r0z + cos_b * u0z

    # Flags bitmask (bridges, tunnels, guardrails, one-way flag, and 4-bit exact lane count in bits 8..11)
    flags = np.zeros(n_final, dtype=np.int32)
    flags |= np.where(is_bridge, FLAG_BRIDGE, 0)
    flags |= np.where(is_tunnel, FLAG_TUNNEL, 0)
    flags |= np.where(is_roundabout, FLAG_ROUNDABOUT, 0)
    flags |= np.where((curvature > 0.0045) | is_bridge, FLAG_GUARDRAIL_LEFT, 0)
    flags |= np.where((curvature < -0.0045) | is_bridge, FLAG_GUARDRAIL_RIGHT, 0)
    flags |= np.where(is_oneway, FLAG_ONEWAY, 0)
    flags |= (np.clip(lanes, 1, 8).astype(np.int32) << FLAG_LANES_SHIFT)

    # Check if start & finish are close enough to form a closed loop
    end_dist = math.hypot(float(x[-1] - x[0]), float(z[-1] - z[0]))
    is_closed_loop = end_dist < 35.0 and final_len > 400.0

    # Pack into Float32Array stride 19 matching packages/physics/src/types.ts
    packed = np.zeros((n_final, SPLINE_STRIDE), dtype=np.float32)
    packed[:, 0] = s_final
    packed[:, 1] = x
    packed[:, 2] = y
    packed[:, 3] = z
    packed[:, 4] = tx
    packed[:, 5] = ty
    packed[:, 6] = tz
    packed[:, 7] = rx
    packed[:, 8] = ry
    packed[:, 9] = rz
    packed[:, 10] = ux
    packed[:, 11] = uy
    packed[:, 12] = uz
    packed[:, 13] = curvature
    packed[:, 14] = grade
    packed[:, 15] = banking
    packed[:, 16] = half_width
    packed[:, 17] = surface_type
    packed[:, 18] = flags

    # Generate rally-style corner pacenotes, braking boards, and apex chevron markers from κ(s)
    pacenotes, braking_boards, chevrons = _generate_corners_and_signage(
        s_final, curvature, grade, half_width, x, y, z, tx, tz, rx, rz, is_tunnel
    )

    # Build run-length road-name segments for live HUD "Current Road" display
    road_segments: list[dict[str, Any]] = []
    if n_final > 0:
        cur_name = k_names[int(raw_idx[0])]
        cur_cls = k_classes[int(raw_idx[0])]
        cur_lanes = int(lanes[0])
        seg_start = 0.0
        for i in range(1, n_final):
            nm_i = k_names[int(raw_idx[i])]
            ln_i = int(lanes[i])
            if nm_i != cur_name or ln_i != cur_lanes:
                road_segments.append({
                    "startS": round(seg_start, 1),
                    "endS": round(float(s_final[i]), 1),
                    "name": cur_name,
                    "roadClass": cur_cls,
                    "lanes": cur_lanes,
                })
                cur_name = nm_i
                cur_cls = k_classes[int(raw_idx[i])]
                cur_lanes = ln_i
                seg_start = float(s_final[i])
        road_segments.append({
            "startS": round(seg_start, 1),
            "endS": round(final_len, 1),
            "name": cur_name,
            "roadClass": cur_cls,
            "lanes": cur_lanes,
        })

    # Build 3D real turn/exit/freeway navigation signs & HUD turn-by-turn cues from Valhalla maneuvers!
    nav_cues = _build_nav_cues(
        routed=routed,
        raw_to_keep=raw_to_keep,
        s_raw=s_raw,
        total_len=total_len,
        final_len=final_len,
        sample_spacing_m=sample_spacing_m,
        s_final=s_final,
        x=x, y=y, z=z,
        tx=tx, tz=tz,
        rx=rx, ry=ry, rz=rz,
        half_width=half_width,
        lanes=lanes,
        is_oneway=is_oneway,
        is_tunnel=is_tunnel,
        drive_on_right=routed.drive_on_right,
        road_segments=road_segments,
    )

    sector_splits = [
        round(final_len / 3.0, 1),
        round((2.0 * final_len) / 3.0, 1),
        round(final_len - 12.0, 1),
    ]

    abs_curv = np.abs(curvature)
    max_curv = float(np.max(abs_curv)) if n_final > 0 else 0.0
    min_radius = round(1.0 / max_curv, 1) if max_curv > 1e-4 else 9999.0

    vals, counts = np.unique(lanes, return_counts=True)
    dominant_lanes = int(vals[int(np.argmax(counts))]) if len(vals) > 0 else 2

    return CompiledSpline(
        sample_spacing_m=sample_spacing_m,
        length_m=round(final_len, 2),
        origin_lat=origin_lat,
        origin_lon=origin_lon,
        base_altitude_m=round(base_alt_m, 1),
        min_altitude_m=round(float(np.min(smooth_alt_m)), 1),
        max_altitude_m=round(float(np.max(smooth_alt_m)), 1),
        max_grade_pct=round(float(np.max(np.abs(grade))) * 100.0, 1),
        min_radius_m=min_radius,
        corner_count=len(pacenotes),
        min_lanes=int(np.min(lanes)),
        max_lanes=int(np.max(lanes)),
        dominant_lanes=dominant_lanes,
        drive_on_right=routed.drive_on_right,
        is_closed_loop=is_closed_loop,
        packed=packed,
        s=s_final,
        x=x,
        y=y,
        z=z,
        tx=tx,
        ty=ty,
        tz=tz,
        rx=rx,
        ry=ry,
        rz=rz,
        ux=ux,
        uy=uy,
        uz=uz,
        curvature=curvature,
        grade=grade,
        banking=banking,
        half_width=half_width,
        surface_type=surface_type,
        flags=flags,
        lats=lats,
        lons=lons,
        sector_splits_m=sector_splits,
        pacenotes=pacenotes,
        braking_boards=braking_boards,
        chevrons=chevrons,
        road_segments=road_segments,
        nav_cues=nav_cues,
    )


def _severity_from_radius(radius_m: float) -> int:
    if radius_m < 24:
        return 1
    if radius_m < 48:
        return 2
    if radius_m < 85:
        return 3
    if radius_m < 135:
        return 4
    if radius_m < 200:
        return 5
    return 6


def _generate_corners_and_signage(
    s: np.ndarray,
    curvature: np.ndarray,
    grade: np.ndarray,
    half_width: np.ndarray,
    x: np.ndarray,
    y: np.ndarray,
    z: np.ndarray,
    tx: np.ndarray,
    tz: np.ndarray,
    rx: np.ndarray,
    rz: np.ndarray,
    is_tunnel: np.ndarray,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Detects every real corner from curvature κ(s) and produces:
    - Rally pacenotes ("Hairpin Right, -7% Downhill", "3 Left Tightens")
    - Distance braking boards (150m / 100m / 50m) ahead of heavy braking corners (sev <= 3)
    - High-contrast yellow/black chevron boards along the outside of sharp bends
    """
    pacenotes: list[dict[str, Any]] = []
    braking_boards: list[dict[str, Any]] = []
    chevrons: list[dict[str, Any]] = []

    n = len(s)
    k_smooth = gaussian_filter1d(curvature, sigma=4.0)
    thresh = 1.0 / 260.0  # Detect corners tighter than R = 260 m

    i = 5
    last_corner_end_s = -100.0
    while i < n - 5:
        if abs(k_smooth[i]) >= thresh:
            sign = 1 if k_smooth[i] > 0 else -1
            start_i = i
            while i < n - 5 and k_smooth[i] * sign >= thresh * 0.65:
                i += 1
            end_i = i - 1
            arc_m = float(s[end_i] - s[start_i])
            if arc_m < 14.0:
                continue

            seg_k = np.abs(k_smooth[start_i : end_i + 1])
            peak_rel = int(np.argmax(seg_k))
            peak_i = start_i + peak_rel
            peak_k = float(seg_k[peak_rel])
            radius_m = 1.0 / max(peak_k, 1e-5)
            sev = _severity_from_radius(radius_m)

            # Check whether corner tightens or opens in its second half
            mid = (start_i + end_i) // 2
            first_half_k = float(np.max(np.abs(k_smooth[start_i : mid + 1])))
            second_half_k = float(np.max(np.abs(k_smooth[mid : end_i + 1])))
            modifier = ""
            if second_half_k > first_half_k * 1.32 and sev <= 4:
                modifier = " Tightens"
            elif first_half_k > second_half_k * 1.38 and sev <= 4:
                modifier = " Opens"
            elif arc_m > 130.0:
                modifier = " Long"

            avg_grade_pct = float(np.mean(grade[start_i : end_i + 1])) * 100.0
            grade_str = ""
            if avg_grade_pct <= -4.5:
                grade_str = f" · {avg_grade_pct:.0f}% Down"
            elif avg_grade_pct >= 4.5:
                grade_str = f" · +{avg_grade_pct:.0f}% Up"

            dir_char = "R" if sign > 0 else "L"
            dir_word = "Right" if sign > 0 else "Left"
            label = f"Hairpin {dir_word}" if sev == 1 else f"{sev} {dir_word}"
            text = f"{label}{modifier}{grade_str}"

            pacenotes.append(
                {
                    "s": round(float(s[start_i]), 1),
                    "apexS": round(float(s[peak_i]), 1),
                    "severity": sev,
                    "direction": dir_char,
                    "text": text,
                    "radiusM": round(radius_m, 1),
                    "gradePct": round(avg_grade_pct, 1),
                }
            )

            # Place 150/100/50 m braking boards on straight approaches before heavy corners (sev <= 3)
            if sev <= 3 and (s[start_i] - last_corner_end_s) > 130.0:
                for dist_m in (150, 100, 50):
                    b_s = float(s[start_i]) - dist_m
                    if b_s < 40.0:
                        continue
                    bi = int(np.clip(round(b_s / 2.0), 0, n - 1))
                    if is_tunnel[bi]:
                        continue
                    # Place on outer side of upcoming corner (left side for right turn, right for left)
                    side = -sign
                    off = float(half_width[bi]) + 2.4
                    braking_boards.append(
                        {
                            "x": round(float(x[bi] + rx[bi] * side * off), 2),
                            "y": round(float(y[bi]), 2),
                            "z": round(float(z[bi] + rz[bi] * side * off), 2),
                            "yaw": round(math.atan2(float(tx[bi]), float(tz[bi])), 4),
                            "dist": dist_m,
                        }
                    )

            # Place yellow/black apex chevron boards along outside of sharp corners (sev <= 4)
            if sev <= 4:
                side = -sign
                step_idx = max(4, int(round((14.0 if sev <= 2 else 22.0) / 2.0)))
                for ci in range(start_i, end_i + 1, step_idx):
                    if is_tunnel[ci]:
                        continue
                    off = float(half_width[ci]) + 2.1
                    chevrons.append(
                        {
                            "x": round(float(x[ci] + rx[ci] * side * off), 2),
                            "y": round(float(y[ci]), 2),
                            "z": round(float(z[ci] + rz[ci] * side * off), 2),
                            "yaw": round(math.atan2(float(tx[ci]), float(tz[ci])), 4),
                            "dir": sign,
                        }
                    )

            last_corner_end_s = float(s[end_i])
        else:
            i += 1

    return pacenotes, braking_boards, chevrons


def _build_nav_cues(
    routed: RoutedPath,
    raw_to_keep: np.ndarray,
    s_raw: np.ndarray,
    total_len: float,
    final_len: float,
    sample_spacing_m: float,
    s_final: np.ndarray,
    x: np.ndarray,
    y: np.ndarray,
    z: np.ndarray,
    tx: np.ndarray,
    tz: np.ndarray,
    rx: np.ndarray,
    ry: np.ndarray,
    rz: np.ndarray,
    half_width: np.ndarray,
    lanes: np.ndarray,
    is_oneway: np.ndarray,
    is_tunnel: np.ndarray,
    drive_on_right: bool,
    road_segments: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    Maps real Valhalla turn/exit maneuvers onto exact 3D advance overhead gantries, street-name signs,
    intersection turn-arrow markers, and periodic highway confirmation shields so drivers always know
    what road they are on and where to turn.
    """
    n = len(s_final)
    if n < 5:
        return []
    scale_s = final_len / max(1.0, total_len)
    cues: list[dict[str, Any]] = []
    side_default = 1.0 if drive_on_right else -1.0

    def _pose_at(s_pos: float, gantry: bool, side_override: float = 0.0) -> dict[str, Any] | None:
        si = int(np.clip(round(s_pos / max(0.5, sample_spacing_m)), 0, n - 1))
        if is_tunnel[si]:
            return None
        hw_i = float(half_width[si])
        yaw_i = math.atan2(float(tx[si]), float(tz[si]))
        if gantry:
            px, py, pz = float(x[si]), float(y[si]), float(z[si])
        else:
            side = side_override if side_override != 0.0 else side_default
            off = hw_i + 2.35
            px = float(x[si]) + float(rx[si]) * side * off
            py = float(y[si]) + float(ry[si]) * side * off
            pz = float(z[si]) + float(rz[si]) * side * off
        return {
            "x": round(px, 2),
            "y": round(py, 2),
            "z": round(pz, 2),
            "yaw": round(yaw_i, 4),
            "hw": round(hw_i, 2),
            "gantry": gantry,
        }

    prev_s = 0.0
    for mv in routed.maneuvers:
        raw_i = int(np.clip(mv.shape_index, 0, len(raw_to_keep) - 1))
        keep_i = int(raw_to_keep[raw_i])
        s_turn = float(np.clip(s_raw[keep_i] * scale_s, 0.0, final_len))
        si = int(np.clip(round(s_turn / max(0.5, sample_spacing_m)), 0, n - 1))

        # Place advance sign ~65-140 m before turn/exit (closer on tight city blocks)
        is_hw = bool(mv.is_highway or is_oneway[si] or lanes[si] >= 4)
        lead_m = 135.0 if is_hw else 75.0
        if s_turn < 25.0:
            sign_s = min(final_len - 10.0, 28.0)  # Starting road-name confirmation sign right ahead!
        else:
            gap = max(18.0, s_turn - prev_s)
            sign_s = max(18.0, s_turn - min(lead_m, gap * 0.65))

        is_turn = mv.arrow in ("→", "←", "↗", "↖", "↻", "↺")
        sign_gantry = bool(is_hw and (mv.exit_num or mv.toward or lanes[si] >= 3 or s_turn < 25.0))
        sign_pos = _pose_at(sign_s, gantry=sign_gantry)

        turn_pos = None
        if is_turn and s_turn > 20.0 and s_turn < final_len - 10.0:
            # Put high-visibility directional arrow on the OUTER corner so it faces approaching driver!
            turn_dir = 1.0 if mv.arrow in ("→", "↗") else -1.0
            outer_side = -turn_dir
            tp = _pose_at(max(5.0, s_turn - 6.0), gantry=False, side_override=outer_side)
            if tp is not None:
                tp["dir"] = int(turn_dir)
                turn_pos = tp

        label = mv.street or mv.toward or (mv.instruction[:28] if mv.instruction else "")
        cues.append({
            "s": round(s_turn, 1),
            "signS": round(sign_s, 1),
            "arrow": mv.arrow,
            "street": label,
            "exitNum": mv.exit_num,
            "toward": mv.toward,
            "instruction": mv.instruction or f"{mv.arrow} {label}".strip(),
            "isHighway": is_hw,
            "signPos": sign_pos,
            "turnPos": turn_pos,
        })
        prev_s = s_turn

    # Add periodic road-name confirmation signs every ~2.2 km along long unbroken stretches!
    existing_sign_s = [c["signS"] for c in cues if c.get("signPos")]
    for seg in road_segments:
        seg_len = float(seg["endS"]) - float(seg["startS"])
        nm = str(seg.get("name") or "").strip()
        if not nm or nm in ("Real Road", "OSRM Route") or seg_len < 1600.0:
            continue
        cursor = float(seg["startS"]) + 1100.0
        while cursor < float(seg["endS"]) - 500.0:
            if all(abs(cursor - es) > 750.0 for es in existing_sign_s):
                si = int(np.clip(round(cursor / max(0.5, sample_spacing_m)), 0, n - 1))
                gantry = bool(is_oneway[si] or lanes[si] >= 4)
                pos = _pose_at(cursor, gantry=gantry)
                if pos is not None:
                    rem_km = max(0.1, (final_len - cursor) / 1000.0)
                    cues.append({
                        "s": round(cursor, 1),
                        "signS": round(cursor, 1),
                        "arrow": "↑",
                        "street": nm,
                        "exitNum": "",
                        "toward": f"{rem_km:.1f} KM TO FINISH",
                        "instruction": f"Continue on {nm}",
                        "isHighway": gantry,
                        "isConfirm": True,
                        "signPos": pos,
                        "turnPos": None,
                    })
                    existing_sign_s.append(cursor)
            cursor += 2200.0

    cues.sort(key=lambda c: c["s"])
    return cues
