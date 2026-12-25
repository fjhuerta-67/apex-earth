"""Original banked, metre-scale road meshes in the compiler's east/up/south frame."""

from __future__ import annotations

import numpy as np

from .ac_kn5 import MeshSpec
from .spline import (
    FLAG_BRIDGE, FLAG_GUARDRAIL_LEFT, FLAG_GUARDRAIL_RIGHT,
    FLAG_LANES_SHIFT, FLAG_ONEWAY, FLAG_TUNNEL, SPLINE_STRIDE,
)

Mesh = tuple[str, str, np.ndarray, np.ndarray, np.ndarray | None] | MeshSpec
COLORS: dict[str, tuple[int, int, int]] = {}
_UP = np.array([0., 1., 0.])


def _cross_y(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return a[..., 2] * b[..., 0] - a[..., 0] * b[..., 2]


def _sections(spline: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return banked cross axes, inside wall distances and true course reversals."""
    if spline.ndim != 2 or spline.shape[1] != SPLINE_STRIDE or len(spline) < 2:
        raise ValueError("A road requires at least two 19-float spline samples")
    s = spline[:, 0]
    if not np.isfinite(spline).all() or np.any(np.diff(s) <= 0) or np.any(spline[:, 16] < 1):
        raise ValueError("Invalid spline coordinates, distance or road width")
    delta = np.diff(spline[:, 1:4], axis=0)
    length = np.hypot(delta[:, 0], delta[:, 2])
    if np.any(length < 1e-4):
        raise ValueError("Coincident centerline samples")
    right = spline[:, 7:10].copy()
    reverse = np.sum(right[:-1] * right[1:], axis=1) < -0.995
    # At a kink the cubic tangent can run almost parallel to a cross section.
    # Use the bisector of the two actual pavement chords there; retain banking.
    chord = np.column_stack((-delta[:, 2], delta[:, 0])) / length[:, None]
    bisector = chord[:-1] + chord[1:]
    bisector /= np.maximum(np.linalg.norm(bisector, axis=1, keepdims=True), 1e-10)
    axis = right[1:-1, ::2]
    horizontal = np.linalg.norm(axis, axis=1)
    kink = (np.sum(axis * bisector, axis=1) < 0.9999 * horizontal) & ~reverse[:-1] & ~reverse[1:]
    axis[kink] = bisector[kink] * horizontal[kink, None]

    # The exact reversal of a retraced road has no forward quad. Flare the
    # approaches into a common turning apron instead of crossing the barriers.
    widths = np.repeat(spline[:, 16:17] + 1.30, 2, axis=1)
    for i in np.flatnonzero(reverse):
        widths = np.maximum(widths, 8.0 - 0.38 * np.abs(s - s[i])[:, None])

    # A strip folds when successive cross axes intersect inside its outer edge.
    # Solve both intersections from the chords, not the compiler's clipped
    # curvature. Shorten only the inside of each bend and taper into it.
    turn = _cross_y(right[:-1], right[1:])
    start = _cross_y(right[1:], delta)
    end = _cross_y(right[:-1], delta)
    if np.any((np.minimum(start, end) <= 0) & ~reverse):
        raise ValueError("Road cross section does not face the next sample")
    for side, width in zip((-1, 1), widths.T):
        inner = (side * turn < -1e-6) & ~reverse
        scale = 0.94 / np.maximum(np.abs(turn[inner]), 1e-6)
        width[:-1][inner] = np.minimum(width[:-1][inner], start[inner] * scale)
        width[1:][inner] = np.minimum(width[1:][inner], end[inner] * scale)
        slope = 0.38 * s
        width[:] = np.minimum.accumulate(width - slope) + slope
        width[:] = np.minimum.accumulate((width + slope)[::-1])[::-1] - slope
    return right, widths, reverse


def road_limits(spline: np.ndarray) -> np.ndarray:
    """Positive distances in metres to left and right wall faces, shape (N, 2)."""
    return _sections(np.asarray(spline, dtype=np.float64))[1]


def _grid(name: str, material: str, points: np.ndarray, *, flip: bool = False,
          active: np.ndarray | None = None, uv: np.ndarray | None = None) -> Mesh:
    """Triangulate adjacent rows; compact sparse bridges/bores without connecting gaps."""
    rows, cols = points.shape[:2]
    if active is not None:
        used = np.r_[active, False] | np.r_[False, active]
        points = points[used]
        if uv is not None:
            uv = uv[used]
        starts = np.cumsum(used, dtype=np.int32)[:-1][active] - 1
    else:
        starts = np.arange(rows - 1, dtype=np.int32)
    cells = starts[:, None] * cols + np.arange(cols - 1, dtype=np.int32)
    pattern = np.array([[0, 1, cols], [1, cols + 1, cols]], dtype=np.int32)
    faces = (cells.reshape(-1, 1, 1) + (pattern[:, ::-1] if flip else pattern)).reshape(-1, 3)
    tex = None if uv is None else np.asarray(uv, dtype=np.float32).reshape(-1, 2)
    return name, material, points.reshape(-1, 3).astype(np.float32), faces, tex


def _pavement(name: str, material: str, p: np.ndarray, r: np.ndarray, offsets: np.ndarray,
              s: np.ndarray, reverse: np.ndarray) -> Mesh:
    xyz = p[:, None] + r[:, None] * offsets[..., None]
    uv = np.stack((offsets, np.broadcast_to(s[:, None], offsets.shape)), axis=2) / 4.0
    return _grid(name, material, xyz, active=~reverse if reverse.any() else None, uv=uv)


def _paint(meta: dict, spline: np.ndarray, right: np.ndarray, lanes_m: np.ndarray,
           reverse: np.ndarray) -> list[Mesh]:
    """Lay 12 cm paint on the same triangle diagonals as the physical road."""
    p = spline[:, 1:4]
    flags = spline[:-1, 18].astype(np.int32)
    lanes = (flags >> FLAG_LANES_SHIFT) & 15
    lanes = np.where((lanes >= 1) & (lanes <= 8), lanes, meta.get('dominantLanes', 2))
    one_way = (flags & FLAG_ONEWAY) != 0
    drive_right = meta.get('driveOnRight', True)
    parts: dict[str, list[np.ndarray]] = {'white': [], 'yellow': []}

    def stripe(mask: np.ndarray, color: str, fraction: np.ndarray | float, offset: float) -> None:
        rows = np.flatnonzero(mask & ~reverse)
        if not rows.size:
            return
        f = np.broadcast_to(fraction, mask.shape)[rows]
        positive = f + offset * 0.01 >= 0
        # A stripe has two vertices per row. Add a pair where the stripe
        # crosses the pavement diagonal to avoid sinking into twisted quads.
        ends = []
        across = []
        for idx in (rows, rows + 1):
            width = lanes_m[idx, positive.astype(np.int32)]
            lateral = (width * f + offset)[:, None] + np.array([-0.06, 0.06])
            ends.append(p[idx, None] + right[idx, None] * lateral[..., None])
            across.append(lateral / width[:, None] + (~positive)[:, None])
        t = np.clip((1 - across[0]) / (1 + across[1] - across[0]), 0., 1.)
        a = p[rows] + right[rows] * (positive * lanes_m[rows, 1])[:, None]
        b = p[rows+1] - right[rows+1] * ((~positive) * lanes_m[rows+1, 0])[:, None]
        diagonal = a[:, None] + (b - a)[:, None] * t[..., None]
        # The middle dashed stripe straddles the center seam, not a diagonal.
        center = f == 0 if offset == 0 else np.zeros_like(f, dtype=bool)
        diagonal[center] = (ends[0][center] + ends[1][center]) * 0.5
        strip = np.concatenate((ends[0], diagonal, ends[1]), axis=1)
        strip[:, :, 1] += 0.012
        parts[color].append(strip.astype(np.float32))

    for side in (-1, 1):
        yellow = one_way & (side == (-1 if drive_right else 1))
        stripe(yellow, 'yellow', side, -0.09 * side)
        stripe(~yellow, 'white', side, -0.09 * side)
    opposing = np.where(one_way, -1, lanes // 2 if drive_right else (lanes + 1) // 2)
    dash = (spline[:-1, 0] % 12) < 4
    for k in range(1, 8):
        fraction = 2 * k / lanes - 1
        divider = (k < lanes) & (k == opposing)
        for shift in (-0.11, 0.11):
            stripe(divider, 'yellow' if drive_right else 'white', fraction, shift)
        stripe((k < lanes) & ~divider & dash, 'white', fraction, 0.)

    result = []
    for color, pieces in parts.items():
        if not pieces:
            continue
        verts = np.concatenate(pieces).reshape(-1, 3)
        pattern = np.array([[0, 1, 2], [1, 3, 2], [2, 3, 4], [3, 5, 4]], dtype=np.int32)
        faces = (np.arange(0, len(verts), 6, dtype=np.int32)[:, None, None] + pattern).reshape(-1, 3)
        # Very short inside dashes can collapse when quantized to float32.
        a, b, c = (verts[faces[:, k]] for k in range(3))
        faces = faces[_cross_y(b - a, c - a) > 1e-7]
        if len(faces):
            result.append(('PAINT_' + color.upper(), color, verts, faces, None))
    return result


def _stops(spline: np.ndarray, left: np.ndarray, right: np.ndarray) -> list[Mesh]:
    """Contain the open stage 1 m inside each end, safely beyond the gates."""
    panels, stripes = [], []
    for i, step in ((0, 1), (-1, -1)):
        t = min(0.5, 1.0 / abs(spline[i+step, 0] - spline[i, 0]))
        a, b = (edge[i] + t * (edge[i+step] - edge[i]) for edge in (left, right))
        if step < 0:
            a, b = b, a
        bottom = np.stack((a, b)) - _UP * 0.4
        panels.append(np.stack((bottom, bottom + _UP * 1.95), axis=1))
        # Alternating diagonal paint on the inward face only (col=bot/top matches panels).
        count = max(4, int(np.linalg.norm(b - a)))
        x = np.arange(count)[:, None, None] + np.array([[0., 0.48], [0.35, 0.83]])
        stripes.append(a + (b - a) * (x / count)[..., None] + _UP * np.array([-0.2, 1.54])[:, None]
                       + step * spline[i, 4:7] * 0.025)
    result = []
    for name, material, panels_xyz in [('1WALL_STOPS', 'steel', np.stack(panels)),
                                       ('STOP_STRIPES', 'yellow', np.concatenate(stripes))]:
        pattern = np.array([[0, 1, 2], [1, 3, 2]], dtype=np.int32)
        faces = (4 * np.arange(len(panels_xyz), dtype=np.int32)[:, None, None] + pattern).reshape(-1, 3)
        result.append((name, material, panels_xyz.reshape(-1, 3).astype(np.float32), faces, None))
    return result


def _posts(name: str, material: str, base_pts: np.ndarray, side_vec: np.ndarray,
           fwd_vec: np.ndarray, mask: np.ndarray, spacing: int,
           bottom: float, top: float, hw: float, hd: float, lod_out: float = 0.0) -> Mesh | None:
    """Place vertical rectangular posts/piers along masked spline samples."""
    rows = np.flatnonzero(mask)
    if not rows.size:
        return None
    rows = rows[::spacing]
    c = base_pts[rows]
    r = side_vec[rows] * hw
    f = fwd_vec[rows] * hd
    # 4 sides around each post (CCW looking from outside, matching _grid).
    ring = np.stack((-r - f, r - f, r + f, -r + f), axis=1)
    bot = c[:, None] + ring + _UP * bottom
    up = c[:, None] + ring + _UP * top
    # Unshare side corners for crisp shading on rectangular columns.
    faces_v = []
    for k in range(4):
        nk = (k + 1) % 4
        # Outward normal: e.g. k=0 (-f side) has (bot_nk - bot_k) x (up_nk - bot_k) = r x u = -f.
        faces_v.append(np.stack((bot[:, k], bot[:, nk], up[:, nk], up[:, k]), axis=1))
    quads = np.concatenate(faces_v, axis=0)  # (4*M, 4, 3)
    m = len(quads)
    h = abs(top - bottom)
    w = max(hw, hd) * 2.0
    uv = np.broadcast_to(np.array([[0, h / 4], [w / 4, h / 4], [w / 4, 0], [0, 0]], np.float32), (m, 4, 2)).copy()
    pat = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int32)
    idx = (4 * np.arange(m, dtype=np.int32)[:, None, None] + pat).reshape(-1, 3)
    return MeshSpec(name, material, quads.reshape(-1, 3).astype(np.float32), idx,
                    uv.reshape(-1, 2), lod_out=lod_out)


def _tunnel_portals(left: np.ndarray, right: np.ndarray, fwd: np.ndarray,
                    tunnel: np.ndarray) -> Mesh | None:
    """Frame tunnel entries and exits with solid concrete headwalls."""
    padded = np.r_[False, tunnel, False]
    entries = np.flatnonzero(~padded[:-1] & padded[1:])
    exits = np.flatnonzero(padded[:-1] & ~padded[1:])
    theta = np.linspace(-np.pi / 2, np.pi / 2, 11)
    frac = (1 + np.sin(theta)) * 0.5
    arch_y = 3.1 + 2.9 * np.cos(theta)
    verts_list, faces_list, uv_list = [], [], []
    base = 0
    for idx_arr, outward in ((entries, -1.0), (exits, 1.0)):
        for i in idx_arr:
            i = int(np.clip(i, 0, len(left) - 1))
            l0, r0 = left[i].copy(), right[i].copy()
            span = r0 - l0
            width = float(np.linalg.norm(span))
            if width < 1.0:
                continue
            across = span / width
            t_dir = fwd[i] * outward
            # Inner arch ring (13 points from left ground up over arch to right ground).
            in_pts = np.vstack([
                l0 + _UP * 1.20,
                l0 + span * frac[:, None] + _UP * arch_y[:, None],
                r0 + _UP * 1.20,
            ])
            # Outer rectangular/slightly-tapered headwall collar.
            pad_x = 2.6
            top_h = 7.4
            ol = l0 - across * pad_x - _UP * 0.8
            or_ = r0 + across * pad_x - _UP * 0.8
            o_frac = np.linspace(0.0, 1.0, len(in_pts))
            out_pts = ol + (or_ - ol) * o_frac[:, None]
            out_pts[:, 1] = np.maximum(ol[1], or_[1]) + top_h + 0.8
            out_pts[0] = ol + _UP * 1.8
            out_pts[-1] = or_ + _UP * 1.8
            # Front and back face of a 1.0 m thick portal collar (across x up = -fwd).
            for z_off, flip in ((0.0, outward > 0), (-1.0, outward < 0)):
                shift = t_dir * z_off
                ring_a = in_pts + shift
                ring_b = out_pts + shift
                pts = np.concatenate((ring_a, ring_b), axis=0)
                m = len(in_pts)
                u = np.r_[frac[0], frac, frac[-1]] * (width / 4.0)
                uv = np.vstack([
                    np.column_stack((u, (ring_a[:, 1] - l0[1]) / 4.0)),
                    np.column_stack((o_frac * ((width + 2 * pad_x) / 4.0), (ring_b[:, 1] - l0[1]) / 4.0)),
                ])
                segs = np.arange(m - 1, dtype=np.int32)
                pat = np.column_stack((segs, segs + 1, segs + m))
                pat2 = np.column_stack((segs + 1, segs + m + 1, segs + m))
                tri = np.vstack((pat, pat2))
                if flip:
                    tri = tri[:, ::-1]
                verts_list.append(pts.astype(np.float32))
                uv_list.append(uv.astype(np.float32))
                faces_list.append(tri + base)
                base += len(pts)
            # Outer collar rim (1.0 m deep) so the headwall reads as solid from side angles.
            rf, rb = out_pts, out_pts - t_dir
            m = len(out_pts)
            rim_pts = np.concatenate((rf, rb), axis=0)
            segs = np.arange(m - 1, dtype=np.int32)
            rim_tri = np.vstack((np.column_stack((segs, segs + 1, segs + m)),
                                 np.column_stack((segs + 1, segs + m + 1, segs + m))))
            # Keep every rim quad facing outward from the portal center (approx midpoint of rf + rb).
            mid_c = (l0 + r0) * 0.5 + _UP * 1.5 - t_dir * 0.5
            sample_a, sample_b, sample_c = rim_pts[rim_tri[m // 2]]
            if float(np.dot(np.cross(sample_b - sample_a, sample_c - sample_a), sample_a - mid_c)) < 0:
                rim_tri = rim_tri[:, ::-1]
            rim_u = np.linspace(0.0, (width + 2 * pad_x) / 4.0, m)
            rim_uv = np.vstack((np.column_stack((rim_u, np.zeros(m))), np.column_stack((rim_u, np.full(m, 0.25)))))
            verts_list.append(rim_pts.astype(np.float32))
            uv_list.append(rim_uv.astype(np.float32))
            faces_list.append(rim_tri + base)
            base += len(rim_pts)
            # Also add left/right flank pilasters down to ground.
            for side_pt, dir_x in ((l0, -across), (r0, across)):
                a = side_pt - _UP * 1.2
                b = side_pt + dir_x * pad_x - _UP * 1.2
                c = b + _UP * 3.0
                d = a + _UP * 3.0
                quad = np.stack((a, b, c, d), axis=0)
                tri = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int32)
                # Orient front of pilaster toward t_dir (outward).
                if float(np.dot(np.cross(b - a, c - a), t_dir)) < 0:
                    tri = tri[:, ::-1]
                verts_list.append(quad.astype(np.float32))
                uv_list.append(np.array([[0, 0], [0.6, 0], [0.6, 0.75], [0, 0.75]], np.float32))
                faces_list.append(tri + base)
                base += 4
    if not verts_list:
        return None
    return MeshSpec('TUNNEL_PORTALS', 'concrete', np.concatenate(verts_list),
                    np.concatenate(faces_list), np.concatenate(uv_list))


def _tunnel_lights(left: np.ndarray, right: np.ndarray, fwd: np.ndarray,
                   tunnel: np.ndarray) -> Mesh | None:
    """Overhead LED light fixtures spaced along tunnel crowns."""
    rows = np.flatnonzero(tunnel)
    if not rows.size:
        return None
    rows = rows[::7]  # ~14 m spacing at 2 m spline step
    mid = (left[rows] + right[rows]) * 0.5 + _UP * 5.92
    across = right[rows] - left[rows]
    across /= np.maximum(np.linalg.norm(across, axis=1, keepdims=True), 1e-6)
    f = fwd[rows]
    a = mid - across * 0.22 - f * 0.9
    b = mid + across * 0.22 - f * 0.9
    c = mid + across * 0.22 + f * 0.9
    d = mid - across * 0.22 + f * 0.9
    # Downward-facing light strips (flip to face -Y).
    quads = np.stack((a, d, c, b), axis=1)
    m = len(quads)
    pat = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int32)
    idx = (4 * np.arange(m, dtype=np.int32)[:, None, None] + pat).reshape(-1, 3)
    uv = np.broadcast_to(np.array([[0, 0], [0, 1], [1, 1], [1, 0]], np.float32), (m, 4, 2)).copy()
    return MeshSpec('TUNNEL_LIGHTS', 'tunnel_light', quads.reshape(-1, 3).astype(np.float32),
                    idx, uv.reshape(-1, 2), cast_shadows=False, lod_out=550.0)


def road_meshes(meta: dict, spline: np.ndarray) -> list[Mesh]:
    """Build visible/collidable pavement and walls, plus rendering-only detail.

    Coordinates remain in spline metres. Every source row is retained, including
    the original center vertex; the caller handles rebasing and index splitting.
    """
    data = np.asarray(spline, dtype=np.float64)
    right, limits, reverse = _sections(data)
    p, s = data[:, 1:4], data[:, 0]
    flags = data[:-1, 18].astype(np.int32)
    shoulder = np.minimum(1.30, 0.27 * limits)
    lanes = np.minimum(data[:, 16:17], limits - shoulder)
    left, outer_right = p - right * limits[:, :1], p + right * limits[:, 1:]
    offsets = np.column_stack((-lanes[:, 0], np.zeros(len(p)), lanes[:, 1]))
    result = [_pavement('1ROAD_MAIN', 'asphalt', p, right, offsets, s, reverse)]
    bridge = ((flags & FLAG_BRIDGE) != 0) & ~reverse
    tunnel = ((flags & FLAG_TUNNEL) != 0) & ~reverse
    one_way = (flags & FLAG_ONEWAY) != 0
    is_motorway = one_way & (data[:-1, 16] >= 3.2) & (abs(data[:-1, 14]) > 0.015)
    curv = np.abs(data[:-1, 13])
    for side, name, edge, j in ((-1, 'LEFT', left, 0), (1, 'RIGHT', outer_right, 1)):
        lateral = np.stack((lanes[:, j], limits[:, j]), axis=1) * side
        if side < 0:
            lateral = lateral[:, ::-1]
        result.append(_pavement('1ROAD_SHOULDERS_' + name, 'shoulder', p, right, lateral, s, reverse))
        # Invisible Kunos containment wall (visible=True, renderable=False -> physics yes,
        # drawing no) so open scenic roads keep wide-open ocean/mountain sightlines.
        outside = edge + right * (side * np.minimum(0.10, limits[:, j:j + 1] * 0.03))
        wall = np.stack((edge - _UP * 0.5, edge + _UP * 1.45,
                         outside + _UP * 1.45, outside - _UP * 0.5), axis=1)
        wn, wm, wp, wf, wuv = _grid('1WALL_' + name, 'steel', wall, flip=side < 0, active=~reverse)
        result.append(MeshSpec(wn, wm, wp, wf, wuv, cast_shadows=False, visible=True, renderable=False))

        # Visible roadside barriers: concrete parapet on bridges, corrugated W-beam
        # guardrail on curves/motorways/flagged verges, low concrete curb elsewhere.
        if bridge.any():
            p_out = edge + right * (side * 0.28)
            para = np.stack((edge - _UP * 0.25, edge + _UP * 0.88,
                             p_out + _UP * 0.88, p_out - _UP * 0.25), axis=1)
            p_uv = np.stack((np.broadcast_to(s[:, None], (len(s), 4)) / 4.0,
                             np.broadcast_to(np.array([0.0, 0.28, 0.35, 0.63]), (len(s), 4))), axis=2)
            result.append(_grid('PARAPET_' + name, 'concrete', para, flip=side < 0, active=bridge, uv=p_uv))

        g_flag = FLAG_GUARDRAIL_LEFT if side < 0 else FLAG_GUARDRAIL_RIGHT
        # Add guardrails on flagged edges, sharp bends, and sloped motorway segments (not inside tunnels/bridges).
        guard = (((flags & g_flag) != 0) | (curv > 0.0055) | is_motorway) & ~bridge & ~tunnel & ~reverse
        if guard.any():
            g_in = edge
            g_out = edge + right * (side * 0.08)
            rail = np.stack((g_in + _UP * 0.44, g_in + _UP * 0.76,
                             g_out + _UP * 0.76, g_out + _UP * 0.44), axis=1)
            g_uv = np.stack((np.broadcast_to(s[:, None], (len(s), 4)) / 4.0,
                             np.broadcast_to(np.array([1.0, 0.0, 0.2, 1.0]), (len(s), 4))), axis=2)
            gn, gm, gp, gf, guv = _grid('GUARDRAIL_' + name, 'guardrail', rail, flip=side < 0, active=guard, uv=g_uv)
            result.append(MeshSpec(gn, gm, gp, gf, guv, lod_out=1100.0))
            posts = _posts('GUARDRAIL_POSTS_' + name, 'steel', edge + right * (side * 0.11),
                           right, data[:, 4:7], guard, spacing=2, bottom=-0.35, top=0.78,
                           hw=0.05, hd=0.06, lod_out=450.0)
            if posts is not None:
                result.append(posts)

        open_edge = ~bridge & ~guard & ~tunnel & ~reverse
        if open_edge.any():
            c_out = edge + right * (side * 0.24)
            curb = np.stack((edge - _UP * 0.10, edge + _UP * 0.14,
                             c_out + _UP * 0.14, c_out - _UP * 0.35), axis=1)
            c_uv = np.stack((np.broadcast_to(s[:, None], (len(s), 4)) / 3.0,
                             np.broadcast_to(np.array([0.0, 0.1, 0.2, 0.4]), (len(s), 4))), axis=2)
            cn, cm, cp, cf, cuv = _grid('CURB_' + name, 'curb', curb, flip=side < 0, active=open_edge, uv=c_uv)
            result.append(MeshSpec(cn, cm, cp, cf, cuv, lod_out=850.0))

    if not meta.get('isClosedLoop', False):
        result.extend(_stops(data, left, outer_right))
    result.extend(_paint(meta, data, right, lanes, reverse))

    if bridge.any():
        deck = np.stack((left - _UP * 0.25, left - _UP * 1.6,
                         outer_right - _UP * 1.6, outer_right - _UP * 0.25), axis=1)
        result.append(_grid('BRIDGE_DECK', 'concrete', deck, flip=True, active=bridge))
        piers = _posts('BRIDGE_PIERS', 'concrete', p, right, data[:, 4:7], bridge,
                       spacing=16, bottom=-32.0, top=-1.5, hw=1.2, hd=0.95, lod_out=1600.0)
        if piers is not None:
            result.append(piers)

    if tunnel.any():
        # Upright sides and an elliptical barrel, wound toward the driver.
        theta = np.linspace(-np.pi / 2, np.pi / 2, 11)
        fraction = (1 + np.sin(theta)) * 0.5
        arch = left[:, None] + (outer_right - left)[:, None] * fraction[:, None]
        arch[..., 1] += 3.1 + 2.9 * np.cos(theta)
        bore = np.concatenate(((left - _UP * 0.20)[:, None], arch,
                               (outer_right - _UP * 0.20)[:, None]), axis=1)
        v_arc = np.linspace(0.0, 4.5, bore.shape[1])
        b_uv = np.stack((np.broadcast_to(s[:, None], bore.shape[:2]) / 4.0,
                         np.broadcast_to(v_arc, bore.shape[:2])), axis=2)
        result.append(_grid('TUNNEL_BORE', 'tunnel_wall', bore, flip=True, active=tunnel, uv=b_uv))
        portals = _tunnel_portals(left, outer_right, data[:, 4:7], tunnel)
        if portals is not None:
            result.append(portals)
        lights = _tunnel_lights(left, outer_right, data[:, 4:7], tunnel)
        if lights is not None:
            result.append(lights)

    for i in np.flatnonzero(reverse):
        # A retraced out-and-back has one open end, not a zero-radius hairpin.
        # Cap it with a drivable half-disk and a guard around the outer arc.
        theta = np.linspace(0, np.pi, 25)
        rim = p[i] + np.cos(theta[:, None]) * right[i] * limits[i, 1] + np.sin(theta[:, None]) * data[i, 4:7] * 8
        rim[-1] = left[i]
        fan = np.column_stack((np.zeros(24), np.arange(1, 25), np.arange(2, 26))).astype(np.int32)
        turn_p = np.vstack((p[i], rim)).astype(np.float32)
        result.append((f'1ROAD_TURN_{i}', 'asphalt', turn_p, fan, turn_p[:, ::2].copy() / 4))
        guard = np.stack((rim - _UP * 0.5, rim + _UP * 1.2), axis=1)
        result.append(_grid(f'1WALL_TURN_{i}', 'steel', guard))
    return result
