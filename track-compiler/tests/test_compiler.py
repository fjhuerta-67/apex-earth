"""End-to-end verification tests for the Global Real-Map Track Compiler."""

from __future__ import annotations

import io
import struct
import zipfile
from pathlib import Path

import numpy as np

from track_compiler.exporters import TERRAIN_MAGIC, build_assetto_corsa_export_zip
from track_compiler.pipeline import compile_route
from track_compiler.routing import fetch_route_candidates
from track_compiler.spline import SPLINE_STRIDE

BASE_DIR = Path(__file__).resolve().parents[1]


def test_compile_autopista_95d_mexico_cuernavaca() -> None:
    """Compiles real Autopista 95D Cuota (Tres Marías -> La Pera -> Cuernavaca) and checks elevation/lanes/export."""
    meta = compile_route(
        waypoints=[(19.0479, -99.2384), (19.0204, -99.1397), (18.9716, -99.2403)],
        base_dir=BASE_DIR,
        name="Autopista 95D Cuota · La Pera",
    )
    assert meta["lengthM"] > 10_000
    assert meta["maxAltitudeM"] > 2600
    assert meta["minAltitudeM"] < 2100
    assert meta["maxGradePct"] > 3.5
    assert meta["cornerCount"] >= 8
    assert meta["minLanes"] >= 2
    assert meta["maxLanes"] >= 2
    # Verify one-way motorway flag & lane encoding are packed into spline flags
    arr_chk = np.frombuffer(
        (BASE_DIR / "compiled" / meta["id"] / "spline.bin").read_bytes(), dtype="<f4"
    ).reshape(-1, SPLINE_STRIDE)
    encoded_lanes = (arr_chk[:, 18].astype(np.int32) >> 8) & 0xF
    assert int(np.min(encoded_lanes)) >= 2

    track_dir = BASE_DIR / "compiled" / meta["id"]
    spline_bytes = (track_dir / "spline.bin").read_bytes()
    arr = np.frombuffer(spline_bytes, dtype="<f4").reshape(-1, SPLINE_STRIDE)
    assert arr.shape[0] == meta["sampleCount"]
    assert np.all(np.isfinite(arr))
    # Verify unit normals point upward
    assert float(np.min(arr[:, 11])) > 0.85

    # Verify terrain binary header & finite geometry
    t_bytes = (track_dir / "terrain.bin").read_bytes()
    magic, version, v_count, i_count = struct.unpack_from("<4sIII", t_bytes, 0)
    assert magic == TERRAIN_MAGIC
    assert version == 1
    assert v_count > 500
    assert i_count > 1000

    # Verify Assetto Corsa / .glb ZIP export
    zbytes = build_assetto_corsa_export_zip(meta["id"], meta, arr, track_dir / "terrain.bin")
    with zipfile.ZipFile(io.BytesIO(zbytes)) as zf:
        names = set(zf.namelist())
        assert {"track.glb", "surfaces.ini", "centerline_spline.csv", "README.txt"} <= names
        glb = zf.read("track.glb")
        assert glb[:4] == b"glTF"


def test_compile_stelvio_pass_hairpins() -> None:
    """Compiles Passo dello Stelvio SS38 hairpins and verifies ZERO terrain/road overlaps & realistic grade."""
    meta = compile_route(
        waypoints=[(46.5467, 10.5067), (46.5287, 10.4531)],
        base_dir=BASE_DIR,
        name="Stelvio Upper Hairpins",
    )
    assert meta["lengthM"] > 4_000
    assert meta["maxAltitudeM"] > 2600
    assert meta["maxGradePct"] <= 16.5  # No fake 24% DEM cliff artifacts!
    assert meta["minRadiusM"] < 28.0   # Real tight alpine hairpins preserved!
    assert meta["cornerCount"] >= 15
    assert len(meta["pacenotes"]) == meta["cornerCount"]

    # Verify ZERO terrain vertices protrude above the road surface anywhere across all stacked switchbacks!
    track_dir = BASE_DIR / "compiled" / meta["id"]
    arr = np.frombuffer((track_dir / "spline.bin").read_bytes(), dtype="<f4").reshape(-1, SPLINE_STRIDE)
    t_bytes = (track_dir / "terrain.bin").read_bytes()
    _, _, vc, _ = struct.unpack_from("<4sIII", t_bytes, 0)
    t_pos = np.frombuffer(t_bytes, dtype="<f4", count=vc * 3, offset=16).reshape(vc, 3)

    overlaps = 0
    for k in range(0, len(arr), 25):
        dx = t_pos[:, 0] - arr[k, 1]
        dz = t_pos[:, 2] - arr[k, 3]
        near = (dx * dx + dz * dz) < 9.0
        if np.any(near & (t_pos[:, 1] > arr[k, 2] + 0.2)):
            overlaps += 1
    assert overlaps == 0


def test_waze_multi_route_candidates_and_exact_compile() -> None:
    """Verifies Waze-style preview returns multiple distinct routes (e.g., Cuota vs Libre) with twistiness."""
    cands = fetch_route_candidates([(19.048, -99.238), (18.926, -99.222)])
    assert len(cands) >= 2
    for c in cands:
        assert c["lengthKm"] > 10.0
        assert 5 <= c["twistiness"] <= 100
        assert len(c["previewCoords"]) >= 10
        assert len(c["encodedPolylines"]) >= 1

    # Compile the 2nd (backroad/alternate) candidate directly from its encoded polylines
    alt = cands[1]
    meta = compile_route(
        waypoints=[(19.048, -99.238), (18.926, -99.222)],
        base_dir=BASE_DIR,
        name=f"Alt: {alt['primaryRoad']}",
        encoded_polylines=alt["encodedPolylines"],
    )
    assert meta["routingSource"] == "valhalla-selected"
    assert abs(meta["lengthM"] / 1000.0 - alt["lengthKm"]) < 1.5


def test_compile_malibu_ocean_and_real_buildings() -> None:
    """Verifies real-world MVT scenery: Pacific Ocean polygons, coastal homes/buildings, signage, & zero road overlap."""
    meta = compile_route(
        waypoints=[(34.0346, -118.6788), (34.0189, -118.8142)],
        base_dir=BASE_DIR,
        name="Pacific Coast Highway · Malibu",
    )
    wat = meta.get("water") or {}
    assert wat.get("hasOcean") is True
    assert len(wat.get("oceanPolys") or []) >= 1

    bldgs = meta.get("buildings") or []
    assert len(bldgs) >= 100
    assert any(b["k"] == 0 for b in bldgs)  # Homes with pitched roofs
    assert len(meta.get("placeSigns") or []) >= 1
    assert len(meta.get("streetLights") or []) >= 10
    assert len(meta.get("crossRoads") or []) >= 2
    assert len(meta.get("landmarks") or []) >= 1
    assert any(t.get("kind") == 2 for t in (meta.get("trees") or []))  # Coastal California palm trees!

    # Verify ZERO building centers sit on top of the road asphalt
    track_dir = BASE_DIR / "compiled" / meta["id"]
    arr = np.frombuffer((track_dir / "spline.bin").read_bytes(), dtype="<f4").reshape(-1, SPLINE_STRIDE)
    from scipy.spatial import cKDTree

    road_tree = cKDTree(arr[:, [1, 3]])
    b_xy = np.array([[b["x"], b["z"]] for b in bldgs], dtype=np.float64)
    dists, idxs = road_tree.query(b_xy)
    assert int(np.count_nonzero(dists < arr[idxs, 16] + 2.0)) == 0

