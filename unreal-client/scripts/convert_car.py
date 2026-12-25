"""Convert the pinned CC0 rally pack's GLB dialect to Apex's data-only mesh v1.

No network or resource lookup. The catalog verifies the source bytes and owns
staging and installation. Runtime receives only numbers and a fixed-size atlas.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import struct
import zlib


# The wire contract lives in ApexCarMesh.h. Coordinates are in wheelbases.
HEADER = struct.Struct('<8sII')
VERTEX = struct.Struct('<I8f')
MAX_VERTICES, MAX_INDICES = 16384, 24576
MATERIALS = {'Body': 0, 'Glass': 1, 'Housing': 2, 'Black': 2, 'Chrome': 3,
             'Plate': 4, 'Headlights': 5, 'Taillights': 6}
WHEELS = ('Wheel_FL', 'Wheel_FR', 'Wheel_RL', 'Wheel_RR')


def _check(ok, why):
    if not ok:
        raise ValueError(why)


def _integer(x, limit):
    _check(type(x) is int and 0 <= x <= limit, 'Invalid integer or index')
    return x


def _at(table, key):
    _check(isinstance(table, list), 'Expected an array')
    return table[_integer(key, len(table) - 1)]


def _paeth(a, b, c):
    p = a + b - c
    da, db, dc = abs(p - a), abs(p - b), abs(p - c)
    if da <= db and da <= dc:
        return a
    return b if db <= dc else c


def _atlas(png):
    """Decode only a 256-square, non-interlaced, 8-bit RGB(A) body atlas."""
    _check(png[:8] == b'\x89PNG\r\n\x1a\n', 'Expected embedded PNG')
    pos, channels, compressed = 8, 0, bytearray()
    while True:
        _check(pos + 12 <= len(png), 'Missing PNG end chunk')
        length, kind = struct.unpack_from('>I4s', png, pos)
        end = pos + 8 + length
        _check(end + 4 <= len(png), 'Truncated PNG')
        _check(zlib.crc32(png[pos+4:end]) == struct.unpack_from('>I', png, end)[0], 'PNG checksum')
        chunk = png[pos+8:end]
        if kind == b'IHDR':
            _check(pos == 8 and length == 13, 'Invalid PNG header')
            w, h, bits, color, comp, filt, interlace = struct.unpack('>IIBBBBB', chunk)
            _check((w, h, bits, comp, filt, interlace) == (256, 256, 8, 0, 0, 0)
                   and color in (2, 6), 'Unsupported body texture layout')
            channels = 4 if color == 6 else 3
        elif kind == b'IDAT':
            _check(channels, 'Missing PNG header')
            compressed.extend(chunk)
        elif kind == b'IEND':
            _check(not chunk and compressed and end + 4 == len(png), 'Invalid PNG end')
            break
        else:
            _check(kind[0] & 32 or kind == b'PLTE', 'Unknown critical PNG chunk')
        pos = end + 4

    stride = channels * 256
    size = (stride + 1) * 256
    decoder = zlib.decompressobj()
    raw = decoder.decompress(compressed, size + 1)
    _check(len(raw) == size and decoder.eof and not decoder.unused_data, 'PNG payload size')
    prev, bgra = bytearray(stride), bytearray()
    for pos in range(0, size, stride + 1):
        kind = raw[pos]
        _check(kind <= 4, 'Unknown PNG scanline filter')
        row = bytearray(raw[pos+1:pos+1+stride])
        if kind:
            for i in range(stride):
                left = row[i-channels] if i >= channels else 0
                up = prev[i]
                if kind == 1:
                    delta = left
                elif kind == 2:
                    delta = up
                elif kind == 3:
                    delta = (left + up) // 2
                else:
                    delta = _paeth(left, up, prev[i-channels] if i >= channels else 0)
                row[i] = (row[i] + delta) & 255
        for i in range(0, stride, channels):
            bgra.extend((row[i+2], row[i+1], row[i], 255))
        prev = row
    return bgra


def _scene(doc):
    """Resolve hinge translations in the default closed-door pose, once per node."""
    seen, parts, wheels = set(), [], {}

    def visit(key, parent, depth):
        node = _at(doc['nodes'], key)
        _check(depth <= 16 and key not in seen and len(seen) < 128, 'Invalid scene hierarchy')
        seen.add(key)
        name = node.get('name', '')
        offset = node.get('translation', [0, 0, 0])
        _check(isinstance(offset, list) and len(offset) == 3 and all(
            type(x) in (int, float) and abs(x) <= 12 for x in offset), 'Invalid node offset')
        xyz = tuple(a + b for a, b in zip(parent, offset))
        if name in WHEELS:
            _check(name not in wheels, 'Duplicate wheel pivot')
            wheels[name] = xyz
            return
        if name in ('Shadow', 'Interior'):
            return
        _check(not {'matrix', 'skin'} & node.keys() and node.get('scale', [1]*3) == [1]*3
               and node.get('rotation', [0, 0, 0, 1]) == [0, 0, 0, 1], 'Unsupported node transform')
        if 'mesh' in node:
            parts.append((_at(doc['meshes'], node['mesh']), xyz))
        for child in node.get('children', []):
            visit(child, xyz, depth + 1)

    for root in _at(doc['scenes'], doc.get('scene', 0))['nodes']:
        visit(root, (0., 0., 0.), 0)
    _check(len(wheels) == 4, 'Expected four named wheel pivots')
    fl, fr, rl, rr = (wheels[key][2] for key in WHEELS)
    _check(abs(fl - fr) < .05 and abs(rl - rr) < .05 and 1 < fl - rl < 5, 'Invalid wheelbase')
    return parts, (fl + fr + rl + rr) * .25, (fl + fr - rl - rr) * .5


def _convert(data):
    _check(28 <= len(data) <= 256 * 1024 and struct.unpack_from('<4sII', data) == (b'glTF', 2, len(data)),
           'Invalid GLB header')
    size, tag = struct.unpack_from('<I4s', data, 12)
    _check(tag == b'JSON' and size % 4 == 0 and 28 + size <= len(data), 'Invalid JSON chunk')
    doc = json.loads(data[20:20+size].decode('utf-8'))
    length, tag = struct.unpack_from('<I4s', data, 20 + size)
    _check(tag == b'BIN\0' and length % 4 == 0 and length == len(data) - 28 - size, 'Invalid binary chunk')
    _check(doc['asset']['version'] == '2.0' and not doc.get('extensionsRequired')
           and not doc.get('skins') and not doc.get('animations'), 'Unsupported GLB features')
    _check(len(doc['buffers']) == 1 and all('uri' not in item for group in ('buffers', 'images')
                                              for item in doc[group]), 'Embedded resources only')
    used = _integer(doc['buffers'][0]['byteLength'], length)
    _check(length - used <= 3, 'Invalid binary buffer size')
    blob = memoryview(data)[28+size:28+size+used]

    def view(key):
        item = _at(doc['bufferViews'], key)
        start = _integer(item.get('byteOffset', 0), used)
        n = _integer(item['byteLength'], used - start)
        _check(item['buffer'] == 0 and n > 0 and not item.get('extensions'), 'Invalid buffer view')
        return blob[start:start+n], item.get('byteStride')

    def values(key, shape, budget):
        item = _at(doc['accessors'], key)
        _check(item['type'] == shape and not item.get('sparse') and not item.get('normalized'),
               'Unsupported geometry accessor')
        component = item['componentType']
        if shape == 'SCALAR':
            fmt = struct.Struct({5121: '<B', 5123: '<H', 5125: '<I'}[component])
        else:
            _check(component == 5126, 'Expected float32 vertex data')
            fmt = struct.Struct('<3f' if shape == 'VEC3' else '<2f')
        chunk, stride = view(item['bufferView'])
        stride = fmt.size if stride is None else _integer(stride, 252)
        offset = _integer(item.get('byteOffset', 0), len(chunk))
        count = _integer(item['count'], budget)
        _check(count and stride >= fmt.size and offset + (count - 1) * stride + fmt.size <= len(chunk),
               'Geometry exceeds its buffer view')
        return [fmt.unpack_from(chunk, offset + i * stride) for i in range(count)]

    parts, center, wheelbase = _scene(doc)
    vertices, indices, body_texture = [], [], None
    for mesh, (dx, dy, dz) in parts:
        for part in mesh['primitives']:
            _check(part.get('mode', 4) == 4 and not part.get('extensions') and not part.get('targets'),
                   'Only uncompressed triangle meshes are supported')
            material = _at(doc['materials'], part['material'])
            slot = MATERIALS.get(material.get('name'), 2)
            attrs = part['attributes']
            base = len(vertices)
            points = values(attrs['POSITION'], 'VEC3', MAX_VERTICES - base)
            normals = values(attrs['NORMAL'], 'VEC3', len(points))
            uv = [(0., 0.)] * len(points)
            if slot == 0:
                uv = values(attrs['TEXCOORD_0'], 'VEC2', len(points))
                tex = material['pbrMetallicRoughness']['baseColorTexture']['index']
                image = _at(doc['textures'], tex)['source']
                _check(body_texture is None or image == body_texture, 'Multiple body textures')
                body_texture = image
            _check(len(uv) == len(normals) == len(points), 'Mismatched vertex attributes')
            for (x, y, z), (nx, ny, nz), (u, v) in zip(points, normals, uv):
                # Source: +Z forward, +X left, +Y up. Centre on the axles and
                # retain the road plane; runtime applies one uniform scale.
                px, py, pz = (z + dz - center) / wheelbase, -(x + dx) / wheelbase, (y + dy) / wheelbase
                _check(abs(px) <= 1.5 and abs(py) <= 1 and -.15 <= pz <= 1.5
                       and .98 < math.hypot(nx, ny, nz) < 1.02 and abs(u) <= 8 and abs(v) <= 8,
                       'Invalid vertex or normal')
                vertices.append((slot, px, py, pz, nz, -nx, ny, u, v))
            faces = values(part['indices'], 'SCALAR', MAX_INDICES - len(indices))
            _check(len(faces) % 3 == 0, 'Incomplete triangle')
            for first in range(0, len(faces), 3):
                a, b, c = (entry[0] for entry in faces[first:first+3])
                _check(max(a, b, c) < len(points), 'Out-of-range triangle index')
                _check(a != b and b != c and a != c, 'Degenerate triangle indices')
                indices.extend((base + a, base + b, base + c))
    _check(body_texture is not None, 'No textured car body')
    image = _at(doc['images'], body_texture)
    png, stride = view(image['bufferView'])
    _check(image['mimeType'] == 'image/png' and stride is None, 'Expected body PNG')
    result = bytearray(HEADER.pack(b'APXCAR01', len(vertices), len(indices)))
    for vertex in vertices:
        result.extend(VERTEX.pack(*vertex))
    result.extend(struct.pack(f'<{len(indices)}H', *indices))
    result.extend(_atlas(png))
    return result


def convert_car(glb: bytes, destination: Path) -> None:
    """Write a new sidecar. Never open an output file on a conversion failure."""
    try:
        payload = _convert(glb)
    except (KeyError, TypeError, AttributeError, RecursionError, OverflowError,
            IndexError, struct.error, zlib.error) as error:
        raise ValueError('Invalid or unsupported rally car GLB') from error
    with destination.open('xb') as stream:
        stream.write(payload)
