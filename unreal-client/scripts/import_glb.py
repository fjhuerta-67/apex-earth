"""Local, self-contained glTF 2.0 car shell → Apex Earth APXCAR02.

For assets the user owns or has permission to convert. No external resolver,
network, plugin execution, model-specific SDK, or engine dependency. Use the
track compiler environment (NumPy + Pillow). See docs/ImportGLB.md.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import io
import json
import math
from pathlib import Path
import re
import struct
import sys

import numpy as np
from PIL import Image


MAX_BYTES = 128 * 1024 * 1024
MAX_VERTICES = 600_000
MAX_TRIANGLES = 400_000
ATLAS_SIZES = (512, 1024, 2048)
AXES = {'+Z': (0, 0, 1), '-Z': (0, 0, -1), '+X': (1, 0, 0), '-X': (-1, 0, 0)}
HEADER = struct.Struct('<8sIII')
VERTEX = np.dtype([('slot', '<u4'), ('position', '<3f'), ('normal', '<3f'), ('uv', '<2f')])
WHEEL = re.compile(r'wheel(?!arch|house|base)|tyre|tire|(?:^|[^a-z])rim(?:s|[^a-z]|$)', re.I)
INTERIOR = re.compile(r'steering|cockpit|interior|dashboard|driver|seat|shadow|groundplane', re.I)
BRAKES = re.compile(r'caliper|brake[_ .-]*(?:disc|disk|rotor)|hubcap', re.I)


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _integer(value, limit):
    _require(type(value) is int and 0 <= value <= limit, 'Invalid GLB index, byte range or count')
    return value


def _vec(values, n):
    _require(isinstance(values, list) and len(values) == n and all(
        type(v) in (int, float) and abs(v) <= 100_000 for v in values), 'Invalid numeric vector')
    return np.asarray(values, dtype=np.float64)


def _local(node):
    if 'matrix' in node:
        _require(not {'translation', 'rotation', 'scale'} & node.keys(), 'Both matrix and TRS on a node')
        matrix = _vec(node['matrix'], 16).reshape(4, 4).T
        _require(np.allclose(matrix[3], [0, 0, 0, 1]), 'Non-affine node matrix')
        return matrix
    matrix = np.eye(4)
    quat = _vec(node.get('rotation', [0, 0, 0, 1]), 4)
    length = np.linalg.norm(quat)
    _require(.98 < length < 1.02, 'Invalid rotation quaternion')
    x, y, z, w = quat / length
    rotation = np.array([
        [1 - 2*(y*y + z*z), 2*(x*y - z*w), 2*(x*z + y*w)],
        [2*(x*y + z*w), 1 - 2*(x*x + z*z), 2*(y*z - x*w)],
        [2*(x*z - y*w), 2*(y*z + x*w), 1 - 2*(x*x + y*y)],
    ])
    matrix[:3, :3] = rotation * _vec(node.get('scale', [1, 1, 1]), 3)
    matrix[:3, 3] = _vec(node.get('translation', [0, 0, 0]), 3)
    return matrix


class _Glb:
    """Read just the default scene from one JSON chunk and one BIN chunk."""

    def __init__(self, data):
        _require(28 <= len(data) <= MAX_BYTES and struct.unpack_from('<4sII', data) == (b'glTF', 2, len(data)),
                 'Expected a binary glTF 2.0 file no larger than 128 MiB')
        size, kind = struct.unpack_from('<I4s', data, 12)
        _require(kind == b'JSON' and 0 < size <= 4 * 1024**2 and size % 4 == 0 and size + 28 <= len(data),
                 'Missing, oversized or malformed JSON chunk')
        size_bin, kind = struct.unpack_from('<I4s', data, 20 + size)
        _require(kind == b'BIN\0' and size_bin % 4 == 0 and size_bin == len(data) - size - 28,
                 'Expected exactly one embedded BIN chunk')
        self.doc = doc = json.loads(data[20:20+size].decode('utf-8'))
        _require(doc['asset']['version'] == '2.0' and len(doc['buffers']) == 1, 'Expected glTF 2.0 with one buffer')
        for group in ('buffers', 'images'):
            for item in doc.get(group, []):
                _require(isinstance(item, dict) and 'uri' not in item, 'External resources and data URIs are not allowed')
        for extension in doc.get('extensionsRequired', []):
            _require(extension in {'KHR_texture_transform', 'KHR_mesh_quantization', 'KHR_materials_unlit'},
                     'Unsupported required extension. Export a static, uncompressed GLB.')
        for key, cap in [('nodes', 8192), ('meshes', 4096), ('materials', 512), ('images', 256),
                         ('accessors', 32768), ('bufferViews', 32768)]:
            table = doc.get(key, [])
            _require(isinstance(table, list) and len(table) <= cap, f'Invalid or oversized {key} table')
        used = _integer(doc['buffers'][0]['byteLength'], size_bin)
        _require(0 <= size_bin - used <= 3, 'Incorrect BIN byteLength')
        self.blob = memoryview(data)[28+size:28+size+used]
        self.pixel_budget = 64 * 1024**2

    def at(self, group, key):
        array = self.doc[group]
        _require(isinstance(array, list), 'Expected an array')
        item = array[_integer(key, len(array) - 1)]
        _require(isinstance(item, dict), f'Invalid {group} entry')
        return item

    def view(self, key):
        view = self.at('bufferViews', key)
        _require(view['buffer'] == 0 and not view.get('extensions'), 'Unsupported compressed or external data')
        start = _integer(view.get('byteOffset', 0), len(self.blob))
        length = _integer(view['byteLength'], len(self.blob) - start)
        return self.blob[start:start+length], view.get('byteStride')

    def array(self, key, width, budget):
        item = self.at('accessors', key)
        _require(item['type'] == ('SCALAR' if width == 1 else f'VEC{width}') and 'sparse' not in item,
                 'Unsupported sparse accessor or attribute shape')
        count = _integer(item['count'], budget)
        kind = item['componentType']
        dtype = np.dtype({5120: 'i1', 5121: 'u1', 5122: '<i2', 5123: '<u2', 5125: '<u4', 5126: '<f4'}[kind])
        if width == 1:
            _require(kind in (5121, 5123, 5125) and not item.get('normalized'), 'Invalid triangle index format')
        else:
            _require(kind != 5125, 'Invalid vertex attribute format')
        data, stride = self.view(item['bufferView'])
        start = _integer(item.get('byteOffset', 0), len(data))
        size = width * dtype.itemsize
        stride = size if stride is None else _integer(stride, 252)
        _require(count > 0 and stride >= size and start + (count-1)*stride + size <= len(data),
                 'Attribute outside its buffer view')
        out = np.ndarray((count, width), dtype, data, start, (stride, dtype.itemsize))
        if width == 1:
            return out[:, 0].astype('<u4')
        out = out.astype(np.float64)
        _require(np.isfinite(out).all(), 'Non-finite vertex attribute')
        if item.get('normalized'):
            _require(kind != 5126, 'Float32 attributes must not be normalized integers')
            out /= np.iinfo(dtype).max
            np.maximum(out, -1, out=out)
        return out

    def image(self, index):
        ref = self.at('images', index)
        kind = {'image/png': 'PNG', 'image/jpeg': 'JPEG'}.get(ref['mimeType'])
        data, stride = self.view(ref['bufferView'])
        _require(kind and stride is None and 0 < len(data) <= 32*1024**2, 'Expected a bounded PNG or JPEG')
        with Image.open(io.BytesIO(data), formats=[kind]) as source:
            w, h = source.size
            self.pixel_budget -= w * h
            _require(0 < w <= 8192 and 0 < h <= 8192 and self.pixel_budget >= 0
                     and not getattr(source, 'is_animated', False),
                     'Embedded pictures exceed 8192 px/side or the 64 MP decode budget')
            return source.convert('RGB')


def _node_name(obj):
    name = obj.get('name', '')
    _require(isinstance(name, str) and len(name) <= 512, 'Missing or oversized object name')
    return name


def _parts(glb, forward, exclude, report):
    nose = AXES[forward]
    up = (0, 1, 0)
    basis = np.eye(4)
    basis[:3, :3] = [nose, np.cross(nose, up), up]
    # Only the local operator supplies a filter. Bound its syntax as well as
    # name lengths; no repeated groups, backreferences, or nested quantifiers.
    if exclude is not None:
        _require(isinstance(exclude, str) and len(exclude) <= 256 and not re.search(r'[{}*+?]|\\[1-9]', exclude),
                 'Use a simple exclusion expression, e.g. tyre|rim|^Interior$')
    custom = re.compile(exclude, re.I) if exclude else None
    scene = glb.at('scenes', glb.doc.get('scene', 0))
    seen, wheels, parts = set(), [], []
    scanned = primitives = kept = triangles = 0

    def visit(key, parent, depth, hidden=False, on_wheel=False):
        nonlocal scanned, primitives, kept, triangles
        node = glb.at('nodes', key)
        _require(depth <= 48 and key not in seen, 'Cyclic, duplicated or excessively deep node')
        seen.add(key)
        world = parent @ _local(node)
        _require(np.max(np.abs(world)) <= 100_000, 'Node transform outside supported range')
        mesh = glb.at('meshes', node['mesh']) if 'mesh' in node else {}
        names = (_node_name(node), _node_name(mesh))
        wheel = on_wheel or any(WHEEL.search(n) and not INTERIOR.search(n) for n in names)
        if exclude is None:
            skip = wheel or any(INTERIOR.search(n) or BRAKES.search(n) for n in names)
        else:
            skip = custom is not None and any(custom.search(n) for n in names if n)
        if skip and not hidden:
            report['excluded'].append(names[0] or names[1] or f'Node {key}')
        hidden = hidden or skip
        if mesh and (not hidden or wheel):
            _require('skin' not in node, 'Apply skinning and export a static mesh first')
            for part in mesh['primitives']:
                primitives += 1
                _require(primitives <= 8192 and not part.get('extensions') and not part.get('targets'),
                         'Unsupported compressed, morphed or excessive primitives')
                attrs = part['attributes']
                points = glb.array(attrs['POSITION'], 3, 2 * MAX_VERTICES - scanned)
                scanned += len(points)
                xyz = points @ world[:3, :3].T + world[:3, 3]
                _require(np.max(np.abs(xyz)) <= 100_000, 'Vertex outside supported source range')
                if wheel:
                    wheels.append((xyz.min(axis=0), xyz.max(axis=0)))
                if hidden:
                    continue
                kept += len(xyz)
                _require(kept <= MAX_VERTICES, 'More than 600,000 vertices; simplify the model')
                _require(part.get('mode', 4) == 4, 'Only triangle primitives are supported')
                if 'indices' in part:
                    indices = glb.array(part['indices'], 1, 3 * (MAX_TRIANGLES - triangles))
                else:
                    indices = np.arange(len(xyz), dtype='<u4')
                triangles += len(indices) // 3
                _require(len(indices) % 3 == 0 and triangles <= MAX_TRIANGLES and indices.max() < len(xyz),
                         'Invalid indices or more than 400,000 triangles')
                parts.append((part, world[:3, :3], xyz, indices.reshape(-1, 3)))
        for child in node.get('children', []):
            visit(child, world, depth + 1, hidden, wheel)

    for root in scene['nodes']:
        visit(root, basis, 0)
    _require(parts, 'No exterior triangles found; check the scene and exclusion filter')
    return parts, wheels


def _alignment(parts, wheels, wheelbase, center, ground, warnings):
    lo = np.min([xyz.min(axis=0) for _, _, xyz, _ in parts], axis=0)
    hi = np.max([xyz.max(axis=0) for _, _, xyz, _ in parts], axis=0)
    full = hi[0] - lo[0]
    _require(full > .0001, 'Model has no extent in the selected forward direction')
    middle = (lo + hi) / 2
    if wheels:
        hubs = np.array([(a+b)*.5 for a, b in wheels])
        span = np.ptp(hubs[:, 0])
        if .28 * full <= span <= 1.15 * full:
            mid = (hubs[:, 0].max() + hubs[:, 0].min()) * .5
            front = np.median(hubs[hubs[:, 0] >= mid, 0])
            rear = np.median(hubs[hubs[:, 0] < mid, 0])
            if wheelbase is None:
                wheelbase = front - rear
            if center is None:
                center = (front + rear) * .5
            middle[1] = (hubs[:, 1].max() + hubs[:, 1].min()) * .5
            if ground is None:
                ground = min(a[2] for a, _ in wheels)
    if wheelbase is None:
        wheelbase = full * .6
        warnings.append('Estimated wheelbase as 60% of body length; measure and override for accurate wheel alignment.')
    if center is None:
        center = middle[0]
        warnings.append('Estimated axle midpoint from the body bounds.')
    if ground is None:
        ground = 0 if abs(lo[2]) < .09 * wheelbase else lo[2]
        warnings.append('Estimated road plane from the model origin or lowest vertex.')
    _require(.001 <= wheelbase <= 10_000 and abs(center) <= 100_000 and abs(ground) <= 100_000,
             'Invalid source wheelbase, center or ground')
    return float(wheelbase), np.array([center, middle[1], ground], dtype=np.float64)


@dataclass
class _Surface:
    slot: int
    color: np.ndarray
    slices: list
    image: int | None = None
    uv_key: str = 'TEXCOORD_0'
    transform: dict | None = None
    wrap: tuple = (10497, 10497)


def _surface(glb, part):
    material = glb.at('materials', part['material']) if 'material' in part else {}
    pbr = material.get('pbrMetallicRoughness', {})
    color = _vec(pbr.get('baseColorFactor', [1]*4), 4)
    _require(color.min() >= 0 and color.max() <= 1, 'Invalid base color factor')
    name = _node_name(material)
    if re.search(r'head[_ .-]?(?:light|lamp)', name, re.I):
        return _Surface(5, color, [])
    if re.search(r'(?:brake|tail|rear)[_ .-]?(?:light|lamp)', name, re.I):
        return _Surface(6, color, [])
    if re.search(r'glass|windscreen|windshield|window', name, re.I) or (
            material.get('alphaMode') == 'BLEND' and color[3] < .8):
        return _Surface(1, color, [])
    surface = _Surface(0, color, [])
    if 'baseColorTexture' in pbr:
        ref = pbr['baseColorTexture']
        texture = glb.at('textures', ref['index'])
        surface.image = _integer(texture['source'], len(glb.doc['images']) - 1)
        surface.transform = ref.get('extensions', {}).get('KHR_texture_transform', {})
        channel = _integer(surface.transform.get('texCoord', ref.get('texCoord', 0)), 7)
        surface.uv_key = f'TEXCOORD_{channel}'
        sampler = glb.at('samplers', texture['sampler']) if 'sampler' in texture else {}
        surface.wrap = (sampler.get('wrapS', 10497), sampler.get('wrapT', 10497))
        _require(all(mode in (33071, 33648, 10497) for mode in surface.wrap), 'Invalid sampler wrap mode')
    return surface


def _coordinates(glb, attributes, surface, count):
    _require(surface.uv_key in attributes, 'Base texture is missing its UV coordinates')
    uv = glb.array(attributes[surface.uv_key], 2, count)
    _require(len(uv) == count, 'UV count does not match position count')
    transform = surface.transform
    if transform:
        uv *= _vec(transform.get('scale', [1, 1]), 2)
        angle = transform.get('rotation', 0)
        _require(type(angle) in (float, int) and abs(angle) < 1e5, 'Invalid UV rotation')
        c, s = math.cos(angle), math.sin(angle)
        uv = uv @ np.array([[c, s], [-s, c]])
        uv += _vec(transform.get('offset', [0, 0]), 2)
    _require(np.max(np.abs(uv)) <= 1024, 'Texture coordinates outside supported range')
    for dim, mode in enumerate(surface.wrap):
        if mode == 33071:
            uv[:, dim] = uv[:, dim].clip(0, 1)
    return uv


def _geometry(glb, parts, wheelbase, origin, warnings):
    vertices = np.zeros(sum(len(part[2]) for part in parts), dtype=VERTEX)
    index_blocks, surfaces = [], {}
    base = removed = 0
    for part, linear, xyz, faces in parts:
        attributes = part['attributes']
        count = len(xyz)
        section = slice(base, base + count)
        block = vertices[section]
        material = part.get('material')
        if material not in surfaces:
            surfaces[material] = _surface(glb, part)
        surface = surfaces[material]
        surface.slices.append(section)
        block['slot'] = surface.slot
        if surface.image is not None:
            block['uv'] = _coordinates(glb, attributes, surface, count)
        if 'COLOR_0' in attributes and 'Vertex colors are not baked; using material base colors.' not in warnings:
            warnings.append('Vertex colors are not baked; using material base colors.')
        points = block['position']
        points[:] = (xyz - origin) / wheelbase
        _require(np.max(np.abs(points[:, 0])) <= 1.5 and np.max(np.abs(points[:, 1])) <= 1
                 and -.15 <= points[:, 2].min() and points[:, 2].max() <= 1.5,
                 'Mesh outside vehicle bounds; check axis, wheelbase, centering, ground and object filters')
        # Test the actual float32 positions sent to the game, not the doubles
        # before quantization. A vanishing triangle must not abort the import.
        a, b, c = faces.T
        cross = np.cross(points[b] - points[a], points[c] - points[a])
        valid = (cross != 0).any(axis=1)
        removed += int(len(valid) - valid.sum())
        faces = faces[valid]
        determinant = np.linalg.det(linear)
        _require(np.isfinite(determinant) and abs(determinant) > 1e-18, 'Singular node transform')
        if 'NORMAL' in attributes:
            source = glb.array(attributes['NORMAL'], 3, count)
            _require(len(source) == count, 'Normal count does not match position count')
            # Row-vector equivalent of inverse transpose, including nonuniform scale.
            normals = source @ np.linalg.inv(linear)
        else:
            normals = np.zeros((count, 3))
        lengths = np.linalg.norm(normals, axis=1)
        missing = lengths < 1e-14
        if missing.any():
            # Compute area-weighted normals in the final space, compensating for
            # source reflections as well as the glTF → UE handedness change.
            generated = np.zeros_like(normals)
            weighted = cross[valid].astype(np.float64) * np.sign(determinant)
            for ids in faces.T:
                np.add.at(generated, ids, weighted)
            normals[missing] = generated[missing]
            lengths = np.linalg.norm(normals, axis=1)
        normals[lengths == 0] = [0, 0, 1]  # Unused vertices or cancelling faces.
        lengths[lengths == 0] = 1
        block['normal'] = normals / lengths[:, None]
        _require(np.isfinite(block['normal']).all(), 'Invalid transformed normal')
        if len(faces):
            index_blocks.append(faces + base)
        base += count
    _require(index_blocks, 'No nondegenerate triangles')
    indices = np.concatenate(index_blocks).astype('<u4', copy=False).reshape(-1)
    _require((vertices['slot'][indices] == 0).any(), 'No opaque exterior faces; check material names')
    if removed:
        warnings.append(f'Removed {removed} zero-area triangles.')
    return vertices, indices, list(surfaces.values())


def _srgb(values):
    return np.where(values <= .0031308, 12.92 * values, 1.055 * values ** (1 / 2.4) - .055)


def _tile(glb, surface, uv, x, y, width, height, atlas):
    # Bake repeat/mirrored-repeat into this tile rather than letting a repeated
    # UV pick up a neighboring material. Preserve a one-pixel edge gutter.
    uvs = [uv[s] for s in surface.slices]
    low = np.floor(np.min([a.min(axis=0) for a in uvs], axis=0))
    high = np.ceil(np.max([a.max(axis=0) for a in uvs], axis=0))
    span = np.maximum(1, high - low).astype(int)
    _require(span.max() <= 32, 'More than 32 texture repeats on one material; bake its UVs before exporting')
    w, h = width - 2, height - 2
    image = glb.image(surface.image)
    sx, sy = max(1, round(w / span[0])), max(1, round(h / span[1]))
    pixels = np.asarray(image.resize((sx, sy), Image.Resampling.LANCZOS))
    xfer = np.arange(256) / 255.
    linear = np.where(xfer <= .04045, xfer / 12.92, ((xfer + .055) / 1.055) ** 2.4)
    lookup = np.rint(_srgb(linear[:, None] * surface.color[:3]) * 255).astype(np.uint8)
    pixels = lookup[pixels, np.arange(3)]

    def samples(n, size, axis):
        t = low[axis] + ((np.arange(n) + .5) / n) * span[axis]
        if surface.wrap[axis] == 33648:
            t = 1 - np.abs(t % 2 - 1)
        else:
            t = t % 1
        return np.minimum(size - 1, (t * size).astype(int))

    tile = pixels[samples(h, sy, 1)[:, None], samples(w, sx, 0)]
    atlas[y:y+height, x:x+width] = np.pad(tile, ((1, 1), (1, 1), (0, 0)), mode='edge')
    for coords in uvs:
        coords[:] = ([x + 1.5, y + 1.5] + (coords - low) / span * [w - 1, h - 1]) / len(atlas)


def _bake(glb, surfaces, vertices, side):
    atlas = np.zeros((side, side, 3), dtype=np.uint8)
    flat = [s for s in surfaces if s.slot == 0 and s.image is None]
    tiles = [s for s in surfaces if s.image is not None]
    _require(len(tiles) <= 64, 'More than 64 textured materials; combine materials before export')
    # Swatches use an independent strip: a large number of untextured trim
    # colors should not consume the resolution available to a single livery.
    columns = side // 8
    top = math.ceil(len(flat) / columns) * 8
    for i, surface in enumerate(flat):
        x, y = (i % columns) * 8, (i // columns) * 8
        atlas[y:y+8, x:x+8] = np.rint(255 * _srgb(surface.color[:3]))
        for section in surface.slices:
            vertices['uv'][section] = ((x + 4) / side, (y + 4) / side)
    if tiles:
        columns = math.ceil(math.sqrt(len(tiles)))
        rows = math.ceil(len(tiles) / columns)
        w, h = side // columns, (side - top) // rows
        for i, surface in enumerate(tiles):
            _tile(glb, surface, vertices['uv'], (i % columns) * w, top + (i // columns) * h, w, h, atlas)
    return Image.fromarray(atlas).convert('RGBA').tobytes('raw', 'BGRA')


def convert_glb(data: bytes, destination: Path, *, forward='+Z', wheelbase=None, center=None,
                ground=None, exclude=None, atlas=1024) -> dict:
    """Validate first; write a new data-only sidecar, never replace an existing one."""
    _require(forward in AXES and type(atlas) is int and atlas in ATLAS_SIZES, 'Invalid source axis or atlas size')
    report = {'forward': forward, 'atlas': atlas, 'excluded': [], 'warnings': []}
    try:
        model = _Glb(data)
        if model.doc.get('animations'):
            report['warnings'].append('Animation tracks ignored; imported the default static pose.')
        parts, wheels = _parts(model, forward, exclude, report)
        scale, origin = _alignment(parts, wheels, wheelbase, center, ground, report['warnings'])
        vertices, indices, surfaces = _geometry(model, parts, scale, origin, report['warnings'])
        pixels = _bake(model, surfaces, vertices, atlas)
    except (AttributeError, KeyError, TypeError, IndexError, RecursionError, OverflowError, struct.error,
            np.linalg.LinAlgError, Image.DecompressionBombError, re.error, OSError, SyntaxError) as error:
        raise ValueError(f'Invalid or unsupported GLB: {error}') from error
    with Path(destination).open('xb') as stream:
        stream.write(HEADER.pack(b'APXCAR02', len(vertices), len(indices), atlas))
        stream.write(vertices)
        stream.write(indices)
        stream.write(pixels)
    report.update(vertices=len(vertices), triangles=len(indices) // 3, wheelbase=scale,
                  center=float(origin[0]), ground=float(origin[2]), lateral=float(origin[1]))
    return report


def import_glb(source: Path, destination: Path, **options) -> dict:
    """Read a bounded local file and convert it with the options above."""
    source = Path(source)
    _require(source.is_file() and source.suffix.lower() == '.glb', 'Choose an existing local .glb file')
    _require(Path(destination).suffix.lower() == '.mesh', 'Choose a .mesh output path')
    with source.open('rb') as stream:
        data = stream.read(MAX_BYTES + 1)
    return convert_glb(data, destination, **options)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--forward', choices=AXES, default='+Z', help='Nose direction; use --forward=-Z for negative axes')
    parser.add_argument('--wheelbase', type=float, help='Distance between axles in source coordinates')
    parser.add_argument('--center', type=float, help='Axle midpoint along selected forward axis')
    parser.add_argument('--ground', type=float, help='Road height along source +Y')
    parser.add_argument('--exclude', help='Simple case-insensitive part-name pattern; replaces automatic exclusions')
    parser.add_argument('--atlas', type=int, choices=ATLAS_SIZES, default=1024)
    result = import_glb(**vars(parser.parse_args(argv)))
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError) as exc:
        sys.exit(f'Car import: {exc}')
