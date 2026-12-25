"""Original, non-physical AC scenery built solely from the compiled stage.

Coordinates stay in east/up/south metres until the exporter rebases the track.
The ACX_ prefix deliberately does not identify a numbered physics surface.
"""

from __future__ import annotations

import math
from array import array
from collections import defaultdict
from itertools import islice

import numpy as np
import shapely as sh
from shapely.errors import GEOSException

from .ac_kn5 import MeshSpec

COLORS = {
    "ACX_STUCCO_CREAM": (236, 228, 212),
    "ACX_STUCCO_WARM": (224, 198, 158),
    "ACX_STUCCO_TERRA": (208, 148, 112),
    "ACX_STONE": (176, 172, 162),
    "ACX_CONCRETE": (166, 168, 170),
    "ACX_BRICK_RED": (166, 98, 76),
    "ACX_BRICK_TAN": (188, 156, 118),
    "ACX_GLASS": (76, 108, 134),
    "ACX_WIN_RES": (88, 112, 128),
    "ACX_ROOF_TILE": (164, 86, 60),
    "ACX_ROOF_SLATE": (78, 84, 92),
    "ACX_ROOF_GRAVEL": (112, 112, 110),
    "ACX_TRUNK": (96, 76, 56),
    "ACX_PINE": (42, 78, 48),
    "ACX_LEAF": (74, 108, 48),
    "ACX_PALM": (88, 122, 50),
    "ACX_STEEL": (118, 126, 134),
    "ACX_LAMP": (249, 233, 196),
    "ACX_SIGNAL": (62, 166, 109),
    "ACX_SEA": (24, 86, 114),
    "ACX_RIVER": (44, 98, 102),
    "ACX_SIDE": (72, 74, 76),
    "ACX_SIGNS": (14, 92, 58),
    "chevron_L": (248, 204, 28),
    "chevron_R": (248, 204, 28),
    "brake_50": (242, 242, 240),
    "brake_100": (242, 242, 240),
    "brake_150": (242, 242, 240),
    "brake_200": (242, 242, 240),
}

Mesh = tuple[str, str, np.ndarray, np.ndarray, np.ndarray] | MeshSpec
_SHOULDER = 2.0
# In addition to per-layer limits, cap total geometry even for edited metadata.
_MAX_VERTICES = 480_000


def _items(data, key, limit):
    rows = data.get(key)
    if isinstance(rows, list):
        for row in islice(rows, limit):
            if isinstance(row, dict):
                yield row


def _numbers(row, keys):
    return all(isinstance(row.get(k), (int, float)) and -1e6 < row[k] < 1e6 for k in keys)


class _Road:
    """Index whole segments, not stations: a wide footprint can straddle a bend."""

    def __init__(self, spline):
        if spline.ndim != 2 or spline.shape[1] < 17 or len(spline) < 2:
            raise ValueError("Scenery requires a packed track spline")
        xz = spline[:, [1, 3]].astype(float)
        hw = spline[:, 16].astype(float)
        if not np.isfinite(spline[:, :17]).all() or (hw < 0).any():
            raise ValueError("Non-finite spline or invalid width")
        self.lines = sh.linestrings(np.stack([xz[:-1], xz[1:]], axis=1))
        self.tree = sh.STRtree(self.lines)
        self.width = np.maximum(hw[:-1], hw[1:]) + _SHOULDER
        self.max_width = float(self.width.max())
        low = spline[:, 2] - abs(spline[:, 8]) * (hw + _SHOULDER)
        self.low = np.minimum(low[:-1], low[1:])

    def near(self, footprint, margin=0.):
        ids = self.tree.query(footprint, predicate="dwithin", distance=self.max_width + margin)
        if ids.size:
            ids = ids[sh.distance(self.lines[ids], footprint) <= self.width[ids] + margin]
        return ids

    def outside(self, polygon, level=None):
        """Clip surface scenery off the deck, preserving water beneath bridges."""
        ids = self.near(polygon)
        if level is not None:
            ids = ids[self.low[ids] < level + .4]
        if len(ids) > 1024:  # Don't union a whole stage for a malformed polygon.
            return None
        if not len(ids):
            return polygon
        # Bound the chord error of the 16-sided round joins conservatively.
        envelope = sh.buffer(self.lines[ids], self.width[ids] * 1.021, quad_segs=4)
        return sh.difference(polygon, sh.union_all(envelope))


