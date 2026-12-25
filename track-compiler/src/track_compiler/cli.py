"""CLI for compiling any real-world road into .rmtrack & optional Assetto Corsa / .glb export."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from .exporters import build_assetto_corsa_export_zip
from .pipeline import compile_route
from .routing import CURATED_PRESETS
from .spline import SPLINE_STRIDE


def _parse_point(raw: str) -> tuple[float, float]:
    parts = raw.split(",")
    if len(parts) != 2:
        raise argparse.ArgumentTypeError(f"Expected 'lat,lon', got '{raw}'")
    return (float(parts[0].strip()), float(parts[1].strip()))


def main() -> None:
    parser = argparse.ArgumentParser(description="Compile any real-world road into a sim track.")
    parser.add_argument("--preset", type=str, help="Curated preset ID (e.g. mexico-cuernavaca-95d)")
    parser.add_argument("--waypoint", "-w", action="append", type=_parse_point, help="lat,lon waypoint (repeat >=2)")
    parser.add_argument("--name", type=str, default=None, help="Custom display name")
    parser.add_argument("--avoid-highways", action="store_true", help="Prefer mountain backroads over motorways")
    parser.add_argument("--export-zip", type=Path, default=None, help="Also export .glb + Assetto Corsa ZIP")
    args = parser.parse_args()

    base_dir = Path(__file__).resolve().parents[2]
    waypoints: list[tuple[float, float]] = []
    name = args.name

    if args.preset:
        match = next((p for p in CURATED_PRESETS if p["id"] == args.preset), None)
        if not match:
            ids = ", ".join(p["id"] for p in CURATED_PRESETS)
            raise SystemExit(f"Unknown preset '{args.preset}'. Available: {ids}")
        waypoints = [(float(a), float(b)) for a, b in match["waypoints"]]
        name = name or str(match["name"])
    elif args.waypoint and len(args.waypoint) >= 2:
        waypoints = args.waypoint
    else:
        raise SystemExit("Provide either --preset <id> or at least two --waypoint lat,lon arguments.")

    meta = compile_route(
        waypoints=waypoints,
        base_dir=base_dir,
        name=name,
        avoid_highways=args.avoid_highways,
    )
    print(
        f"Compiled '{meta['name']}' [{meta['id']}] in {meta['compileTimeS']}s: "
        f"{meta['lengthM'] / 1000:.2f} km | alt {meta['minAltitudeM']:.0f}-{meta['maxAltitudeM']:.0f} m "
        f"| max grade {meta['maxGradePct']}% | {meta['cornerCount']} corners (min R={meta['minRadiusM']} m)"
    )

    if args.export_zip:
        d = base_dir / "compiled" / meta["id"]
        spline_packed = np.frombuffer((d / "spline.bin").read_bytes(), dtype="<f4").reshape(-1, SPLINE_STRIDE)
        zbytes = build_assetto_corsa_export_zip(
            track_id=meta["id"],
            meta=json.loads((d / "meta.json").read_text(encoding="utf-8")),
            spline_packed=spline_packed,
            terrain_bin_path=d / "terrain.bin",
        )
        args.export_zip.write_bytes(zbytes)
        print(f"Exported Assetto Corsa / .glb bundle -> {args.export_zip}")


if __name__ == "__main__":
    main()
