"""Binary .rmtrack bundle writer & external .glb / Assetto Corsa track package exporter."""

from __future__ import annotations

import csv
import io
import json
import struct
import zipfile
from pathlib import Path
from typing import Any

import numpy as np
import trimesh

from .spline import CompiledSpline
from .terrain import CompiledTerrain

TERRAIN_MAGIC = b"RMTR"
TERRAIN_VERSION = 1


def write_rmtrack_bundle(
    out_dir: Path,
    meta: dict[str, Any],
    spline: CompiledSpline,
    terrain: CompiledTerrain,
) -> Path:
    """
    Writes a zero-copy-friendly .rmtrack bundle directory:
      - meta.json    (stage stats, pacenotes, props, elevation/map preview)
      - spline.bin   (raw little-endian Float32Array, shape N x 19)
      - terrain.bin  (header [magic, version, vertCount, idxCount] + pos + norm + col + indices)
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "meta.json").write_text(json.dumps(meta), encoding="utf-8")

    # Packed spline Float32Array (little-endian)
    spline_le = np.ascontiguousarray(spline.packed, dtype="<f4")
    (out_dir / "spline.bin").write_bytes(spline_le.tobytes())

    # Packed terrain binary
    pos = np.ascontiguousarray(terrain.positions, dtype="<f4")
    nrm = np.ascontiguousarray(terrain.normals, dtype="<f4")
    col = np.ascontiguousarray(terrain.colors, dtype="<f4")
    idx = np.ascontiguousarray(terrain.indices, dtype="<u4")

    header = struct.pack("<4sIII", TERRAIN_MAGIC, TERRAIN_VERSION, int(pos.shape[0]), int(idx.shape[0]))
    with (out_dir / "terrain.bin").open("wb") as f:
        f.write(header)
        f.write(pos.tobytes())
        f.write(nrm.tobytes())
        f.write(col.tobytes())
        f.write(idx.tobytes())

    return out_dir


def _build_road_mesh_trimesh(spline: CompiledSpline) -> tuple[trimesh.Trimesh, trimesh.Trimesh, trimesh.Trimesh]:
    """Builds scaled 3D road asphalt + left/right wall meshes using Assetto Corsa conventions."""
    step = 2  # Every 4 m keeps GLB lean while preserving tight hairpins
    idxs = np.arange(0, len(spline.s), step, dtype=np.int64)
    if idxs[-1] != len(spline.s) - 1:
        idxs = np.append(idxs, len(spline.s) - 1)

    n = len(idxs)
    x = spline.x[idxs]
    y = spline.y[idxs]
    z = spline.z[idxs]
    rx = spline.rx[idxs]
    ry = spline.ry[idxs]
    rz = spline.rz[idxs]
    hw = spline.half_width[idxs] + 1.4  # include paved shoulder

    left_v = np.stack([x - rx * hw, y - ry * hw, z - rz * hw], axis=-1)
    right_v = np.stack([x + rx * hw, y + ry * hw, z + rz * hw], axis=-1)
    verts = np.empty((n * 2, 3), dtype=np.float32)
    verts[0::2] = left_v
    verts[1::2] = right_v

    faces = np.empty(((n - 1) * 2, 3), dtype=np.uint32)
    i0 = np.arange(n - 1, dtype=np.uint32) * 2
    faces[0::2] = np.stack([i0, i0 + 1, i0 + 2], axis=-1)
    faces[1::2] = np.stack([i0 + 1, i0 + 3, i0 + 2], axis=-1)
    road_mesh = trimesh.Trimesh(vertices=verts, faces=faces, process=False)

    def make_wall(side: float) -> trimesh.Trimesh:
        off = hw + 2.6
        base = np.stack([x + rx * side * off, y + ry * side * off, z + rz * side * off], axis=-1)
        top = base.copy()
        top[:, 1] += 1.25
        wv = np.empty((n * 2, 3), dtype=np.float32)
        wv[0::2] = base
        wv[1::2] = top
        wf = np.empty(((n - 1) * 2, 3), dtype=np.uint32)
        if side > 0:
            wf[0::2] = np.stack([i0, i0 + 2, i0 + 1], axis=-1)
            wf[1::2] = np.stack([i0 + 1, i0 + 2, i0 + 3], axis=-1)
        else:
            wf[0::2] = np.stack([i0, i0 + 1, i0 + 2], axis=-1)
            wf[1::2] = np.stack([i0 + 1, i0 + 3, i0 + 2], axis=-1)
        return trimesh.Trimesh(vertices=wv, faces=wf, process=False)

    return road_mesh, make_wall(-1.0), make_wall(1.0)


def build_assetto_corsa_export_zip(
    track_id: str,
    meta: dict[str, Any],
    spline_packed: np.ndarray,
    terrain_bin_path: Path,
) -> bytes:
    """
    Exports a compiled track into a downloadable ZIP containing:
      - track.glb (Assetto Corsa named meshes: 1ROAD_ASPHALT, 1GRASS_TERRAIN, 1WALL_LEFT, 1WALL_RIGHT)
      - surfaces.ini (AC starter surface physics definitions)
      - centerline_spline.csv (s, x, y, z, curvature, grade, banking_deg, half_width_m)
      - README.txt
    """
    # Reconstruct minimal spline view from packed Float32Array
    n = spline_packed.shape[0]
    s = spline_packed[:, 0]
    x = spline_packed[:, 1]
    y = spline_packed[:, 2]
    z = spline_packed[:, 3]
    rx = spline_packed[:, 7]
    ry = spline_packed[:, 8]
    rz = spline_packed[:, 9]
    curv = spline_packed[:, 13]
    grade = spline_packed[:, 14]
    bank = spline_packed[:, 15]
    hw = spline_packed[:, 16]

    # Build road & wall meshes
    step = 2
    idxs = np.arange(0, n, step, dtype=np.int64)
    if idxs[-1] != n - 1:
        idxs = np.append(idxs, n - 1)
    m = len(idxs)
    hw_s = hw[idxs] + 1.4
    lv = np.stack([x[idxs] - rx[idxs] * hw_s, y[idxs] - ry[idxs] * hw_s, z[idxs] - rz[idxs] * hw_s], axis=-1)
    rv = np.stack([x[idxs] + rx[idxs] * hw_s, y[idxs] + ry[idxs] * hw_s, z[idxs] + rz[idxs] * hw_s], axis=-1)
    r_verts = np.empty((m * 2, 3), dtype=np.float32)
    r_verts[0::2] = lv
    r_verts[1::2] = rv
    i0 = np.arange(m - 1, dtype=np.uint32) * 2
    r_faces = np.empty(((m - 1) * 2, 3), dtype=np.uint32)
    r_faces[0::2] = np.stack([i0, i0 + 1, i0 + 2], axis=-1)
    r_faces[1::2] = np.stack([i0 + 1, i0 + 3, i0 + 2], axis=-1)
    road_mesh = trimesh.Trimesh(vertices=r_verts, faces=r_faces, process=False)

    def make_wall(side: float) -> trimesh.Trimesh:
        off = hw_s + 2.6
        base = np.stack(
            [x[idxs] + rx[idxs] * side * off, y[idxs] + ry[idxs] * side * off, z[idxs] + rz[idxs] * side * off],
            axis=-1,
        )
        top = base.copy()
        top[:, 1] += 1.25
        wv = np.empty((m * 2, 3), dtype=np.float32)
        wv[0::2] = base
        wv[1::2] = top
        wf = np.empty(((m - 1) * 2, 3), dtype=np.uint32)
        if side > 0:
            wf[0::2] = np.stack([i0, i0 + 2, i0 + 1], axis=-1)
            wf[1::2] = np.stack([i0 + 1, i0 + 2, i0 + 3], axis=-1)
        else:
            wf[0::2] = np.stack([i0, i0 + 1, i0 + 2], axis=-1)
            wf[1::2] = np.stack([i0 + 1, i0 + 3, i0 + 2], axis=-1)
        return trimesh.Trimesh(vertices=wv, faces=wf, process=False)

    scene = trimesh.Scene()
    scene.add_geometry(road_mesh, node_name="1ROAD_ASPHALT", geom_name="1ROAD_ASPHALT")
    scene.add_geometry(make_wall(-1.0), node_name="1WALL_LEFT", geom_name="1WALL_LEFT")
    scene.add_geometry(make_wall(1.0), node_name="1WALL_RIGHT", geom_name="1WALL_RIGHT")

    # Add topographic terrain mesh if available
    if terrain_bin_path.exists():
        raw = terrain_bin_path.read_bytes()
        _, _, v_count, idx_count = struct.unpack_from("<4sIII", raw, 0)
        off = 16
        t_pos = np.frombuffer(raw, dtype="<f4", count=v_count * 3, offset=off).reshape(v_count, 3)
        off += v_count * 3 * 4
        off += v_count * 3 * 4  # skip normals
        t_col = np.frombuffer(raw, dtype="<f4", count=v_count * 3, offset=off).reshape(v_count, 3)
        off += v_count * 3 * 4
        t_idx = np.frombuffer(raw, dtype="<u4", count=idx_count, offset=off).reshape(-1, 3)
        v_rgba = np.hstack([np.clip(t_col * 255.0, 0, 255).astype(np.uint8), np.full((v_count, 1), 255, dtype=np.uint8)])
        terr_mesh = trimesh.Trimesh(vertices=t_pos, faces=t_idx, vertex_colors=v_rgba, process=False)
        scene.add_geometry(terr_mesh, node_name="1GRASS_TERRAIN", geom_name="1GRASS_TERRAIN")

    glb_bytes = scene.export(file_type="glb")

    # Centerline CSV
    csv_buf = io.StringIO()
    writer = csv.writer(csv_buf)
    writer.writerow(["s_m", "x_m", "y_m", "z_m", "curvature_inv_m", "grade", "banking_deg", "half_width_m"])
    for k in range(n):
        writer.writerow([
            f"{s[k]:.2f}",
            f"{x[k]:.3f}",
            f"{y[k]:.3f}",
            f"{z[k]:.3f}",
            f"{curv[k]:.6f}",
            f"{grade[k]:.5f}",
            f"{float(np.degrees(bank[k])):.3f}",
            f"{hw[k]:.2f}",
        ])

    surfaces_ini = """[SURFACE_0]
