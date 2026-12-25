"""FastAPI server exposing the Global Real-Map Track Compiler to the Sim Client."""

from __future__ import annotations

import json
import os
from pathlib import Path
from threading import BoundedSemaphore
from typing import Any

import numpy as np
import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from .exporters import build_assetto_corsa_export_zip
from .pipeline import compile_route, list_compiled_tracks
from .routing import CURATED_PRESETS, fetch_route_candidates, search_places
from .spline import SPLINE_STRIDE

BASE_DIR = Path(os.environ.get("TRACK_COMPILER_DIR", Path(__file__).resolve().parents[2]))

app = FastAPI(title="Real-Map Track Compiler API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class RoutePreviewRequest(BaseModel):
    waypoints: list[tuple[float, float]] = Field(..., min_length=2, max_length=10)


class CompileRequest(BaseModel):
    waypoints: list[tuple[float, float]] = Field(..., min_length=2, max_length=12)
    name: str | None = None
    avoidHighways: bool = False
    encodedPolylines: list[str] | None = None
    maneuvers: list[dict[str, Any]] | None = None
    requireSelectedPath: bool = False
    fallbackKey: str | None = Field(default=None, max_length=24)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "real-map-track-compiler"}


@app.get("/api/presets")
def presets() -> list[dict[str, Any]]:
    return CURATED_PRESETS


@app.get("/api/search")
def search(q: str = Query(..., min_length=2, max_length=120)) -> list[dict[str, Any]]:
    try:
        return search_places(q)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Geocoding lookup failed: {exc}") from exc


@app.post("/api/routes/preview")
def preview_routes(req: RoutePreviewRequest) -> dict[str, Any]:
    try:
        candidates = fetch_route_candidates(req.waypoints)
        return {"candidates": candidates}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Route preview failed: {exc}") from exc


@app.post("/api/compile")
def compile_endpoint(req: CompileRequest) -> dict[str, Any]:
    try:
        meta = compile_route(
            waypoints=req.waypoints,
            base_dir=BASE_DIR,
            name=req.name,
            avoid_highways=req.avoidHighways,
            encoded_polylines=req.encodedPolylines,
            maneuvers_raw=req.maneuvers,
            require_selected_path=req.requireSelectedPath,
            fallback_key=req.fallbackKey,
        )
        return meta
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Track compilation failed: {exc}") from exc


@app.get("/api/tracks")
def get_tracks() -> list[dict[str, Any]]:
    return list_compiled_tracks(BASE_DIR)


def _track_dir(track_id: str) -> Path:
    safe_id = Path(track_id).name
    d = BASE_DIR / "compiled" / safe_id
    if not d.is_dir() or not (d / "meta.json").is_file():
        raise HTTPException(status_code=404, detail=f"Track '{track_id}' not found.")
    return d


@app.get("/api/tracks/{track_id}/meta.json")
def get_track_meta(track_id: str) -> FileResponse:
    return FileResponse(_track_dir(track_id) / "meta.json", media_type="application/json")


@app.get("/api/tracks/{track_id}/spline.bin")
def get_track_spline(track_id: str) -> FileResponse:
    return FileResponse(_track_dir(track_id) / "spline.bin", media_type="application/octet-stream")


@app.get("/api/tracks/{track_id}/terrain.bin")
def get_track_terrain(track_id: str) -> FileResponse:
    return FileResponse(_track_dir(track_id) / "terrain.bin", media_type="application/octet-stream")


@app.get("/api/tracks/{track_id}/export.zip")
def export_track_zip(track_id: str) -> Response:
    d = _track_dir(track_id)
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    spline_packed = np.frombuffer((d / "spline.bin").read_bytes(), dtype="<f4").reshape(-1, SPLINE_STRIDE)
    zip_bytes = build_assetto_corsa_export_zip(
        track_id=track_id,
        meta=meta,
        spline_packed=spline_packed,
        terrain_bin_path=d / "terrain.bin",
    )
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{track_id}-ac-glb.zip"'},
    )


# A large route can temporarily occupy several hundred MB while building the
# compressed scene. Do not let repeated menu clicks queue an unbounded workload.
_ac_slot = BoundedSemaphore(1)


@app.get('/api/tracks/{track_id}/assetto-corsa.zip')
def export_ac_package(track_id: str, aerial: bool = False) -> Response:
    from .ac_export import ac_id, build_package

    try:
        name = ac_id(track_id)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    folder = _track_dir(track_id)
    if folder.is_symlink() or folder.resolve().parent != (BASE_DIR / 'compiled').resolve():
        raise HTTPException(status_code=404, detail='Unknown local track')
    if not _ac_slot.acquire(blocking=False):
        raise HTTPException(status_code=429, detail='An AC export is in progress. Retry after it finishes.')
    try:
        if json.loads((folder/'meta.json').read_text(encoding='utf-8')).get('id') != track_id:
            raise ValueError('Stage ID mismatch')
        data = build_package(folder, aerial=aerial, cache_dir=BASE_DIR / 'cache')
    except (ValueError, OSError, KeyError, TypeError) as error:
        raise HTTPException(status_code=422, detail='Cannot export this stage; recompile it first.') from error
    finally:
        _ac_slot.release()
    return Response(data, media_type='application/zip', headers={
        'Content-Disposition': f'attachment; filename="{name}.zip"', 'Cache-Control': 'no-store'})


def run() -> None:
    port = int(os.environ.get("TRACK_COMPILER_PORT", "8000"))
    uvicorn.run(app, host="0.0.0.0", port=port)


if __name__ == "__main__":
    run()
