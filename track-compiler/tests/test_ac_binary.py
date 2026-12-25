"""Independent structural and geometric checks for our point-to-point KN5 v5 exports.

No exporter or game dependency. Run `uv run python tests/test_ac_binary.py courses.zip`.
This checks our static profile, not every legal KN5 variant or game compatibility.
Format reference: https://github.com/moppius/blender-assetto-corsa-tools/tree/main/exporter
"""
from __future__ import annotations

import argparse
import json
import struct
import zipfile
from pathlib import Path

import numpy as np


SPAWNS = {"AC_PIT_0": 8.0, "AC_HOTLAP_START_0": 16.0, "AC_START_0": 24.0}
GATES = ("AC_AB_START", "AC_AB_FINISH")
SHADER_SAMPLERS = {
    "ksPerPixel": {("txDiffuse", 0)},
    "ksTree": {("txDiffuse", 0)},
    "ksPerPixelNM": {("txDiffuse", 0), ("txNormal", 1)},
    "ksMultilayer_fresnel_nm": {
        ("txDiffuse", 0), ("txMask", 1),
        ("txDetailR", 2), ("txDetailG", 3), ("txDetailB", 4), ("txDetailA", 5),
        ("txDetailNM", 21),
    },
}


def _check(ok: bool, why: str) -> None:
    if not ok:
        raise ValueError(why)


class _Reader:
    def __init__(self, blob: bytes):
        self.data = memoryview(blob)
        self.pos = 0

    def take(self, n: int) -> memoryview:
        start = self.pos
        _check(0 <= n <= len(self.data) - start, f"Truncated KN5 at byte {start}: expected {n} bytes")
        self.pos += n
        return self.data[start:self.pos]

    def u32(self) -> int:
        return struct.unpack("<I", self.take(4))[0]

    def flag(self) -> int:
        value = self.take(1)[0]
        _check(value in (0, 1), f"Invalid boolean at byte {self.pos - 1}")
        return value

    def text(self) -> str:
        size = self.u32()
        _check(0 < size <= 4096, f"Invalid name length at byte {self.pos - 4}")
        text = self.take(size).tobytes().decode("utf-8")
        _check(text.isprintable(), f"Invalid name at byte {self.pos - size}")
        return text

    def floats(self, count: int) -> np.ndarray:
        values = np.frombuffer(self.take(4 * count), dtype="<f4")
        _check(np.isfinite(values).all(), f"Non-finite float in block ending at byte {self.pos}")
        return values

    def transform(self, name: str) -> np.ndarray:
        matrix = self.floats(16).reshape(4, 4).astype(float)
        _check(np.allclose(matrix[:, 3], (0, 0, 0, 1)), f"{name}: malformed homogeneous matrix")
        basis = matrix[:3, :3]
        _check(np.allclose(basis @ basis.T, np.eye(3), atol=1e-3) and np.linalg.det(basis) > .999,
               f"{name}: non-unit, skewed or mirrored local axes")
        return matrix


