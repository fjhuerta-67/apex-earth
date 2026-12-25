"""Offline tests for the local GLB -> APXCAR02 car converter."""
from __future__ import annotations

import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import import_glb


def _pad4(data: bytes, fill: bytes = b'\0') -> bytes:
    rem = len(data) % 4
    return data if not rem else data + fill * (4 - rem)


def _pack_glb(doc: dict, blob: bytes) -> bytes:
    head = _pad4(json.dumps(doc, separators=(',', ':')).encode('utf-8'), b' ')
    body = _pad4(blob, b'\0')
    total = 12 + 8 + len(head) + 8 + len(body)
    return (struct.pack('<4sII', b'glTF', 2, total)
            + struct.pack('<I4s', len(head), b'JSON') + head
            + struct.pack('<I4s', len(body), b'BIN\0') + body)


def _box_mesh():
    # Simple 2-triangle car roof quad plus 4 wheel boxes in Y-up +Z forward.
    verts = np.array([
        [-0.8, 0.4, -1.6], [0.8, 0.4, -1.6], [0.8, 0.4, 1.6], [-0.8, 0.4, 1.6],
        [-0.8, 1.2, -0.8], [0.8, 1.2, -0.8], [0.8, 1.2, 0.8], [-0.8, 1.2, 0.8],
    ], dtype='<f4')
    uvs = np.array([
        [0, 0], [1, 0], [1, 1], [0, 1],
        [0, 0], [1, 0], [1, 1], [0, 1],
    ], dtype='<f4')
    idx = np.array([
        4, 7, 6, 4, 6, 5,  # roof (+Y)
        0, 1, 2, 0, 2, 3,  # floor
        0, 4, 5, 0, 5, 1,  # rear
        2, 6, 7, 2, 7, 3,  # front
    ], dtype='<u2')
    w_verts = np.array([
        [-0.1, -0.3, -0.3], [0.1, -0.3, 0.3], [0.1, 0.3, 0.0],
    ], dtype='<f4')
    w_idx = np.array([0, 1, 2], dtype='<u2')
    return verts, uvs, idx, w_verts, w_idx


def _make_sample_glb(*, image_fmt: str = 'PNG', extra_ext: list[str] | None = None,
                     uri: str | None = None, forward_rot: list[float] | None = None,
                     include_normals: bool = False) -> bytes:
    verts, uvs, idx, w_verts, w_idx = _box_mesh()
    buf = io.BytesIO()
    views, accessors = [], []

    def add_view(raw: bytes) -> int:
        pos = buf.tell()
        if pos % 4:
            buf.write(b'\0' * (4 - pos % 4))
            pos = buf.tell()
        buf.write(raw)
        views.append({'buffer': 0, 'byteOffset': pos, 'byteLength': len(raw)})
        return len(views) - 1

    def add_acc(arr: np.ndarray, comp: int, kind: str) -> int:
        bv = add_view(arr.tobytes())
        accessors.append({'bufferView': bv, 'componentType': comp, 'count': len(arr), 'type': kind})
        return len(accessors) - 1

    pos_a = add_acc(verts, 5126, 'VEC3')
    uv_a = add_acc(uvs, 5126, 'VEC2')
    idx_a = add_acc(idx, 5123, 'SCALAR')
    attrs = {'POSITION': pos_a, 'TEXCOORD_0': uv_a}
    if include_normals:
        norms = np.tile(np.array([[0, 1, 0]], dtype='<f4'), (len(verts), 1))
        attrs['NORMAL'] = add_acc(norms, 5126, 'VEC3')
    wpos_a = add_acc(w_verts, 5126, 'VEC3')
    widx_a = add_acc(w_idx, 5123, 'SCALAR')

    img_buf = io.BytesIO()
    Image.new('RGB', (16, 16), (200, 40, 30)).save(img_buf, format=image_fmt)
    img_bv = add_view(img_buf.getvalue())
    img_entry = {'mimeType': f'image/{image_fmt.lower()}', 'bufferView': img_bv}
    if uri is not None:
        img_entry['uri'] = uri

    nodes = [
        {'name': 'Body', 'mesh': 0},
        {'name': 'Wheel_FL', 'mesh': 1, 'translation': [0.75, 0.3, 1.2]},
        {'name': 'Wheel_FR', 'mesh': 1, 'translation': [-0.75, 0.3, 1.2]},
        {'name': 'Wheel_RL', 'mesh': 1, 'translation': [0.75, 0.3, -1.2]},
        {'name': 'Wheel_RR', 'mesh': 1, 'translation': [-0.75, 0.3, -1.2]},
        {'name': 'Interior', 'mesh': 0},
    ]
    if forward_rot is not None:
        nodes[0]['rotation'] = forward_rot
    doc = {
        'asset': {'version': '2.0'},
        'scene': 0,
        'scenes': [{'nodes': list(range(len(nodes)))}],
        'nodes': nodes,
        'meshes': [
            {'name': 'Shell', 'primitives': [{'attributes': attrs, 'indices': idx_a, 'material': 0}]},
            {'name': 'Tire', 'primitives': [{'attributes': {'POSITION': wpos_a}, 'indices': widx_a, 'material': 1}]},
        ],
        'materials': [
            {'name': 'Paint', 'pbrMetallicRoughness': {'baseColorTexture': {'index': 0}}},
            {'name': 'Rubber', 'pbrMetallicRoughness': {'baseColorFactor': [0.1, 0.1, 0.1, 1.0]}},
        ],
        'textures': [{'source': 0}],
        'images': [img_entry],
        'buffers': [{'byteLength': buf.tell()}],
        'bufferViews': views,
        'accessors': accessors,
    }
    if extra_ext:
        doc['extensionsRequired'] = extra_ext
    return _pack_glb(doc, buf.getvalue())


