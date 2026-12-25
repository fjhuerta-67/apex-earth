"""Offline unit tests for the AC export pipeline, scenery, road, UI and HTTP endpoint."""
from __future__ import annotations

import io
import json
from pathlib import Path
import struct
from unittest.mock import patch
import zipfile

from fastapi.testclient import TestClient
import numpy as np
from PIL import Image
import pytest

from track_compiler import ac_export, ac_kn5, ac_road, ac_scenery, ac_ui, server
from track_compiler.spline import FLAG_BRIDGE, FLAG_ONEWAY, FLAG_TUNNEL, SPLINE_STRIDE

from test_ac_binary import validate_kn5


def _straight_stage(tmp_path: Path, length_m: float = 500.0) -> Path:
    n = int(length_m / 2.0) + 1
    s = np.linspace(0.0, length_m, n, dtype=np.float32)
    arr = np.zeros((n, SPLINE_STRIDE), dtype='<f4')
    arr[:, 0] = s
    arr[:, 3] = s  # +Z south
    arr[:, 6] = 1.0  # tangent = (0, 0, 1)
    arr[:, 7] = -1.0  # right = (-1, 0, 0) when facing south
    arr[:, 11] = 1.0  # up = (0, 1, 0)
    arr[:, 16] = 4.0  # half-width
    flags = np.full(n, FLAG_ONEWAY | (2 << 8), dtype=np.int32)
    flags[40:70] |= FLAG_BRIDGE
    flags[100:130] |= FLAG_TUNNEL
    arr[:, 18] = flags.astype('<f4')
    folder = tmp_path / 'compiled' / 'test-stage-00001111'
    folder.mkdir(parents=True)
    meta = {
        'id': 'test-stage-00001111',
        'name': 'Test Stage',
        'lengthM': float(length_m),
        'sampleCount': n,
        'originLat': 19.0,
        'originLon': -99.2,
        'dominantLanes': 2,
        'driveOnRight': True,
        'isClosedLoop': False,
        'buildings': [{'x': 20.0, 'y': 0.0, 'z': 120.0, 'w': 10.0, 'd': 8.0, 'h': 9.0, 'k': 0}],
        'polyBuildings': [{'x': -25.0, 'y': 0.0, 'z': 180.0, 'h': 12.0, 'k': 1,
                           'outer': [[-30, 175], [-20, 175], [-20, 185], [-30, 185], [-30, 175]], 'holes': []}],
        'trees': [{'x': 12.0, 'y': 0.0, 'z': 60.0, 's': 1.0, 'kind': 1}],
        'landmarks': [{'kind': 'lighthouse', 'x': 40.0, 'y': 0.0, 'z': 200.0}],
        'water': {'hasOcean': True, 'oceanLevelY': -2.0,
                  'oceanPolys': [{'outer': [[60, 0], [160, 0], [160, 200], [60, 200], [60, 0]], 'holes': []}],
                  'inlandPolys': [{'y': -1.0, 'isRiver': True,
                                   'outer': [[-10, 100], [10, 100], [10, 120], [-10, 120], [-10, 100]], 'holes': []}]},
        'crossRoads': [{'w': 5.0, 'pts': [[-40, 0, 300], [40, 0, 300]]}],
        'intersections': [{'x': 0.0, 'y': 0.0, 'z': 300.0, 'yaw': 0.0, 'hw': 4.0}],
        'streetLights': [{'x': 5.0, 'y': 0.0, 'z': 80.0, 'yaw': 0.0, 'side': 1}],
        'placeSigns': [
            {'name': 'Summit Pass', 'subtitle': 'KM 0.2', 'x': 0.0, 'y': 0.0, 'z': 150.0, 'yaw': 0.0, 'hw': 4.0, 'gantry': True},
            {'name': 'Valley View', 'subtitle': '', 'x': -6.6, 'y': 0.0, 'z': 260.0, 'yaw': 0.0, 'hw': 4.0, 'gantry': False},
        ],
        'kmPosts': [{'km': 1, 'x': -6.2, 'y': 0.0, 'z': 340.0, 'yaw': 0.0}],
        'chevrons': [{'x': -6.1, 'y': 0.0, 'z': 360.0, 'yaw': 0.0, 'dir': 1}],
        'brakingBoards': [{'dist': 100, 'x': -6.4, 'y': 0.0, 'z': 380.0, 'yaw': 0.0}],
    }
    (folder / 'meta.json').write_text(json.dumps(meta), encoding='utf-8')
    (folder / 'spline.bin').write_bytes(arr.tobytes())
    # Two upward-facing terrain triangles below the road plus one deep subsea glitch.
    t_pos = np.array([[-100, -1, -10], [100, -1, -10], [100, -5000, 520], [-100, -1, 520]], dtype='<f4')
    t_nrm = np.tile(np.array([[0, 1, 0]], dtype='<f4'), (4, 1))
    t_col = np.tile(np.array([[0.25, 0.38, 0.20]], dtype='<f4'), (4, 1))
    t_idx = np.array([[0, 3, 1], [1, 3, 2]], dtype='<u4')
    with (folder / 'terrain.bin').open('wb') as f:
        f.write(struct.pack('<4sIII', b'RMTR', 1, 4, 6))
        f.write(t_pos.tobytes() + t_nrm.tobytes() + t_col.tobytes() + t_idx.tobytes())
    return folder