class _Batch:
    """Compact buffers with independent face corners for hard edges and UVs."""

    def __init__(self):
        self.xyz = array('f')
        self.uv = array('f')
        self.indices = array('I')

    def tri(self, a, b, c):
        i = len(self.xyz) // 3
        self.xyz.extend((*a, *b, *c))
        self.uv.extend((0, 1, .5, 0, 1, 1))
        self.indices.extend((i, i + 1, i + 2))

    def quad(self, a, b, c, d, u=1., v=1.):
        i = len(self.xyz) // 3
        self.xyz.extend((*a, *b, *c, *d))
        self.uv.extend((0, v, 0, 0, u, 0, u, v))
        self.indices.extend((i, i + 1, i + 2, i, i + 2, i + 3))

    def quad_uv(self, a, b, c, d, uva, uvb, uvc, uvd):
        i = len(self.xyz) // 3
        self.xyz.extend((*a, *b, *c, *d))
        self.uv.extend((*uva, *uvb, *uvc, *uvd))
        self.indices.extend((i, i + 1, i + 2, i, i + 2, i + 3))

    def finish(self, node, material):
        xyz = np.frombuffer(self.xyz, dtype=np.float32).reshape(-1, 3)
        faces = np.frombuffer(self.indices, dtype=np.uint32).reshape(-1, 3)
        uv = np.frombuffer(self.uv, dtype=np.float32).reshape(-1, 2)
        # Check after f32 conversion: far from the origin a narrow clipped
        # sliver can collapse even though the double precision area was valid.
        a, b, c = xyz[faces].transpose(1, 0, 2)
        n = np.cross(b - a, c - a)
        keep = np.einsum('ij,ij->i', n, n) > 1e-10
        if not keep.all():
            used, inverse = np.unique(faces[keep], return_inverse=True)
            xyz, uv, faces = xyz[used], uv[used], inverse.reshape(-1, 3).astype(np.uint32)
        return node, material, xyz, faces, uv


class _FoliageBatch:
    """Alpha-tested double-sided tree cards carrying imposed spherical normals."""

    def __init__(self):
        self.xyz = array('f')
        self.nrm = array('f')
        self.uv = array('f')
        self.indices = array('I')

    def card(self, a, b, c, d, center, *, uva=(0., 1.), uvb=(0., 0.), uvc=(1., 0.), uvd=(1., 1.), up_bias=.35):
        i = len(self.xyz) // 3
        cx, cy, cz = center
        for px, py, pz in (a, b, c, d):
            self.xyz.extend((px, py, pz))
            nx, ny, nz = px - cx, (py - cy) + up_bias, pz - cz
            ln = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
            self.nrm.extend((nx / ln, ny / ln, nz / ln))
        self.uv.extend((*uva, *uvb, *uvc, *uvd))
        self.indices.extend((i, i + 1, i + 2, i, i + 2, i + 3))

    def finish(self, node, material):
        xyz = np.frombuffer(self.xyz, dtype=np.float32).reshape(-1, 3)
        nrm = np.frombuffer(self.nrm, dtype=np.float32).reshape(-1, 3)
        uv = np.frombuffer(self.uv, dtype=np.float32).reshape(-1, 2)
        faces = np.frombuffer(self.indices, dtype=np.uint32).reshape(-1, 3)
        return MeshSpec(node, material, xyz, faces, uv, normals=nrm,
                        cast_shadows=False, double_sided=True, lod_out=1900.0)


_FOLIAGE = frozenset({'LEAF', 'PINE', 'PALM'})
_RAW_MATS = frozenset({'chevron_L', 'chevron_R', 'brake_50', 'brake_100', 'brake_150', 'brake_200'})
_SIGN_COLS, _SIGN_ROWS = 4, 16


class _Scene:
    def __init__(self, spline):
        self.road = _Road(spline)
        self.batches: dict[tuple, _Batch | _FoliageBatch] = {}
        self.tile = (0, 0)

    def at(self, x, z):
        # Tile whole props for visibility culling, without moving their vertices.
        self.tile = (math.floor(x / 2000.), math.floor(z / 2000.))

    def vertices(self):
        return sum(len(b.xyz) for b in self.batches.values()) // 3

    def __getitem__(self, material):
        key = (self.tile, material)
        batch = self.batches.get(key)
        if batch is None:
            batch = _FoliageBatch() if material in _FOLIAGE else _Batch()
            self.batches[key] = batch
        return batch

    def finish(self):
        out = []
        for (_, suffix), batch in self.batches.items():
            if not batch.indices:
                continue
            material = suffix if suffix in _RAW_MATS else 'ACX_' + suffix
            item = batch.finish(f'ACX_{suffix}_{len(out):04d}', material)
            if isinstance(item, MeshSpec):
                if len(item.faces):
                    out.append(item)
            elif len(item[3]):
                out.append(item)
        return out


class _Frame:
    def __init__(self, x, y, z, yaw=0., scale=1.):
        self.x, self.y, self.z = x, y, z
        self.cos, self.sin = math.cos(yaw) * scale, math.sin(yaw) * scale
        self.scale = scale

    def __call__(self, x, y, z):
        return (self.x + self.cos*x + self.sin*z, self.y + y*self.scale, self.z - self.sin*x + self.cos*z)

    def ring(self, w, d, x=0., z=0.):
        return [(px, pz) for px, _, pz in (self(x+i*w/2, 0, z+j*d/2) for i, j in _CORNERS)]