KEY=ROAD
FRICTION=0.98
DAMPING=0
WAV=
WAV_PITCH=0
FF_EFFECT=NULL
DIRT_ADDITIVE=0
IS_VALID_TRACK=1
BLACK_FLAG_TIME=0
SIN_HEIGHT=0.0025
SIN_LENGTH=0.8
IS_PITLANE=0
VIBRATION_GAIN=0.12
VIBRATION_LENGTH=1.2

[SURFACE_1]
KEY=GRASS
FRICTION=0.55
DAMPING=0.18
WAV=grass.wav
WAV_PITCH=0
FF_EFFECT=0
DIRT_ADDITIVE=0.8
IS_VALID_TRACK=0
BLACK_FLAG_TIME=0
SIN_HEIGHT=0.03
SIN_LENGTH=1.6
IS_PITLANE=0
VIBRATION_GAIN=0.45
VIBRATION_LENGTH=0.7
"""

    readme = f"""Real-Map Hardcore Sim Track Export: {meta.get('name', track_id)}
Length: {meta.get('lengthM', 0) / 1000:.2f} km
Altitude: {meta.get('minAltitudeM', 0):.0f} m - {meta.get('maxAltitudeM', 0):.0f} m (max grade {meta.get('maxGradePct', 0):.1f}%)
Corners detected: {meta.get('cornerCount', 0)} (tightest radius {meta.get('minRadiusM', 0):.1f} m)

Contents:
- track.glb: Scaled 1:1 meter meshes named per Assetto Corsa conventions (1ROAD_ASPHALT, 1GRASS_TERRAIN, 1WALL_LEFT, 1WALL_RIGHT).
  Import into Blender -> export FBX -> ksEditor to build a .kn5 track, or import directly into BeamNG.drive.
- surfaces.ini: Starter Assetto Corsa surface physics definitions.
- centerline_spline.csv: Arc-length C^2 road geometry, curvature, grade, and banking table.
"""

    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("track.glb", glb_bytes)
        zf.writestr("surfaces.ini", surfaces_ini)
        zf.writestr("centerline_spline.csv", csv_buf.getvalue())
        zf.writestr("README.txt", readme)
    return zip_buf.getvalue()
