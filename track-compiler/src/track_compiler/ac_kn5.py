"""Write static KN5 v5 scenes for original tracks. No game assets or reader required.

Supports standard Assetto Corsa shaders (ksPerPixel, ksPerPixelNM, ksTree,
ksMultilayer_fresnel_nm), mipmapped DXT1/DXT5/BGRA8 DDS, UV-aligned tangents,
explicit spherical normals (for trees), and non-renderable collision walls
(visible=True, renderable=False per Kunos convention).

Format references (field order, not dependencies):
https://github.com/gro-ove/actools/blob/master/AcTools/Kn5File/Kn5Writer.cs
https://github.com/moppius/blender-assetto-corsa-tools/blob/main/exporter/node_writer.py
"""
from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
import io
import re
import struct

import numpy as np
from PIL import Image

# Legacy 5-tuple or rich MeshSpec (both accepted by write_scene).
LegacyGeometry = tuple[str, str, np.ndarray, np.ndarray, np.ndarray | None]

_ALLOWED_SHADERS = frozenset({'ksPerPixel', 'ksPerPixelNM', 'ksTree', 'ksMultilayer_fresnel_nm'})


@dataclass(frozen=True)
class MaterialDef:
    """Explicit static KN5 material definition."""
    name: str
    shader: str = 'ksPerPixel'
    blend: int = 0
    alpha_tested: bool = False
    depth_mode: int = 0
    props: dict[str, float] = field(default_factory=dict)
    textures: tuple[tuple[str, int, str], ...] = ()  # (sampler, slot, texture_name)


@dataclass(frozen=True)
class MeshSpec:
    """Static mesh batch specification with optional explicit normals and flags."""
    name: str
    material: str
    xyz: np.ndarray
    faces: np.ndarray
    uv: np.ndarray | None = None
    normals: np.ndarray | None = None
    cast_shadows: bool | None = None
    visible: bool = True
    renderable: bool = True
    lod_out: float = 0.0
    double_sided: bool = False


Geometry = LegacyGeometry | MeshSpec


def _check_pot(image: Image.Image) -> tuple[int, int]:
    w, h = image.size
    if not (1 <= w <= 2048 and 1 <= h <= 2048) or (w & (w - 1)) or (h & (h - 1)):
        raise ValueError(f'Track texture must have power-of-two edges up to 2048 (got {w}x{h})')
    return w, h


def _mip_chain(image: Image.Image, *, sharp_alpha: bool = False, is_normal: bool = False) -> list[Image.Image]:
    image = image.convert('RGBA')
    w, h = _check_pot(image)
    levels = max(w, h).bit_length()
    out = [image]
    base_cov = None
    if sharp_alpha:
        a0 = np.asarray(image, dtype=np.uint8)[..., 3]
        base_cov = float((a0 >= 128).mean())
    for i in range(1, levels):
        nw, nh = max(1, w >> i), max(1, h >> i)
        if is_normal:
            arr = np.asarray(out[-1], dtype=np.float32)
            # Average unit tangent-space normals, then renormalize; preserve alpha gloss.
            n = arr[..., :3] * (2.0 / 255.0) - 1.0
            n_im = Image.fromarray(np.clip((n * 0.5 + 0.5) * 255.0 + 0.5, 0, 255).astype(np.uint8))
            ds = np.asarray(n_im.resize((nw, nh), Image.Resampling.BOX), dtype=np.float32) * (2.0 / 255.0) - 1.0
            ln = np.maximum(np.linalg.norm(ds, axis=2, keepdims=True), 1e-6)
            ds = ds / ln * 0.5 + 0.5
            al = np.asarray(out[-1].getchannel(3).resize((nw, nh), Image.Resampling.BOX), dtype=np.uint8)
            merged = np.empty((nh, nw, 4), dtype=np.uint8)
            merged[..., :3] = np.clip(ds * 255.0 + 0.5, 0, 255).astype(np.uint8)
            merged[..., 3] = al
            out.append(Image.fromarray(merged, 'RGBA'))
            continue
        cur = out[-1].resize((nw, nh), Image.Resampling.BOX)
        if sharp_alpha and base_cov is not None and base_cov > 0.0:
            arr = np.asarray(cur, dtype=np.uint8).copy()
            al = arr[..., 3]
            if al.size >= 4:
                # Preserve mip-0 alpha-test coverage so distant foliage never thins out.
                thresh = np.quantile(al, max(0.0, min(1.0, 1.0 - base_cov)))
                if thresh > 1:
                    scale = 128.0 / float(thresh)
                    arr[..., 3] = np.clip(al.astype(np.float32) * scale + 0.5, 0, 255).astype(np.uint8)
            cur = Image.fromarray(arr, 'RGBA')
        out.append(cur)
    return out


