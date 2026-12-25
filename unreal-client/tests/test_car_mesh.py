"""Offline GLB-to-sidecar tests. No download, Unreal install or image library."""

import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from convert_car import convert_car


def png_chunk(kind, data):
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))


def fixture(change=lambda doc: None, extra_scanlines=0, indices=(0, 1, 2)):
    # One triangle under cancelling hinge translations. Normals +Y in the
    # source become +Z in game. Atlas pixel (17, 34, 51) should be stored BGRA.
    header = struct.pack('>IIBBBBB', 256, 256, 8, 6, 0, 0, 0)
    row = b'\0' + bytes([17, 34, 51, 255]) * 256
    image = (b'\x89PNG\r\n\x1a\n' + png_chunk(b'IHDR', header)
             + png_chunk(b'IDAT', zlib.compress(row * (256 + extra_scanlines))) + png_chunk(b'IEND', b''))
    blob = bytearray()
    views = []
    for chunk in (struct.pack('<9f', 0, 0, -1, 0, 0, 1, 1, 0, -1),
                  struct.pack('<3f', 0, 1, 0) * 3, struct.pack('<6f', 0, 0, 1, 1, 0, 1),
                  struct.pack('<3H', *indices), image):
        views.append({'buffer': 0, 'byteOffset': len(blob), 'byteLength': len(chunk)})
        blob.extend(chunk)
        blob.extend(b'\0' * (-len(blob) % 4))
    mesh = {'attributes': {'POSITION': 0, 'NORMAL': 1, 'TEXCOORD_0': 2}, 'indices': 3, 'material': 0}
    nodes = [{'name': 'Hood', 'children': [5], 'translation': [0, 1, 0]}]
    for wheel in ('FL', 'FR', 'RL', 'RR'):
        nodes.append({'name': 'Wheel_' + wheel, 'translation': [0, .3, 1 if wheel[0] == 'F' else -1]})
    nodes.append({'mesh': 0, 'translation': [0, -1, 0]})
    doc = {
        'asset': {'version': '2.0'}, 'scenes': [{'nodes': [0, 1, 2, 3, 4]}], 'nodes': nodes,
        'meshes': [{'primitives': [mesh]}], 'textures': [{'source': 0}],
        'materials': [{'name': 'Body', 'pbrMetallicRoughness': {'baseColorTexture': {'index': 0}}}],
        'images': [{'bufferView': 4, 'mimeType': 'image/png'}],
        'buffers': [{'byteLength': len(blob)}], 'bufferViews': views,
        'accessors': [{'type': kind, 'componentType': 5126 if i < 3 else 5123, 'count': 3, 'bufferView': i}
                      for i, kind in enumerate(('VEC3', 'VEC3', 'VEC2', 'SCALAR'))],
    }
    change(doc)
    manifest = json.dumps(doc).encode()
    manifest += b' ' * (-len(manifest) % 4)
    return (struct.pack('<4sIII4s', b'glTF', 2, 28 + len(manifest) + len(blob), len(manifest), b'JSON')
            + manifest + struct.pack('<I4s', len(blob), b'BIN\0') + blob)


class MeshConversionTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.output = Path(directory.name) / 'sample.mesh'

    def test_converted_bytes(self):
        convert_car(fixture(), self.output)
        data = self.output.read_bytes()
        self.assertEqual(struct.unpack_from('<8sII', data), (b'APXCAR01', 3, 3))
        self.assertEqual(struct.unpack_from('<I8f', data, 16), (0, -.5, 0, 0, 0, 0, 1, 0, 0))
        self.assertEqual(struct.unpack_from('<3H', data, 16 + 3 * 36), (0, 1, 2))
        self.assertEqual(data[130:], bytes([51, 34, 17, 255]) * 256 * 256)
        with self.assertRaises(FileExistsError):
            convert_car(fixture(), self.output)
        self.assertEqual(data, self.output.read_bytes())

    def test_invalid_glb_never_publishes(self):
        for data in [fixture()[:-1], fixture(extra_scanlines=1), b'glTF',
                     fixture(indices=(0, 1, 3)), fixture(indices=(0, 0, 2)),
                     fixture(lambda d: d['nodes'][0].update(children=[0])),
                     fixture(lambda d: d['images'][0].update(uri='external.png')),
                     fixture(lambda d: d['buffers'][0].update(uri='external.bin')),
                     fixture(lambda d: d['accessors'][0].update(count=2**31)),
                     fixture(lambda d: d['bufferViews'][1].update(byteLength=1)),
                     fixture(lambda d: d['nodes'][1].update(translation=[0, 0, float('nan')])),
                     fixture(lambda d: d['meshes'][0]['primitives'][0].update(indices=-1))]:
            with self.subTest(size=len(data)), self.assertRaises(ValueError):
                convert_car(data, self.output)
            self.assertFalse(self.output.exists())


if __name__ == '__main__':
    unittest.main()