_CORNERS = ((-1, -1), (1, -1), (1, 1), (-1, 1))


def _sides(batch, ring, bottom, top, windows=None):
    # CCW in x/z has normal -Y. Up crossed with the edge points outwards.
    x, z = ring[-1]
    for xx, zz in ring:
        dx, dz = xx - x, zz - z
        length = math.hypot(dx, dz)
        if length > .02:
            batch.quad((x, bottom, z), (x, top, z), (xx, top, zz), (xx, bottom, zz),
                       length / 4, (top - bottom) / 3.25)
        if windows is not None and length > 4:
            # A small reveal in front of the facade; don't light up whole walls.
            x1, z1 = x + .14*dx + .055*dz/length, z + .14*dz - .055*dx/length
            x2, z2 = x1 + .72*dx, z1 + .72*dz
            for row in range(min(4, max(1, int((top - bottom - 2) / 3.3)))):
                h = top - 1.1 - row * 3.3
                windows.quad((x1, h-1.45, z1), (x1, h, z1), (x2, h, z2), (x2, h-1.45, z2), length/3)
        x, z = xx, zz


def _box(batch, frame, x, y, z, w, h, d, *, base=False):
    ring = frame.ring(w, d, x, z)
    bottom = frame.y + y * frame.scale
    top = bottom + h * frame.scale
    _sides(batch, ring, bottom, top)
    batch.quad(*[(px, top, pz) for px, pz in reversed(ring)])
    if base:
        batch.quad(*[(px, bottom, pz) for px, pz in ring])


def _polygon(row, limit):
    outer, holes = row.get('outer'), row.get('holes', [])
    if not isinstance(outer, list) or not isinstance(holes, list) or len(holes) > 128:
        return None
    rings = [outer, *holes]
    if not all(isinstance(r, list) and 3 <= len(r) <= limit for r in rings) or sum(map(len, rings)) > limit:
        return None
    if not all(isinstance(p, list) and len(p) == 2 and all(
            isinstance(v, (int, float)) and -1e6 < v < 1e6 for v in p) for r in rings for p in r):
        return None
    poly = sh.Polygon(outer, holes)
    if not poly.is_valid or poly.area < .1:
        return None
    return sh.orient_polygons(poly)


def _cap(batch, polygon, height, repeat=6.):
    if polygon is None or polygon.is_empty or sh.get_num_coordinates(polygon) > 16384:
        return
    # A constrained triangulation respects both island holes and concave roofs.
    result = sh.constrained_delaunay_triangles(polygon)
    coords = sh.get_coordinates(result).reshape(-1, 4, 2)[:, :3]
    for tri in coords.tolist():
        (x, z), (bx, bz), (cx, cz) = tri
        if (bx-x)*(cz-z) - (bz-z)*(cx-x) > 0:
            tri.reverse()
        i = len(batch.xyz) // 3
        for px, pz in tri:
            batch.xyz.extend((px, height(px, pz), pz))
            batch.uv.extend((px/repeat, pz/repeat))
        batch.indices.extend((i, i+1, i+2))


def _facade_material(kind, color, x, z):
    if kind == 2:
        return 'GLASS'
    if isinstance(color, str) and len(color) == 7 and color.startswith('#'):
        try:
            r, g, b = bytes.fromhex(color[1:])
            if r - b > 48:
                return 'BRICK_RED' if r + g + b < 490 else 'STUCCO_TERRA'
            if r - b > 26:
                return 'BRICK_TAN' if g < 165 else 'STUCCO_WARM'
            if r + g + b > 600:
                return 'STUCCO_CREAM'
            return 'STONE' if kind == 1 else 'CONCRETE'
        except ValueError:
            pass
    bucket = int(abs(x * 7 + z * 13)) % 4
    if kind == 0:
        return ('STUCCO_CREAM', 'STUCCO_WARM', 'STUCCO_TERRA', 'BRICK_TAN')[bucket]
    return ('STONE', 'CONCRETE', 'STUCCO_CREAM', 'BRICK_RED')[bucket]