def _dds(payload: memoryview, name: str) -> None:
    _check(len(payload) >= 128 and payload[:4] == b"DDS ", f"{name}: expected DDS header")
    header_size, _, height, width = struct.unpack_from("<4I", payload, 4)
    pf_size, _, code, bits = struct.unpack_from("<II4sI", payload, 76)
    _check(header_size == 124 and pf_size == 32 and 0 < min(width, height) <= max(width, height) <= 16384,
           f"{name}: invalid DDS dimensions/header")
    mips = max(1, struct.unpack_from("<I", payload, 28)[0])
    _check(mips <= max(width, height).bit_length(), f"{name}: invalid DDS mip count")
    block = {b"DXT1": 8, b"DXT3": 16, b"DXT5": 16}.get(code)
    _check(block or (code == bytes(4) and bits in (8, 16, 24, 32)), f"{name}: unexpected DDS pixel format")
    needed = 128
    for _ in range(mips):
        if block:
            needed += ((width + 3) // 4) * ((height + 3) // 4) * block
        else:
            needed += width * height * (bits // 8)
        width, height = max(1, width // 2), max(1, height // 2)
    _check(len(payload) >= needed, f"{name}: truncated DDS pixel data")


def _assets(r: _Reader) -> tuple[int, list[tuple[str, bool]]]:
    textures: set[str] = set()
    for _ in range(r.u32()):
        _check(r.u32() == 1, "Expected active embedded texture")
        name = r.text()
        _check(name not in textures, f"Duplicate texture {name}")
        _dds(r.take(r.u32()), name)
        textures.add(name)
    materials: set[str] = set()
    mat_info: list[tuple[str, bool]] = []
    for _ in range(r.u32()):
        name = r.text()
        shader = r.text()
        _check(name not in materials and shader in SHADER_SAMPLERS,
               f"{name}: duplicate material or unsupported shader {shader}")
        materials.add(name)
        _check(r.take(1)[0] <= 2, f"{name}: invalid blend mode")
        alpha_tested = bool(r.flag())
        _check(r.u32() <= 2, f"{name}: invalid depth mode")
        properties: set[str] = set()
        for _ in range(r.u32()):
            prop = r.text()
            _check(prop not in properties, f"{name}: repeated shader property {prop}")
            properties.add(prop)
            r.floats(10)  # Scalar, vec2, vec3, vec4.
        seen_samplers: set[tuple[str, int]] = set()
        for _ in range(r.u32()):
            sampler = r.text()
            slot = r.u32()
            tex = r.text()
            _check((sampler, slot) not in seen_samplers, f"{name}: duplicate sampler {sampler}@{slot}")
            _check(tex in textures, f"{name}: missing texture {tex}")
            seen_samplers.add((sampler, slot))
        _check(seen_samplers == SHADER_SAMPLERS[shader],
               f"{name}: samplers {sorted(seen_samplers)} != expected for {shader}")
        mat_info.append((shader, alpha_tested))
    _check(textures and materials, "Missing textures or materials")
    return len(textures), mat_info


def _mesh(r: _Reader, name: str, mat_info: list[tuple[str, bool]]) -> tuple[np.ndarray, np.ndarray, bool, str, bool]:
    r.flag()  # Cast shadows.
    _check(r.flag() == 1, f"{name}: hidden mesh")
    r.flag()  # Transparent.
    count = r.u32()
    _check(3 <= count <= 65536, f"{name}: vertex count outside uint16 address space")
    data = r.floats(11 * count).reshape(count, 11)  # position, normal, UV, tangent
    pos = data[:, :3].astype(float)
    normal = data[:, 3:6].astype(float)
    _check(np.allclose(np.linalg.norm(normal, axis=1), 1, atol=.01), f"{name}: non-unit vertex normals")
    indices = r.u32()
    _check(indices > 0 and indices % 3 == 0, f"{name}: invalid triangle index count")
    tri = np.frombuffer(r.take(indices * 2), dtype="<u2").reshape(-1, 3)
    _check(tri.max() < count, f"{name}: index out of bounds")
    mat_idx = r.u32()
    _check(mat_idx < len(mat_info), f"{name}: material out of bounds")
    shader, alpha_tested = mat_info[mat_idx]
    r.u32()  # Layer.
    near, far, x, y, z, radius = r.floats(6).astype(float)
    _check(near >= 0 and (far == 0 or far > near), f"{name}: invalid LOD distances")
    distances = np.linalg.norm(pos - [x, y, z], axis=1)
    _check(0 < radius and distances.max() <= radius * 1.00001 + .002, f"{name}: invalid bounding sphere")
    renderable = bool(r.flag())
    if not renderable:
        _check(name.startswith("1WALL"), f"{name}: non-renderable mesh outside 1WALL collision walls")
    for i in range(0, len(tri), 32768):
        part = tri[i:i + 32768]
        a, b, c = pos[part].transpose(1, 0, 2)
        cross = np.cross(b - a, c - a)
        _check(np.all(np.linalg.norm(cross, axis=1) > 1e-9), f"{name}: degenerate triangle")
        if shader != "ksTree":
            signs = np.einsum("ij,ij->i", cross, normal[part].sum(axis=1))
            _check(np.all(signs > 0), f"{name}: {np.count_nonzero(signs <= 0)} faces disagree with normals")
        if name.startswith("1ROAD"):
            _check(np.all(cross[:, 1] > 0), f"{name}: inverted drivable faces")
    return pos, tri, renderable, shader, alpha_tested


def _over_road(roads: list[tuple[np.ndarray, np.ndarray]], point: np.ndarray) -> float:
    """Vertical clearance from nearest physical main-road triangle under XZ."""
    heights = []
    for pos, tri in roads:
        if np.any(point < pos.min(axis=0) - 3) or np.any(point > pos.max(axis=0) + 3):
            continue
        a, b, c = pos[tri].transpose(1, 0, 2)
        ab, ac, ap = b - a, c - a, point - a
        det = ab[:, 0] * ac[:, 2] - ac[:, 0] * ab[:, 2]
        valid = np.abs(det) > 1e-12
        safe = np.where(valid, det, 1.0)
        u = (ap[:, 0] * ac[:, 2] - ac[:, 0] * ap[:, 2]) / safe
        v = (ab[:, 0] * ap[:, 2] - ap[:, 0] * ab[:, 2]) / safe
        inside = valid & (u >= -1e-5) & (v >= -1e-5) & (u + v <= 1.00001)
        heights.extend((a[:, 1] + u * ab[:, 1] + v * ac[:, 1])[inside])
    _check(bool(heights), f"No 1ROAD_MAIN surface under {point.tolist()}")
    return float(point[1] - min(heights, key=lambda h: abs(point[1] - h)))


def _markers(nodes: dict[str, np.ndarray], roads: list, spline: np.ndarray | None) -> dict:
    required = set(SPAWNS) | {f"{gate}_{side}" for gate in GATES for side in "LR"}
    _check(required <= nodes.keys(), f"Missing dummies: {sorted(required - nodes.keys())}")
    points = {name: m[3, :3] for name, m in nodes.items()}
    run = points["AC_START_0"] - points["AC_PIT_0"]
    clearance = {}
    for name in SPAWNS:
        _check(nodes[name][1, 1] > .85 and nodes[name][2, :3] @ run > 0,
               f"{name}: expected +Y up, +Z forward along the start straight")
        height = _over_road(roads, points[name])
        _check(.20 < height < .70, f"{name}: invalid road clearance {height:.3f} m")
        clearance[name] = round(height, 4)
    for gate in GATES:
        left, right = points[gate + "_L"], points[gate + "_R"]
        _check(np.linalg.norm(right - left) > 3, f"{gate}: collapsed timing gate")
        _check(abs(_over_road(roads, (left + right) / 2)) < 3, f"{gate}: gate center detached from road")
    if spline is None:
        return clearance
    arr = np.asarray(spline, dtype=float)
    _check(arr.ndim == 2 and arr.shape[1] == 19 and len(arr) >= 2 and np.isfinite(arr).all()
           and np.all(np.diff(arr[:, 0]) > 0), "Expected ordered N x 19 compiler spline")
    xyz = arr[:, 1:4]
    origin = (xyz.min(axis=0) + xyz.max(axis=0)) / 2
    for name, distance in SPAWNS.items():
        row = arr[np.argmin(abs(arr[:, 0] - distance))]
        target = row[1:4] - origin + .42 * row[10:13]
        _check(np.linalg.norm(points[name] - target) < .1, f"{name}: unexpected position relative to centerline")
        _check(nodes[name][2, :3] @ row[4:7] > .95 and nodes[name][1, :3] @ row[10:13] > .95,
               f"{name}: orientation disagrees with the spline")
    length = arr[-1, 0]
    for gate, distance in zip(GATES, (40., length - min(220., length * .1))):
        row = arr[np.argmin(abs(arr[:, 0] - distance))]
        center = row[1:4] - origin
        left, right = points[gate + "_L"] - center, points[gate + "_R"] - center
        _check(left @ row[7:10] <= -row[16] + .1 and right @ row[7:10] >= row[16] - .1,
               f"{gate}: gate reversed or fails to span the road")
        _check(np.linalg.norm((left + right) / 2) < 3 and abs((right - left) @ row[4:7]) < 1.0,
               f"{gate}: gate displaced or skewed relative to centerline")
    return clearance


def validate_kn5(blob: bytes, spline: np.ndarray | None = None) -> dict:
    """Return JSON-ready statistics or raise ValueError on a profile mismatch."""
    r = _Reader(blob)
    _check(r.take(6) == b"sc6969" and r.u32() == 5, "Expected sc6969 static KN5 v5")
    textures, mat_info = _assets(r)
    _check(r.u32() == 1 and r.text() == "ROOT", "Expected a single class-1 ROOT")
    children = r.u32()
    _check(r.flag() and np.allclose(r.transform("ROOT"), np.eye(4)), "Expected active identity ROOT")
    nodes, names, roads = {}, set(), []
    shader_counts: dict[str, int] = {}
    lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
    vertices = triangles = collision = road_faces = wall_faces = max_vertices = 0
    renderable_meshes = invisible_walls = alpha_tested_meshes = 0
    for _ in range(children):
        kind, name = r.u32(), r.text()
        _check(name not in names, f"Duplicate node {name}")
        names.add(name)
        _check(r.u32() == 0 and r.flag(), f"{name}: not an active leaf")
        if kind == 1:
            nodes[name] = r.transform(name)
            continue
        _check(kind == 2, f"{name}: unexpected node class {kind}")
        pos, tri, renderable, shader, alpha_tested = _mesh(r, name, mat_info)
        shader_counts[shader] = shader_counts.get(shader, 0) + 1
        if renderable:
            renderable_meshes += 1
        else:
            invisible_walls += 1
        if alpha_tested:
            alpha_tested_meshes += 1
        lo, hi = np.minimum(lo, pos.min(axis=0)), np.maximum(hi, pos.max(axis=0))
        vertices += len(pos)
        triangles += len(tri)
        max_vertices = max(max_vertices, len(pos))
        if name[0].isdigit():
            _check(name.startswith(("1ROAD", "1WALL")), f"{name}: unexpected physical surface")
            collision += 1
            if name.startswith("1ROAD"):
                road_faces += len(tri)
            else:
                wall_faces += len(tri)
        if name.startswith("1ROAD_MAIN"):
            roads.append((pos, tri))
    _check(r.pos == len(blob), f"Unparsed bytes at offset {r.pos}")
    _check(roads and wall_faces and road_faces, "Missing physical road or wall")
    for prefix in ("1ROAD_SHOULDERS", "1WALL_LEFT", "1WALL_RIGHT"):
        _check(any(name.startswith(prefix) and name not in nodes for name in names), f"Missing {prefix}")
    clearance = _markers(nodes, roads, spline)
    return dict(version=5, textures=textures, materials=len(mat_info), meshes=children - len(nodes),
                vertices=vertices, triangles=triangles, max_mesh_vertices=max_vertices,
                visible_meshes=children - len(nodes), renderable_meshes=renderable_meshes,
                invisible_collision_meshes=invisible_walls, alpha_tested_meshes=alpha_tested_meshes,
                shaders=shader_counts, collision_meshes=collision,
                road_triangles=road_faces, wall_triangles=wall_faces, dummies=sorted(nodes),
                gates=len(GATES), bounds=[lo.tolist(), hi.tolist()], spawn_clearance_m=clearance,
                spline_checked=spline is not None)


def _find_spline(track_id: str, compiled_dir: Path | None) -> np.ndarray | None:
    if compiled_dir is None or not compiled_dir.is_dir():
        return None
    for candidate in compiled_dir.iterdir():
        if "apex_" + candidate.name.replace("-", "_") == track_id:
            spline_path = candidate / "spline.bin"
            if spline_path.is_file():
                return np.frombuffer(spline_path.read_bytes(), dtype="<f4").reshape(-1, 19)
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", nargs="+", type=Path, help="Generated AC track ZIP or .kn5 files")
    parser.add_argument("--compiled", type=Path, default=Path(__file__).resolve().parents[1] / "compiled",
                        help="Optional compiled stages directory for spline cross-checks")
    args = parser.parse_args(argv)
    results = {}
    for target in args.archives:
        if target.suffix.lower() == ".kn5":
            results[target.name] = validate_kn5(target.read_bytes(), _find_spline(target.stem, args.compiled))
            continue
        with zipfile.ZipFile(target) as zf:
            _check(zf.testzip() is None, f"{target.name}: corrupt ZIP")
            kn5s = [n for n in zf.namelist() if n.endswith(".kn5")]
            _check(len(kn5s) == 1, f"{target.name}: expected exactly one .kn5, found {kn5s}")
            member = kn5s[0]
            parts = member.split("/")
            _check(len(parts) == 4 and parts[:2] == ["content", "tracks"] and parts[3] == parts[2] + ".kn5",
                   f"{target.name}: unexpected path {member}")
            spline = _find_spline(parts[2], args.compiled)
            results[target.name] = validate_kn5(zf.read(member), spline)
    print(json.dumps(results, indent=2))
    return 0


def test_validate_kn5_rejects_bad_header() -> None:
    try:
        validate_kn5(b"not a kn5")
    except ValueError:
        return
    raise AssertionError("Expected ValueError for invalid header")


if __name__ == "__main__":
    raise SystemExit(main())