def dds(image: Image.Image) -> bytes:
    """Uncompressed A8R8G8B8 with prefiltered mips, including 1x1. No external codecs."""
    w, h = _check_pot(image)
    chain = _mip_chain(image)
    header = struct.pack('<4s7I44x8I5I', b'DDS ', 124, 0x2100f, h, w, 4 * w, 0, len(chain),
                         32, 0x41, 0, 32, 0xff0000, 0xff00, 0xff, 0xff000000,
                         0x401008, 0, 0, 0, 0)
    return b''.join([header, *(im.tobytes('raw', 'BGRA') for im in chain)])


def dds_dxt(image: Image.Image, fmt: str = 'DXT1', *, sharp_alpha: bool = False,
            is_normal: bool = False) -> bytes:
    """Block-compressed DX9 DDS (DXT1/DXT5) with full mipmap chain down to 1x1."""
    if fmt not in ('DXT1', 'DXT5'):
        raise ValueError(f'Unsupported DDS format: {fmt}')
    w, h = _check_pot(image)
    if min(w, h) < 4:
        return dds(image)
    block = 8 if fmt == 'DXT1' else 16
    chain = _mip_chain(image, sharp_alpha=sharp_alpha, is_normal=is_normal)
    linear_size = max(1, (w + 3) // 4) * max(1, (h + 3) // 4) * block
    # DDSD_CAPS | HEIGHT | WIDTH | PIXELFORMAT | MIPMAPCOUNT | LINEARSIZE
    header = struct.pack('<4s7I44x2I4s5I5I', b'DDS ', 124, 0xA1007, h, w, linear_size, 0, len(chain),
                         32, 0x4, fmt.encode('ascii'), 0, 0, 0, 0, 0,
                         0x401008, 0, 0, 0, 0)
    parts = [header]
    buf = io.BytesIO()
    for im in chain:
        buf.seek(0)
        buf.truncate(0)
        im.save(buf, format='DDS', pixel_format=fmt)
        parts.append(buf.getvalue()[128:])
    return b''.join(parts)


def _string(s: str) -> bytes:
    if not re.fullmatch(r'[a-zA-Z0-9_.-]{1,120}', s):
        raise ValueError(f'Invalid internal KN5 name: {s!r}')
    return struct.pack('<I', len(s)) + s.encode('ascii')


def _node(kind: int, label: str, count: int = 0, active: bool = True) -> bytes:
    return struct.pack('<i', kind) + _string(label) + struct.pack('<i?', count, active)


def default_material(name: str) -> MaterialDef:
    """Single-layer opaque diffuse fallback for legacy callers."""
    gloss = name in ('ACX_GLASS', 'ACX_RIVER', 'ACX_SEA', 'steel')
    sign = name.startswith('panel')
    return MaterialDef(
        name=name,
        shader='ksPerPixel',
        props={'ksAmbient': .50 if sign else .40, 'ksDiffuse': .44,
               'ksSpecular': .36 if gloss else .045, 'ksSpecularEXP': 76. if gloss else 14.,
               'ksEmissive': 0., 'ksAlphaRef': 0.},
        textures=(('txDiffuse', 0, name + '.dds'),),
    )


def _encode_material(mat: MaterialDef, known_textures: set[str]) -> bytes:
    if mat.shader not in _ALLOWED_SHADERS:
        raise ValueError(f'Unsupported shader {mat.shader} on {mat.name}')
    if not (0 <= mat.blend <= 2 and 0 <= mat.depth_mode <= 2 and mat.textures):
        raise ValueError(f'Invalid material flags/textures on {mat.name}')
    header = _string(mat.name) + _string(mat.shader) + struct.pack(
        '<BBii', mat.blend, int(bool(mat.alpha_tested)), mat.depth_mode, len(mat.props))
    params = b''.join(_string(k) + struct.pack('<f36x', float(v)) for k, v in mat.props.items())
    samplers = [struct.pack('<I', len(mat.textures))]
    for sampler, slot, tex_name in mat.textures:
        if tex_name not in known_textures:
            raise ValueError(f'Material {mat.name} references missing texture {tex_name}')
        samplers.append(_string(sampler) + struct.pack('<I', int(slot)) + _string(tex_name))
    return header + params + b''.join(samplers)


def _batches(p: np.ndarray, f: np.ndarray) -> Iterator[tuple[np.ndarray, np.ndarray]]:
    """Cull by 1 km cells and keep all triangles intact with local unsigned-short indices."""
    cell = np.floor(p[f[:, 0]][:, [0, 2]] * .001).astype(np.int64)
    code = cell[:, 0] * 1000000 + cell[:, 1]
    order = np.argsort(code, kind='stable')
    boundaries = np.flatnonzero(np.diff(code[order])) + 1
    for group in np.split(order, boundaries):
        # Even if no vertices are shared, each section fits below 65535 vertices.
        for start in range(0, len(group), 21000):
            used, remap = np.unique(f[group[start:start + 21000]].ravel(), return_inverse=True)
            yield used, remap.astype('<u2')


def _to_spec(geom: Geometry) -> MeshSpec:
    if isinstance(geom, MeshSpec):
        return geom
    name, material, xyz, faces, uv = geom
    return MeshSpec(name=name, material=material, xyz=xyz, faces=faces, uv=uv)


def _mesh(parts: io.BytesIO, spec: MeshSpec, origin: np.ndarray, mat_idx: int) -> int:
    name, color = spec.name, spec.material
    p = np.asarray(spec.xyz - origin, dtype='<f4')
    f = np.asarray(spec.faces)
    if (p.ndim != 2 or p.shape[1] != 3 or not np.isfinite(p).all() or np.abs(p).max() > 200000
            or f.ndim != 2 or f.shape[1] != 3 or f.dtype.kind not in 'iu' or not f.size
            or f.min() < 0 or f.max() >= len(p)):
        raise ValueError(f'Invalid topology for {name}')
    uv = p[:, [0, 2]] / 8. if spec.uv is None else np.asarray(spec.uv, dtype='<f4')
    if uv.shape != (len(p), 2) or not np.isfinite(uv).all():
        raise ValueError(f'Invalid UVs for {name}')
    # Discard faces that collapsed on conversion to AC single precision.
    ab = p[f[:, 1]] - p[f[:, 0]]
    ac = p[f[:, 2]] - p[f[:, 0]]
    normal = np.cross(ab, ac)
    good = np.einsum('ij,ij->i', normal, normal) > 1.e-16
    if not good.all():
        f, normal, ab, ac = f[good], normal[good], ab[good], ac[good]
    if not len(f):
        raise ValueError(f'No usable faces for {name}')
    vertices = np.empty((len(p), 11), dtype='<f4')
    vertices[:, :3], vertices[:, 6:8] = p, uv
    n = vertices[:, 3:6]
    if spec.normals is not None:
        imp = np.asarray(spec.normals, dtype='<f4')
        if imp.shape != (len(p), 3) or not np.isfinite(imp).all():
            raise ValueError(f'Invalid explicit normals for {name}')
        ln = np.maximum(np.linalg.norm(imp, axis=1, keepdims=True), 1e-8)
        n[:] = imp / ln
    else:
        n.fill(0)
        for corner in f.T:
            for axis in range(3):
                n[:, axis] += np.bincount(corner, weights=normal[:, axis], minlength=len(p))
        length = np.linalg.norm(n, axis=1)
        n[length < 1.e-10] = (0, 1, 0)
        n /= np.where(length < 1.e-10, 1., length)[:, None]
        # Split sharp-crease corners (e.g. 90-deg barrier tops or tight apexes)
        # where area-weighted smoothing disagrees with the geometric face normal.
        unit_fn = (normal / np.linalg.norm(normal, axis=1, keepdims=True)).astype('<f4')
        bad_faces, bad_corners = np.nonzero(np.einsum('ijk,ik->ij', n[f], unit_fn) < .2)
        if bad_faces.size:
            f = f.astype(np.int64, copy=True)
            extra = vertices[f[bad_faces, bad_corners]].copy()
            extra[:, 3:6] = unit_fn[bad_faces]
            base_idx = len(vertices)
            vertices = np.concatenate((vertices, extra), axis=0)
            n = vertices[:, 3:6]
            f[bad_faces, bad_corners] = np.arange(base_idx, base_idx + bad_faces.size, dtype=np.int64)
            uv = vertices[:, 6:8]
            ab = vertices[f[:, 1], :3] - vertices[f[:, 0], :3]
            ac = vertices[f[:, 2], :3] - vertices[f[:, 0], :3]
    # UV-aligned tangent vectors (Gram-Schmidt orthonormalized against n) for normal maps.
    duv1 = uv[f[:, 1]] - uv[f[:, 0]]
    duv2 = uv[f[:, 2]] - uv[f[:, 0]]
    det = duv1[:, 0] * duv2[:, 1] - duv1[:, 1] * duv2[:, 0]
    inv_det = np.where(np.abs(det) > 1e-10, 1.0 / np.where(np.abs(det) > 1e-10, det, 1.0), 0.0)
    ft = (ab * duv2[:, 1:2] - ac * duv1[:, 1:2]) * inv_det[:, None]
    t = vertices[:, 8:11]
    t.fill(0)
    for corner in f.T:
        for axis in range(3):
            t[:, axis] += np.bincount(corner, weights=ft[:, axis], minlength=len(vertices))
    t -= n * np.einsum('ij,ij->i', n, t)[:, None]
    tl = np.linalg.norm(t, axis=1)
    missing_t = tl < 1e-6
    if missing_t.any():
        nm = n[missing_t]
        fb = np.cross(nm, np.array([0, 0, 1], np.float32))
        near_pole = np.abs(nm[:, 2]) > .98
        fb[near_pole] = np.cross(nm[near_pole], np.array([1, 0, 0], np.float32))
        t[missing_t] = fb
        tl = np.linalg.norm(t, axis=1)
    t /= np.where(tl < 1e-8, 1.0, tl)[:, None]
    if spec.double_sided:
        f = np.concatenate((f, f[:, [0, 2, 1]]), axis=0)
    if spec.cast_shadows is not None:
        shadows = bool(spec.cast_shadows)
    else:
        shadows = spec.renderable and color not in (
            'asphalt', 'shoulder', 'yellow', 'white', 'ACX_RIVER', 'ACX_SEA', 'ACX_SIDE')
    count = 0
    for used, idx in _batches(vertices[:, :3], f):
        v = vertices[used]
        mins, maxs = v[:, :3].min(0), v[:, :3].max(0)
        center = (mins + maxs) * .5
        radius = float(np.linalg.norm(maxs - mins) * .5) + .02
        parts.write(_node(2, f'{name}_{count:04d}'))
        parts.write(struct.pack('<???I', shadows, bool(spec.visible), False, len(v)))
        parts.write(v.tobytes())
        parts.write(struct.pack('<I', idx.size))
        parts.write(idx.tobytes())
        parts.write(struct.pack('<II6f?', mat_idx, 0, 0., float(spec.lod_out), *center, radius, bool(spec.renderable)))
        count += 1
    return count


def write_scene(meshes: Sequence[Geometry], transforms: dict[str, np.ndarray],
                textures: dict[str, bytes], origin: np.ndarray,
                materials: dict[str, MaterialDef] | None = None) -> bytes:
    """Flat root: ordered metric timing/spawn frames followed by baked static cells.

    When `materials` is omitted, each unique mesh material gets a single-layer
    `ksPerPixel` material referencing `<name>.dds` (with `textures[name]`).
    When `materials` is provided, `textures` keys may be either `<file>.dds` or
    base names (normalized to end with `.dds`).
    """
    specs = [_to_spec(g) for g in meshes]
    mat_names = sorted({s.material for s in specs})
    if not mat_names or len(mat_names) > 1024 or len({s.name for s in specs}) != len(specs):
        raise ValueError('Expected uniquely named geometry and a bounded material palette')
    if materials is None:
        mat_defs = [default_material(n) for n in mat_names]
        tex_map = {n + '.dds': textures[n] for n in mat_names}
    else:
        mat_defs = [materials[n] for n in mat_names]
        tex_map = {}
        for k, v in textures.items():
            tex_map[k if k.endswith('.dds') else k + '.dds'] = v
        used_tex = sorted({tex for m in mat_defs for _, _, tex in m.textures})
        tex_map = {k: tex_map[k] for k in used_tex}
    known_tex = set(tex_map)
    model = io.BytesIO()
    model.write(struct.pack('<6sii', b'sc6969', 5, len(tex_map)))
    for tname, payload in sorted(tex_map.items()):
        if not payload.startswith(b'DDS '):
            raise ValueError(f'Missing or invalid DDS for {tname}')
        model.write(struct.pack('<I', 1) + _string(tname) + struct.pack('<I', len(payload)))
        model.write(payload)
    model.write(struct.pack('<I', len(mat_defs)))
    for mdef in mat_defs:
        model.write(_encode_material(mdef, known_tex))
    mat_index = {m.name: i for i, m in enumerate(mat_defs)}
    root = model.tell()
    model.write(_node(1, 'ROOT'))
    model.write(np.eye(4, dtype='<f4').tobytes())
    for name, matrix in transforms.items():
        if matrix.shape != (4, 4) or not np.isfinite(matrix).all():
            raise ValueError('Bad marker transform')
        model.write(_node(1, name))
        model.write(matrix.astype('<f4').tobytes())
    children = len(transforms)
    for spec in specs:
        children += _mesh(model, spec, origin, mat_index[spec.material])
    model.seek(root)
    model.write(_node(1, 'ROOT', children))
    return model.getvalue()