def _building(scene, row, polygon):
    if not _numbers(row, ('x', 'y', 'z', 'h')) or not 2 <= row['h'] <= 500:
        return
    x, y, z, h = (row[k] for k in ('x', 'y', 'z', 'h'))
    scene.at(x, z)
    kind = row.get('k', 1)
    material = _facade_material(kind, row.get('c'), x, z)
    roof_mat = 'ROOF_SLATE' if (int(abs(x + z)) % 3 == 0) else 'ROOF_GRAVEL'
    if polygon:
        shape = _polygon(row, 64)
        if shape is None or scene.road.near(shape, .1).size:
            return
        _cap(scene[roof_mat], shape, lambda _x, _z: y + h)
        for loop in [shape.exterior, *shape.interiors]:
            pts = list(loop.coords)[:-1]
            _sides(scene[material], pts, y - 2, y + h, scene['WIN_RES'] if kind == 1 else None)
            # Subtle roof parapet lip on flat commercial/residential blocks.
            _sides(scene[material], pts, y + h, y + h + 0.55)
        return
    if not _numbers(row, ('w', 'd')) or not _numbers({'yaw': row.get('yaw', 0)}, ('yaw',)):
        return
    w, d = row['w'], row['d']
    if not 2 <= min(w, d) <= max(w, d) <= 300:
        return
    f = _Frame(x, y, z, row.get('yaw', 0))
    ring = f.ring(w, d)
    if scene.road.near(sh.Polygon(ring), .6).size:
        return
    _sides(scene[material], ring, y - 2, y + h, scene['WIN_RES'] if kind in (0, 1) else None)
    if kind == 0:
        a, b, c, e = [f(i * w / 2, h, j * d / 2) for i, j in _CORNERS]
        ridge = h + min(3.5, max(1.25, .27 * d))
        left, right = f(-w / 2, ridge, 0), f(w / 2, ridge, 0)
        scene[material].tri(e, left, a)
        scene[material].tri(b, right, c)
        roof = scene['ROOF_TILE' if int(abs(x + z)) % 3 else 'ROOF_SLATE']
        roof.quad(a, left, right, b, w / 3.5, d / 4.5)
        roof.quad(c, right, left, e, w / 3.5, d / 4.5)
    else:
        scene[roof_mat].quad(*[(px, y + h, pz) for px, pz in reversed(ring)], w / 5, d / 5)
        _sides(scene[material], ring, y + h, y + h + 0.5)
        if kind in (1, 2):
            _box(scene['STEEL'], f, 0, h, 0, w * .30, min(2.5, h * .10), d * .34)


def _crown(batch, frame, x, y, z, radius, height, *, skirt=0., sides=6):
    """Tapered canopy or spire, including its visible underside."""
    high = frame(x, y+height, z)
    low = frame(x, y-skirt, z)
    ring = [frame(x+radius*math.cos(i*math.tau/sides), y, z+radius*math.sin(i*math.tau/sides))
            for i in range(sides)]
    a = ring[-1]
    for b in ring:
        batch.tri(a, high, b)
        batch.tri(a, b, low)
        a = b


def _tree(scene, row):
    if not _numbers(row, ('x', 'y', 'z', 's')) or not .2 <= row['s'] <= 3:
        return
    x, y, z, scale = (row[k] for k in ('x', 'y', 'z', 's'))
    kind = row.get('kind', row.get('pine', 0))
    radius = {1: 2.35, 2: 3.4}.get(kind, 3.1)
    if scene.road.near(sh.Point(x, z), radius * scale).size:
        return
    scene.at(x, z)
    yaw = x * .37 + z * .15
    f = _Frame(x, y, z, yaw, scale)
    if kind == 1:
        # 3 crossed vertical alpha-tested pine conifer cards (60 deg apart).
        w, h = 2.6, 10.2
        center = f(0, h * 0.45, 0)
        batch = scene['PINE']
        for k in range(3):
            a = k * math.pi / 3.0
            ca, sa = math.cos(a) * w, math.sin(a) * w
            batch.card(f(-ca, -0.4, -sa), f(-ca, h, -sa), f(ca, h, sa), f(ca, -0.4, sa), center, up_bias=1.2)
    elif kind == 2:
        # Bark trunk + 8 arching two-segment feathered palm frond cards.
        top = 8.4
        _sides(scene['TRUNK'], f.ring(.34, .34), y - .8, y + top * scale)
        center = f(0, top - 0.5, 0)
        batch = scene['PALM']
        for k in range(8):
            a = k * math.tau / 8.0
            ca, sa = math.cos(a), math.sin(a)
            lx, lz = -sa * 1.15 * scale, ca * 1.15 * scale
            p0 = f(0, top, 0)
            p1 = f(1.7 * ca, top + 0.85, 1.7 * sa)
            droop = -0.75 if k % 2 else -0.25
            p2 = f(3.6 * ca, top + droop, 3.6 * sa)
            batch.card((p0[0] - lx * .35, p0[1], p0[2] - lz * .35),
                       (p0[0] + lx * .35, p0[1], p0[2] + lz * .35),
                       (p1[0] + lx, p1[1], p1[2] + lz),
                       (p1[0] - lx, p1[1], p1[2] - lz),
                       center, uva=(0, 1), uvb=(0, 0), uvc=(.5, 0), uvd=(.5, 1), up_bias=2.0)
            batch.card((p1[0] - lx, p1[1], p1[2] - lz),
                       (p1[0] + lx, p1[1], p1[2] + lz),
                       (p2[0] + lx * .55, p2[1], p2[2] + lz * .55),
                       (p2[0] - lx * .55, p2[1], p2[2] - lz * .55),
                       center, uva=(.5, 1), uvb=(.5, 0), uvc=(1, 0), uvd=(1, 1), up_bias=1.8)
    else:
        # Bark trunk + 4 crossed/tilted alpha-tested deciduous leaf crown cards.
        _sides(scene['TRUNK'], f.ring(.38, .38), y - .8, y + 4.4 * scale)
        r = 3.4
        cy = 5.6
        center = f(0, cy, 0)
        batch = scene['LEAF']
        for k in range(3):
            a = k * math.pi / 3.0
            ca, sa = math.cos(a) * r, math.sin(a) * r
            tilt = 0.45 * (k - 1)
            batch.card(f(-ca, cy - r * .88, -sa), f(-ca + tilt, cy + r * .92, -sa),
                       f(ca + tilt, cy + r * .92, sa), f(ca, cy - r * .88, sa), center, up_bias=1.4)
        # Overhead horizontal crown cap card for elevated/aerial camera angles.
        batch.card(f(-r * .85, cy + r * .22, -r * .85), f(-r * .85, cy + r * .22, r * .85),
                   f(r * .85, cy + r * .22, r * .85), f(r * .85, cy + r * .22, -r * .85),
                   center, up_bias=2.5)


