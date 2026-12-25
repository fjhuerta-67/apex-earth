"""Offline regression tests for desktop preview -> exact stage selection."""
from unittest.mock import patch

from fastapi.testclient import TestClient

from track_compiler import pipeline, routing, server


def test_prevent_unannounced_reroute(tmp_path, monkeypatch):
    monkeypatch.setattr(server, 'BASE_DIR', tmp_path)
    body = {'waypoints': [[1, 2], [3, 4]], 'requireSelectedPath': True}
    with TestClient(server.app) as client, patch.object(pipeline, 'fetch_route') as unexpected:
        assert client.post('/api/compile', json=body).status_code == 400
        with patch.object(pipeline, 'fetch_route_from_polylines', side_effect=ValueError('unavailable')):
            result = client.post('/api/compile', json={**body, 'encodedPolylines': ['test']})
            assert result.status_code == 400
            assert 'could not be matched' in result.json()['detail']
        unexpected.assert_not_called()


def test_fallback_uses_selected_geometry_and_checks_endpoints(tmp_path, monkeypatch):
    monkeypatch.setattr(server, 'BASE_DIR', tmp_path)
    points = [(1., 2.), (1., 2.02)]
    path = routing.RoutedPath(points_latlon=points, edges=[], length_km=2.22, waypoints=points, source='osrm')
    with TestClient(server.app) as client, patch.object(routing.httpx, 'Client', side_effect=OSError()), \
         patch.object(routing, '_fetch_via_osrm', return_value=path) as fallback:
        result = client.post('/api/routes/preview', json={'waypoints': points})
        key = result.json()['candidates'][0]['fallbackKey']
        assert routing.selected_fallback(key, points).points_latlon == points
        body = {'fallbackKey': key, 'requireSelectedPath': True}
        assert client.post('/api/compile', json={**body, 'waypoints': points[::-1]}).status_code == 400
        with patch.object(pipeline, 'TerrariumDEM'), patch.object(pipeline, 'build_compiled_spline', side_effect=ValueError('stop at spline')) as build:
            client.post('/api/compile', json={**body, 'waypoints': points})
            assert build.call_args.args[0] is path
        fallback.assert_called_once()