def test_ac_id_validation() -> None:
    assert ac_export.ac_id('autopista-95d') == 'apex_autopista_95d'
    for bad in ('', '../x', 'Bad_Case', 'a' * 81):
        with pytest.raises(ValueError):
            ac_export.ac_id(bad)


def test_road_scenery_ui_and_package_roundtrip(tmp_path: Path) -> None:
    folder = _straight_stage(tmp_path)
    meta, spline = ac_export._load(folder)
    limits = ac_road.road_limits(spline)
    assert limits.shape == (len(spline), 2)
    def mname(m):
        return m.name if isinstance(m, ac_kn5.MeshSpec) else m[0]

    def mmat(m):
        return m.material if isinstance(m, ac_kn5.MeshSpec) else m[1]

    road_names = {mname(m) for m in ac_road.road_meshes(meta, spline)}
    assert {'1ROAD_MAIN', '1ROAD_SHOULDERS_LEFT', '1ROAD_SHOULDERS_RIGHT',
            '1WALL_LEFT', '1WALL_RIGHT', '1WALL_STOPS', 'BRIDGE_DECK', 'BRIDGE_PIERS',
            'PARAPET_LEFT', 'PARAPET_RIGHT', 'CURB_LEFT', 'CURB_RIGHT',
            'TUNNEL_BORE', 'TUNNEL_PORTALS', 'TUNNEL_LIGHTS'} <= road_names

    signs: list[tuple[str, str, str]] = []
    props = ac_scenery.scenery(meta, spline, signs)
    assert props and len(signs) == 3
    assert all(mname(m).startswith('ACX_') and not mname(m)[0].isdigit() for m in props)
    assert all(mmat(m) in ac_scenery.COLORS for m in props)
    assert 'ACX_SIGNS' in {mmat(m) for m in props}

    origin = np.array([0.0, 0.0, 250.0])
    ui = ac_ui.ui_files(meta, spline, 'apex_test_stage_00001111', origin)
    assert set(ui) == {'map.png', 'data/map.ini', 'ui/outline.png', 'ui/ui_track.json', 'ui/preview.png'}
    info = json.loads(ui['ui/ui_track.json'])
    assert info['pitboxes'] == '1' and info['length'] == '500'
    assert Image.open(io.BytesIO(ui['ui/preview.png'])).size == (1420, 800)

    payload = ac_export.build_package(folder, aerial=False)
    with zipfile.ZipFile(io.BytesIO(payload)) as zf:
        assert zf.testzip() is None
        tid = 'apex_test_stage_00001111'
        prefix = f'content/tracks/{tid}/'
        assert all(n.startswith(prefix) for n in zf.namelist())
        ext_cfg = zf.read(prefix + 'extension/ext_config.ini').decode('utf-8')
        assert '[GRASS_FX]' in ext_cfg and '[Material_Water]' in ext_cfg and 'tunnel_light' in ext_cfg
        notices = zf.read(prefix + 'Apex-Earth.txt').decode('utf-8')
        assert 'ambientCG' in notices and 'Sentinel-2' not in notices
        kn5 = zf.read(prefix + f'{tid}.kn5')
    stats = validate_kn5(kn5, spline)
    assert stats['spline_checked'] and stats['gates'] == 2
    assert stats['invisible_collision_meshes'] >= 2
    assert stats['alpha_tested_meshes'] >= 1
    assert {'ksPerPixel', 'ksPerPixelNM', 'ksTree', 'ksMultilayer_fresnel_nm'} <= set(stats['shaders'])
    # Deep -5000 m ocean glitch must be clamped near oceanLevelY (-2 - 25 = -27) and piers stop at -32.
    assert stats['bounds'][0][1] >= -33.0


def test_kn5_dds_mipmaps() -> None:
    raw = ac_kn5.dds(Image.new('RGB', (32, 16), (12, 34, 56)))
    assert raw[:4] == b'DDS '
    assert struct.unpack_from('<I', raw, 28)[0] == 6  # 32, 16, 8, 4, 2, 1
    dxt1 = ac_kn5.dds_dxt(Image.new('RGB', (32, 16), (12, 34, 56)), 'DXT1')
    assert dxt1[:4] == b'DDS ' and dxt1[84:88] == b'DXT1' and struct.unpack_from('<I', dxt1, 28)[0] == 6
    dxt5 = ac_kn5.dds_dxt(Image.new('RGBA', (16, 16), (12, 34, 56, 200)), 'DXT5', sharp_alpha=True)
    assert dxt5[84:88] == b'DXT5' and struct.unpack_from('<I', dxt5, 28)[0] == 5


def test_ac_export_http_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _straight_stage(tmp_path)
    monkeypatch.setattr(server, 'BASE_DIR', tmp_path)
    with TestClient(server.app) as client:
        assert client.get('/api/tracks/BAD_ID/assetto-corsa.zip').status_code == 400
        assert client.get('/api/tracks/missing-0000/assetto-corsa.zip').status_code == 404
        with patch.object(server, '_ac_slot') as slot:
            slot.acquire.return_value = False
            assert client.get('/api/tracks/test-stage-00001111/assetto-corsa.zip').status_code == 429
        resp = client.get('/api/tracks/test-stage-00001111/assetto-corsa.zip')
        assert resp.status_code == 200
        assert resp.content[:4] == b'PK\x03\x04'
        assert 'apex_test_stage_00001111.zip' in resp.headers['content-disposition']