def _beam(batch, a, b, width):
    """A narrow, closed box aligned with an arbitrary 3D segment."""
    a, b = np.asarray(a), np.asarray(b)
    axis = b-a
    length = math.sqrt(float(axis @ axis))
    if length < .01:
        return
    axis /= length
    u = np.cross(axis, (1, 0, 0) if abs(axis[1]) > .9 else (0, 1, 0))
    u *= width*.5 / math.sqrt(float(u @ u))
    v = np.cross(axis, u)
    loop = [i*u+j*v for i, j in _CORNERS]
    bottom, top = [[tuple(p+q) for q in loop] for p in (a, b)]
    for i in range(4):
        batch.quad(bottom[i-1], bottom[i], top[i], top[i-1])
    batch.quad(*reversed(bottom))
    batch.quad(*top)


def _landmark(scene, row):
    # Original silhouettes only. A nearby hotel or district name is not a POI.
    radii = {'castle': 16, 'church': 12, 'monument': 5, 'lighthouse': 5, 'marina': 19,
             'stadium': 35, 'ferris_wheel': 18, 'coaster': 24, 'airport': 8}
    kind = row.get('kind')
    if not isinstance(kind, str) or kind not in radii or not _numbers(row, ('x', 'y', 'z')):
        return
    x, y, z = (row[k] for k in ('x', 'y', 'z'))
    scale, yaw = row.get('scale', 1), row.get('yaw', 0)
    if not _numbers({'s': scale, 'a': yaw}, ('s', 'a')) or not .2 <= scale <= 4:
        return
    if scene.road.near(sh.Point(x, z), radii[kind]*scale).size:
        return
    scene.at(x, z)
    f = _Frame(x, y, z, yaw, scale)
    if kind == 'castle':
        _box(scene['STONE'], f, 0, -1, 0, 21, 13, 12)
        for a, b, height in [(0, 0, 24), (-10, -5, 17), (-10, 5, 17), (10, -5, 17), (10, 5, 17)]:
            _box(scene['STUCCO_CREAM'], f, a, -1, b, 5, height+1, 5)
            _crown(scene['ROOF_SLATE'], f, a, height, b, 4, 8)
    elif kind == 'church':
        _box(scene['STUCCO_CREAM'], f, 0, -1, 0, 18, 11, 9)
        _box(scene['ROOF_TILE'], f, 0, 10, 0, 18.6, .7, 9.6)
        _box(scene['STONE'], f, 6, -1, 0, 5, 21, 5)
        _crown(scene['ROOF_SLATE'], f, 6, 20, 0, 4, 11)
        _box(scene['STEEL'], f, 6, 30, 0, .23, 3, .23)
        _box(scene['STEEL'], f, 6, 32, 0, 2, .23, .23, base=True)
    elif kind == 'lighthouse':
        for i in range(5):
            _box(scene['ROOF_TILE' if i % 2 else 'STUCCO_CREAM'], f, 0, 4*i, 0, 6-i*.5, 4, 6-i*.5)
        _box(scene['LAMP'], f, 0, 20, 0, 3, 3, 3)
        _crown(scene['ROOF_TILE'], f, 0, 23, 0, 3, 2)
    elif kind == 'marina':
        _box(scene['TRUNK'], f, 0, 0, 0, 27, .56, 1.9)
        for i in range(5):
            a, b = 5*i-10, 6 if i % 2 else -6
            _box(scene['STUCCO_CREAM'], f, a, -.5, b, 3.3, 1.6, 9)
            _box(scene['GLASS'], f, a, 1.1, b, 2.7, 1.3, 5)
            _box(scene['STEEL'], f, a, 2.4, b, .12, 8+i, .12)
    elif kind == 'stadium':
        for i in range(24):
            a = i*math.tau/24
            c, s = math.cos(a), math.sin(a)
            section = _Frame(*f(27*c, 0, 17*s), yaw-math.atan2(27*s, 17*c), scale)
            _box(scene['STONE'], section, 0, -1, 0, 7, 11, 7.6)
            _box(scene['ROOF_SLATE'], section, 0, 10, 0, 10, .8, 8.2, base=True)
    elif kind == 'ferris_wheel':
        hub = f(0, 19, 0)
        for i, j in _CORNERS:
            _beam(scene['STEEL'], f(7*i, 0, 4*j), hub, .65*scale)
        prev = f(16, 19, 0)
        for i in range(1, 25):
            a = i*math.tau/24
            u, v = 16*math.cos(a), 19+16*math.sin(a)
            rim = f(u, v, 0)
            _beam(scene['STUCCO_CREAM'], prev, rim, .36*scale)
            if i % 2 == 0:
                _beam(scene['STEEL'], hub, rim, .15*scale)
                _box(scene['ROOF_TILE'], f, u, v-2, 0, 2, 2, 2.4, base=True)
            prev = rim
    elif kind == 'coaster':
        prev = f(23, 11, 0)
        for i in range(1, 49):
            a = i*math.tau/48
            u, v, h = 23*math.cos(a), 11*math.sin(a), 11+7*math.sin(3*a)
            rail = f(u, h, v)
            _beam(scene['ROOF_TILE'], prev, rail, .74*scale)
            if i % 2 == 0:
                _box(scene['STEEL'], f, u, 0, v, .42, h, .42)
            prev = rail
    elif kind == 'airport':
        _box(scene['STONE'], f, 0, -1, 0, 6, 26, 6)
        _box(scene['GLASS'], f, 0, 25, 0, 10, 4, 10, base=True)
        _box(scene['ROOF_SLATE'], f, 0, 29, 0, 11, .6, 11, base=True)
    else:
        _box(scene['STONE'], f, 0, -1, 0, 6, 3, 6)
        _box(scene['STUCCO_CREAM'], f, 0, 2, 0, 2.5, 11, 2.5)
        _crown(scene['STEEL'], f, 0, 13, 0, 2, 3)