class ImportGlbTest(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.tmp = Path(td.name)

    def test_png_and_jpeg_conversion_and_wheel_fit(self):
        for fmt in ('PNG', 'JPEG'):
            out = self.tmp / f'car_{fmt.lower()}.mesh'
            report = import_glb.convert_glb(_make_sample_glb(image_fmt=fmt), out, atlas=512)
            self.assertEqual(report['atlas'], 512)
            self.assertAlmostEqual(report['wheelbase'], 2.4, places=3)
            self.assertIn('Wheel_FL', report['excluded'])
            self.assertIn('Interior', report['excluded'])
            raw = out.read_bytes()
            magic, nv, ni, side = struct.unpack_from('<8sIII', raw)
            self.assertEqual((magic, nv, ni, side), (b'APXCAR02', 8, 24, 512))
            self.assertEqual(len(raw), 20 + nv * 36 + ni * 4 + side * side * 4)

    def test_refuses_overwrite(self):
        out = self.tmp / 'exists.mesh'
        out.write_bytes(b'keep')
        with self.assertRaises(FileExistsError):
            import_glb.convert_glb(_make_sample_glb(), out, atlas=512)

    def test_rejects_external_uri_and_unsupported_extension(self):
        with self.assertRaisesRegex(ValueError, 'External'):
            import_glb.convert_glb(_make_sample_glb(uri='http://example.com/a.png'), self.tmp / 'a.mesh')
        with self.assertRaisesRegex(ValueError, 'extension'):
            import_glb.convert_glb(_make_sample_glb(extra_ext=['KHR_draco_mesh_compression']), self.tmp / 'b.mesh')

    def test_custom_exclude_and_axes_and_explicit_fit(self):
        out = self.tmp / 'rot.mesh'
        report = import_glb.convert_glb(
            _make_sample_glb(include_normals=True), out,
            forward='-Z', wheelbase=2.5, center=0.0, ground=0.0, exclude='^Wheel_', atlas=512)
        self.assertEqual(report['forward'], '-Z')
        self.assertEqual(report['wheelbase'], 2.5)
        self.assertNotIn('Interior', report['excluded'])

    def test_high_poly_u32_indices(self):
        # 70,000 vertices (> uint16 max) arranged as tiny valid triangles inside the body box.
        n_tris = 24_000
        n_verts = n_tris * 3
        xs = np.linspace(-1.2, 1.2, n_tris, dtype='<f4')
        pts = np.zeros((n_verts, 3), dtype='<f4')
        pts[0::3] = np.column_stack([np.full(n_tris, 0.0), np.full(n_tris, 0.5), xs])
        pts[1::3] = np.column_stack([np.full(n_tris, 0.1), np.full(n_tris, 0.5), xs])
        pts[2::3] = np.column_stack([np.full(n_tris, 0.0), np.full(n_tris, 0.6), xs])
        idx = np.arange(n_verts, dtype='<u4')
        blob = pts.tobytes() + idx.tobytes()
        doc = {
            'asset': {'version': '2.0'},
            'scene': 0,
            'scenes': [{'nodes': [0]}],
            'nodes': [{'name': 'Body', 'mesh': 0}],
            'meshes': [{'primitives': [{'attributes': {'POSITION': 0}, 'indices': 1}]}],
            'buffers': [{'byteLength': len(blob)}],
            'bufferViews': [
                {'buffer': 0, 'byteOffset': 0, 'byteLength': pts.nbytes},
                {'buffer': 0, 'byteOffset': pts.nbytes, 'byteLength': idx.nbytes},
            ],
            'accessors': [
                {'bufferView': 0, 'componentType': 5126, 'count': n_verts, 'type': 'VEC3'},
                {'bufferView': 1, 'componentType': 5125, 'count': n_verts, 'type': 'SCALAR'},
            ],
        }
        out = self.tmp / 'dense.mesh'
        report = import_glb.convert_glb(_pack_glb(doc, blob), out, wheelbase=2.4, center=0.0, ground=0.0, atlas=512)
        self.assertEqual((report['vertices'], report['triangles']), (n_verts, n_tris))

    def test_rejects_complex_regex(self):
        with self.assertRaisesRegex(ValueError, 'simple exclusion'):
            import_glb.convert_glb(_make_sample_glb(), self.tmp / 'rx.mesh', exclude='(a+)+$')


if __name__ == '__main__':
    unittest.main()
