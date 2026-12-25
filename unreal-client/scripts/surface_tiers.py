"""Derive a distribution tier in memory; never replace the artist masters on disk."""
from __future__ import annotations

import io
from pathlib import Path

from fetch_surfaces import DEST, SCANS, verify

# Factor, JPEG normal quality. Color and roughness use three quality steps less.
PROFILES = {'full': (1, 100), 'compact': (1, 94), 'balanced': (2, 95), 'small': (4, 94), 'lite': (0, 0)}


def filtered(data: dict[str, bytes], factor: int, quality: int) -> dict[str, bytes]:
    # These optional build-time dependencies live in the existing track-compiler environment.
    import numpy as np
    from PIL import Image

    def read(channel):
        return np.asarray(Image.open(io.BytesIO(data[channel])), dtype=np.float32) / 255.

    def average(image):
        h, w = image.shape[:2]
        if factor == 1:
            return image
        return image.reshape(h // factor, factor, w // factor, factor, -1).mean(axis=(1, 3))

    result = {}

    def encode(channel, pixels):
        out = io.BytesIO()
        image = Image.fromarray(np.clip(pixels * 255 + .5, 0, 255).astype('uint8'))
        image.save(out, 'JPEG', quality=quality if channel == 'NormalDX' else quality - 3,
                   subsampling=0, optimize=False)
        result[channel] = out.getvalue()

    # Filter unit vectors, not the individual encoded RGB channels. The vector
    # length lost when averaging measures unresolved surface slope variation.
    n = read('NormalDX') * 2 - 1
    n /= np.maximum(np.linalg.norm(n, axis=2, keepdims=True), 1.e-6)
    n = average(n)
    length = np.linalg.norm(n, axis=2, keepdims=True)
    encode('NormalDX', .5 + .5 * n / np.maximum(length, 1.e-6))
    del n
    roughness = average(read('Roughness')[:, :, None])
    encode('Roughness', np.sqrt(roughness ** 2 + .45 * np.maximum(0, 1. - length))[:, :, 0])
    del roughness, length
    if factor == 1:
        encode('Color', read('Color'))
    else:
        color = read('Color')
        linear = average(np.where(color < .04045, color / 12.92, ((color + .055) / 1.055) ** 2.4))
        encode('Color', np.where(linear < .0031308, linear * 12.92, 1.055 * linear ** (1 / 2.4) - .055))
    return result


def surfaces(profile: str):
    if profile == 'lite':
        return
    for surface, (_, channels) in SCANS.items():
        data = {}
        for channel, expected in channels.items():
            path = DEST / f'T_{surface}_{channel}.jpg'
            if path.is_symlink() or not path.resolve().is_relative_to(Path(__file__).resolve().parents[1]):
                raise ValueError(f'Unexpected scan path: {path}')
            data[channel] = path.read_bytes()
            verify(data[channel], expected, path.name)
        if profile != 'full':
            data = filtered(data, *PROFILES[profile])
        for channel, encoded in data.items():
            yield f'T_{surface}_{channel}.jpg', encoded