def _light(scene, row, signal):
    if not _numbers(row, ('x', 'y', 'z', 'yaw')):
        return
    side = row.get('side', 1)
    if side not in (1, -1) or (signal and not _numbers(row, ('hw',))):
        return
    x, y, z, yaw = (row[k] for k in ('x', 'y', 'z', 'yaw'))
    # Light coordinates are already on the verge; junctions start at the
    # centre line. Positive local X points inwards on the right shoulder.
    offset = row['hw'] + 3.1 if signal else 3.2
    f = _Frame(x, y, z, yaw + (math.pi if side < 0 else 0))
    p = f(-offset, 0, 0)
    f = _Frame(*p, yaw + (math.pi if side < 0 else 0))
    reach = .36 if signal else 2.15
    q = f(reach, 0, 0)
    if scene.road.near(sh.LineString([(p[0], p[2]), (q[0], q[2])]), .25).size:
        return
    scene.at(x, z)
    _box(scene['STEEL'], f, 0, -.7, 0, .16, 5 if signal else 7.5, .16)
    if signal:
        _box(scene['ROOF_SLATE'], f, 0, 3, 0, .49, 1.3, .39, base=True)
        _box(scene['SIGNAL'], f, 0, 3.12, -.2, .29, .29, .055)
    else:
        _box(scene['STEEL'], f, .9, 6.7, 0, 1.85, .12, .12, base=True)
        _box(scene['LAMP'], f, 1.8, 6.53, 0, .7, .18, .32, base=True)


def _water_poly(scene, row, material, default_y=None):
    level = row.get('y', default_y)
    if level is None:
        level = default_y
    if not isinstance(level, (int, float)) or not -1e5 < level < 1e5:
        return
    try:
        shape = _polygon(row, 4096)
        clipped = scene.road.outside(shape, float(level)) if shape is not None else None
    except GEOSException:
        return
    if clipped is None or clipped.is_empty:
        return
    for part in sh.get_parts(clipped):
        if isinstance(part, sh.Polygon) and not part.is_empty and part.area >= .5:
            cx, cz = part.representative_point().coords[0]
            scene.at(cx, cz)
            _cap(scene[material], part, lambda _x, _z, y=float(level): y, repeat=20.)


def _cross_road(scene, row):
    pts = row.get('pts')
    width = row.get('w', 5.5)
    if (not isinstance(pts, list) or not 2 <= len(pts) <= 256
            or not isinstance(width, (int, float)) or not 1.5 <= width <= 40):
        return
    coords = []
    for p in pts:
        if not isinstance(p, list) or len(p) != 3 or not all(
                isinstance(v, (int, float)) and -1e6 < v < 1e6 for v in p):
            return
        coords.append(tuple(float(v) for v in p))
    arr = np.asarray(coords, dtype=np.float64)
    line = sh.LineString(arr[:, [0, 2]])
    try:
        clipped = scene.road.outside(sh.buffer(line, float(width) * .5, cap_style='flat', join_style='mitre'))
    except GEOSException:
        return
    if clipped is None or clipped.is_empty:
        return
    # Interpolate height along the cross-road polyline by nearest 2D segment.
    seg_a, seg_b = arr[:-1, [0, 2]], arr[1:, [0, 2]]
    seg_d = seg_b - seg_a
    seg_l2 = np.maximum(np.einsum('ij,ij->i', seg_d, seg_d), 1e-9)

    def elev(px, pz):
        q = np.array([px, pz])
        t = np.clip(np.einsum('ij,ij->i', q - seg_a, seg_d) / seg_l2, 0., 1.)
        proj = seg_a + seg_d * t[:, None]
        k = int(np.argmin(np.einsum('ij,ij->i', q - proj, q - proj)))
        return float(arr[k, 1] * (1. - t[k]) + arr[k + 1, 1] * t[k]) - .06

    for part in sh.get_parts(clipped):
        if isinstance(part, sh.Polygon) and not part.is_empty and part.area >= .5:
            cx, cz = part.representative_point().coords[0]
            scene.at(cx, cz)
            _cap(scene['SIDE'], part, elev, repeat=8.)


def _sign_plate(batch, steel, frame, cx, cy, cz, w, h, u0, v0, u1, v1):
    """Emit a sign board facing oncoming traffic (-local Z) with a steel backing."""
    # In _Frame (yaw = atan2(tx, tz)), +X is driver's left, -X is driver's right, +Z is forward.
    a = frame(cx + w * .5, cy - h * .5, cz)  # left-bot
    b = frame(cx - w * .5, cy - h * .5, cz)  # right-bot
    c = frame(cx - w * .5, cy + h * .5, cz)  # right-top
    d = frame(cx + w * .5, cy + h * .5, cz)  # left-top
    batch.quad_uv(a, b, c, d, (u0, v1), (u1, v1), (u1, v0), (u0, v0))
    _box(steel, frame, cx, cy - h * .5, cz + 0.04, w + 0.04, h + 0.04, 0.06, base=True)


def _sign_uv(idx: int) -> tuple[float, float, float, float]:
    c, r = idx % _SIGN_COLS, idx // _SIGN_COLS
    side = 1024.0
    cw, ch = side / _SIGN_COLS, side / _SIGN_ROWS
    return (c * cw + 1.5) / side, (r * ch + 1.5) / side, ((c + 1) * cw - 1.5) / side, ((r + 1) * ch - 1.5) / side


def _add_signs(scene, meta, sign_entries: list[tuple[str, str, str]]) -> None:
    cap = _SIGN_COLS * _SIGN_ROWS
    for row in _items(meta, 'placeSigns', 24):
        if len(sign_entries) >= cap or not _numbers(row, ('x', 'y', 'z', 'yaw')):
            continue
        name = str(row.get('name') or '').strip()
        sub = str(row.get('subtitle') or '').strip()
        if not name:
            continue
        x, y, z, yaw = (float(row[k]) for k in ('x', 'y', 'z', 'yaw'))
        hw = float(row.get('hw', 3.5))
        gantry = bool(row.get('gantry')) and 2.2 <= hw <= 16.0
        f = _Frame(x, y, z, yaw)
        scene.at(x, z)
        if gantry:
            span = hw + 2.45
            pl, pr = f(span, 0, 0), f(-span, 0, 0)
            if scene.road.near(sh.Point(pl[0], pl[2]), .2).size or scene.road.near(sh.Point(pr[0], pr[2]), .2).size:
                continue
            idx = len(sign_entries)
            sign_entries.append(('gantry', name, sub))
            _box(scene['STEEL'], f, span, -0.8, 0, 0.28, 7.2, 0.28)
            _box(scene['STEEL'], f, -span, -0.8, 0, 0.28, 7.2, 0.28)
            _box(scene['STEEL'], f, 0, 5.75, 0, span * 2.0 + 0.3, 0.42, 0.32, base=True)
            bw = min(6.4, max(3.6, span * 0.9))
            _sign_plate(scene['SIGNS'], scene['STEEL'], f, 0, 5.95, -0.22, bw, bw * 0.25, *_sign_uv(idx))
        else:
            # Non-gantry placeSigns are already placed on the verge by the compiler.
            off = 0.0 if not scene.road.near(sh.Point(x, z), -0.5).size else -(hw + 2.6)
            pl, pr = f(off - 0.55, 0, 0), f(off + 0.55, 0, 0)
            if (scene.road.near(sh.Point(pl[0], pl[2]), -0.45).size
                    or scene.road.near(sh.Point(pr[0], pr[2]), -0.45).size):
                continue
            idx = len(sign_entries)
            sign_entries.append(('place', name, sub))
            _box(scene['STEEL'], f, off - 0.55, -0.6, 0, 0.09, 3.0, 0.09)
            _box(scene['STEEL'], f, off + 0.55, -0.6, 0, 0.09, 3.0, 0.09)
            _sign_plate(scene['SIGNS'], scene['STEEL'], f, off, 2.55, -0.08, 2.8, 0.70, *_sign_uv(idx))

    for row in _items(meta, 'kmPosts', 40):
        if len(sign_entries) >= cap or not _numbers(row, ('x', 'y', 'z', 'yaw')):
            continue
        km = row.get('km')
        if not isinstance(km, (int, float)):
            continue
        x, y, z, yaw = (float(row[k]) for k in ('x', 'y', 'z', 'yaw'))
        if scene.road.near(sh.Point(x, z), -0.25).size:
            continue
        idx = len(sign_entries)
        sign_entries.append(('km', f'KM {int(round(km))}', ''))
        f = _Frame(x, y, z, yaw)
        scene.at(x, z)
        _box(scene['STEEL'], f, 0, -0.5, 0, 0.08, 1.55, 0.08)
        _sign_plate(scene['SIGNS'], scene['STEEL'], f, 0, 1.35, -0.06, 1.05, 0.34, *_sign_uv(idx))

    for row in _items(meta, 'chevrons', 320):
        if not _numbers(row, ('x', 'y', 'z', 'yaw')):
            continue
        x, y, z, yaw = (float(row[k]) for k in ('x', 'y', 'z', 'yaw'))
        if scene.road.near(sh.Point(x, z), -0.25).size:
            continue
        mat = 'chevron_R' if row.get('dir', 1) >= 0 else 'chevron_L'
        f = _Frame(x, y, z, yaw)
        scene.at(x, z)
        _box(scene['STEEL'], f, 0, -0.5, 0, 0.08, 1.8, 0.08)
        _sign_plate(scene[mat], scene['STEEL'], f, 0, 1.55, -0.06, 0.72, 0.72, 0, 0, 1, 1)

    for row in _items(meta, 'brakingBoards', 64):
        if not _numbers(row, ('x', 'y', 'z', 'yaw')):
            continue
        dist = int(row.get('dist', 100))
        dist = min((50, 100, 150, 200), key=lambda d: abs(d - dist))
        x, y, z, yaw = (float(row[k]) for k in ('x', 'y', 'z', 'yaw'))
        if scene.road.near(sh.Point(x, z), -0.25).size:
            continue
        f = _Frame(x, y, z, yaw)
        scene.at(x, z)
        _box(scene['STEEL'], f, 0, -0.5, 0, 0.09, 2.0, 0.09)
        _sign_plate(scene[f'brake_{dist}'], scene['STEEL'], f, 0, 1.65, -0.06, 0.90, 0.90, 0, 0, 1, 1)


def scenery(meta: dict, spline: np.ndarray,
            sign_entries: list[tuple[str, str, str]] | None = None) -> list[Mesh]:
    """Build bounded, visible-only scenery in east/up/south compiler metres."""
    if not isinstance(meta, dict):
        raise ValueError("Expected stage metadata dictionary")
    scene = _Scene(np.asarray(spline, dtype=np.float64))
    signs = sign_entries if sign_entries is not None else []
    _add_signs(scene, meta, signs)
    water = meta.get('water')
    if isinstance(water, dict):
        ocean_y = water.get('oceanLevelY') if water.get('hasOcean') else None
        for row in _items(water, 'oceanPolys', 256):
            _water_poly(scene, row, 'SEA', ocean_y)
        for row in _items(water, 'inlandPolys', 512):
            mat = 'RIVER' if row.get('isRiver') else 'SEA'
            _water_poly(scene, row, mat)
    for row in _items(meta, 'crossRoads', 1200):
        if scene.vertices() >= _MAX_VERTICES:
            break
        _cross_road(scene, row)
    for row in _items(meta, 'landmarks', 200):
        if scene.vertices() >= _MAX_VERTICES:
            break
        _landmark(scene, row)
    for row in _items(meta, 'polyBuildings', 2000):
        if scene.vertices() >= _MAX_VERTICES:
            break
        try:
            _building(scene, row, True)
        except GEOSException:
            continue
    for row in _items(meta, 'buildings', 4000):
        if scene.vertices() >= _MAX_VERTICES:
            break
        _building(scene, row, False)
    for row in _items(meta, 'trees', 4000):
        if scene.vertices() >= _MAX_VERTICES:
            break
        _tree(scene, row)
    for row in _items(meta, 'intersections', 400):
        if scene.vertices() >= _MAX_VERTICES:
            break
        _light(scene, row, True)
    for row in _items(meta, 'streetLights', 1200):
        if scene.vertices() >= _MAX_VERTICES:
            break
        _light(scene, row, False)
    return scene.finish()
