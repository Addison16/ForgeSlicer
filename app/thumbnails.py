"""Bounded, CPU-only orthographic product shots for the local model library.

Project validated triangles, scan-convert at pixel centers and keep only the
nearest face per pixel. The low-resolution preview never changes print data.
"""

import io
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from . import mesh

_SIZE = 512
_OUTPUT = 384
# Budgets cover overdraw too, e.g. many copies of the same large triangle.
_MAX_ROWS = 2_000_000
_MAX_PIXELS = 4_000_000
_BATCH = 100_000
_FACE_BITS = 22  # mesh._load limits the input to fewer than 2^21 faces.
_PRECISION = 65536
_AZ, _EL = np.radians([36, 28])
_S, _C = np.sin(_EL), np.cos(_EL)
_VIEW = np.array(
    [
        [np.cos(_AZ), np.sin(_AZ), 0],
        [np.sin(_AZ) * _S, -np.cos(_AZ) * _S, -_C],
        [np.sin(_AZ) * _C, -np.cos(_AZ) * _C, _S],
    ],
    dtype=np.float32,
)


def _project(points):
    """Choose a framing and sample count before allocating a raster."""
    lo, hi = mesh._extents(points)
    center = np.asarray(lo, float) * 0.5 + np.asarray(hi, float) * 0.5
    span = float(np.max(hi.astype(float) - lo))
    if span <= 0:
        raise ValueError("No visible surfaces in this model.")
    triangles = np.empty(points.shape, dtype=np.float32)
    for start in range(0, len(points), 65536):
        block = points[start : start + 65536]
        local = ((block - center) / span).astype(np.float32)
        triangles[start : start + len(block)] = local @ _VIEW.T
    low, high = mesh._extents(triangles)
    extent = float(np.max((high - low)[:2]))
    # A long, thin part can point along the lens. Turn it about the
    # build axis in that case, keeping projected depth in a compact range.
    if extent < 0.4:
        turn = np.array([[0, -1, 0], [1, 0, 0], [0, 0, 1]], dtype=np.float32)
        correction = _VIEW @ turn @ _VIEW.T
        for start in range(0, len(triangles), 65536):
            block = triangles[start : start + 65536]
            block[:] = block @ correction.T
        low, high = mesh._extents(triangles)
        extent = float(np.max((high - low)[:2]))
        if extent < 0.1:
            raise ValueError("No visible surfaces in this model.")
    triangles -= (low + high) * 0.5

    # First lower supersampling for intricate prints. Only exceptionally
    # overlapping inputs need a decimated preview. The rasterizer also applies
    # hard budgets, since projected areas are just estimates of pixel counts.
    rows = area = 0.0
    for start in range(0, len(triangles), 65536):
        chunk = triangles[start : start + 65536]
        rows += float(np.ptp(chunk[:, :, 1], axis=1).sum())
        a, b, c = chunk[:, 0], chunk[:, 1], chunk[:, 2]
        area += (
            float(
                np.abs(
                    (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
                ).sum()
            )
            * 0.5
        )
    per_pixel = 0.80 / extent
    desired = min(
        _SIZE,
        0.90 * _MAX_ROWS / max(rows * per_pixel, 1),
        math.sqrt(0.90 * _MAX_PIXELS / max(area * per_pixel**2, 1)),
    )
    side = max(160, int(desired))
    scale = side * per_pixel
    # In camera space, world height equals -cos(elevation)*Y + sin(elevation)*Z.
    center_height = (-_C * (low[1] + high[1]) + _S * (low[2] + high[2])) * 0.5
    floor = ((float(lo[2]) - center[2]) / span - center_height) * scale
    if desired < side:
        step = math.ceil(max(rows * scale / _MAX_ROWS, area * scale**2 / _MAX_PIXELS) * 1.1)
        # Deterministic stratified sampling avoids repeatedly selecting the
        # same side of every facet pair or the same face of a repeated part.
        starts = np.arange(0, len(triangles), step)
        offsets = np.random.default_rng(0).integers(0, np.minimum(step, len(triangles) - starts))
        triangles = triangles[starts + offsets]
    triangles *= scale
    triangles[:, :, :2] += (side - 1) * 0.5
    return triangles, side, floor


def _runs(lengths, limit):
    """Expand variable-length sequences in bounded chunks, yielding row,offset."""
    ends = np.cumsum(lengths, dtype=np.int64)
    total = min(limit, int(ends[-1]))
    for start in range(0, total, _BATCH):
        where = np.arange(start, min(total, start + _BATCH))
        row = np.searchsorted(ends, where, side="right")
        yield row, where - (ends[row] - lengths[row])


def _raster(triangles, side):
    """Rasterize the long side of a triangle against its two short sides."""
    packed = np.zeros(side * side, dtype=np.int64)
    row_budget, pixel_budget = _MAX_ROWS, _MAX_PIXELS
    for start in range(0, len(triangles), 65536):
        if not row_budget or not pixel_budget:
            break
        t = triangles[start : start + 65536].astype(float)
        order = t[:, :, 1].argsort(axis=1)
        t = np.take_along_axis(t, order[:, :, None], axis=1)
        a, b, c = t[:, 0], t[:, 1], t[:, 2]
        n = np.cross(b - a, c - a)
        lower = np.ceil(a[:, 1]).astype(int)
        heights = np.floor(c[:, 1]).astype(int) - lower + 1
        heights[np.abs(n[:, 2]) < 1e-10] = 0
        for face, off in _runs(heights, row_budget):
            row_budget -= len(face)
            y = lower[face] + off
            top = y < b[face, 1]
            # For a horizontal bottom edge use the upper short edge.
            end = np.where((top | (c[face, 1] == b[face, 1]))[:, None], a[face], c[face])
            short = b[face, 0] + ((y - b[face, 1]) * (end[:, 0] - b[face, 0]) / (end[:, 1] - b[face, 1]))
            long = a[face, 0] + (
                (y - a[face, 1]) * (c[face, 0] - a[face, 0]) / (c[face, 1] - a[face, 1])
            )
            left = np.ceil(np.minimum(short, long)).astype(int)
            width = np.floor(np.maximum(short, long)).astype(int) - left + 1
            for row, xoff in _runs(width, pixel_budget):
                ids = face[row]
                x, yy = left[row] + xoff, y[row]
                z = a[ids, 2] - ((x - a[ids, 0]) * n[ids, 0] + (yy - a[ids, 1]) * n[ids, 1]) / n[ids, 2]
                depth = np.rint((z + side * 4) * _PRECISION).astype(np.int64)
                # Store face id and depth atomically, with zero for no hit.
                np.maximum.at(packed, yy * side + x, (depth << _FACE_BITS) | (ids + start))
                pixel_budget -= len(row)
            if not pixel_budget:
                break
    return packed.reshape(side, side)


def _blur(values, radius):
    """Separable box filter with zero padding."""
    width = 2 * radius + 1
    for _ in range(2):
        padded = np.pad(values, ((radius + 1, radius), (0, 0)))
        sums = np.cumsum(padded, axis=0)
        values = ((sums[width:] - sums[:-width]) / width).T
    return values


def _studio(triangles, packed, floor):
    side = len(packed)
    mid = (side - 1) * 0.5
    yy, xx = np.nonzero(packed)
    if not len(xx):
        raise ValueError("No visible surfaces in this model.")
    depth = ((packed >> _FACE_BITS).astype("f") / _PRECISION) - side * 4
    face = packed[yy, xx] & ((1 << _FACE_BITS) - 1)
    a, b, c = triangles[face].transpose(1, 0, 2)
    n = np.cross(b - a, c - a)
    n *= np.sign(n[:, 2:3])
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
    x, y = (xx.astype("f") - mid) / side, (yy.astype("f") - mid) / side
    z = depth[yy, xx]

    # A receiver on the build plane catches both soft and contact shadows.
    height = np.maximum(0, _S * z - _C * (yy - mid) - floor)
    sx = np.rint(xx + height * 0.25).astype(int)
    sy = np.rint(yy + height * (_C - 0.13)).astype(int)
    inside = (sx < side) & (sy < side)
    shadow = np.zeros((side, side), dtype="f")
    np.maximum.at(shadow, (sy[inside], sx[inside]), 0.86 * np.exp(-height[inside] * 4 / side))
    contact = _blur(_blur(shadow, side // 60), side // 60)
    shadow = _blur(_blur(contact, side // 22), side // 22)
    v = np.linspace(-1, 1, side, dtype="f")
    bg = (
        28
        + 23 * np.exp(-1.45 * (v[:, None] - 0.2) ** 2 - 0.95 * v[None, :] ** 2)
        + 5 * v[:, None]
        + 3 * v[None, :]
    )
    rgb = (bg * (1 - 0.7 * contact - 0.62 * shadow))[:, :, None] * np.array(
        [0.94, 0.96, 1.04], dtype="f"
    )

    # Approximate short-range occlusion with two screen-space depth stencils.
    occlusion = np.zeros(len(xx), dtype="f")
    nx, ny, nz = n.T
    for d in (max(1, side // 96), side // 24):
        for dx, dy in ((d, 0), (-d, 0), (0, d), (0, -d)):
            dz = depth[yy + dy, xx + dx] - z
            occlusion += np.clip((dz * nz + dx * nx + dy * ny) / d, 0, 1)
    shade = np.exp(-occlusion * 0.115)
    key = np.maximum(0, -0.68 * nx - 0.54 * ny + 0.50 * nz)
    rim = np.maximum(0, 0.92 * nx - 0.36 * ny - 0.16 * nz)
    diffuse = 0.20 + 0.96 * key + 0.52 * rim + 0.10 * nz - 0.22 * y - 0.055 * x
    spec = (
        np.maximum(0, (-0.39 - 0.18 * x) * nx + (-0.32 - 0.16 * y) * ny + 0.86 * nz) ** 23
        + 0.9 * np.maximum(0, 0.72 * nx - 0.31 * ny + 0.61 * nz) ** 26
    )
    color = diffuse[:, None] ** 0.55 * np.array([275, 111, 36], dtype="f")
    color += spec[:, None] * np.array([86, 82, 76], dtype="f")
    rgb[yy, xx] = color * shade[:, None]
    return np.clip(rgb, 0, 255).astype("uint8")


def render(path: Path, target: Path) -> dict:
    """Write a WebP thumbnail and return the model's unmodified metadata."""
    points, info = mesh._load(path)
    triangles, side, floor = _project(points)
    del points
    raster = _raster(triangles, side)
    pixels = _studio(triangles, raster, floor)
    image = Image.fromarray(pixels).resize((_OUTPUT, _OUTPUT), Image.Resampling.LANCZOS)
    image.save(target, format="WEBP", quality=90)
    return info


def cover(data):
    """Decode one frame of a bounded raster photo, stripping embedded metadata."""
    try:
        with Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as src:
            if src.width * src.height > 16_000_000:
                return None
            src.thumbnail((384, 384))
            img = ImageOps.exif_transpose(src).convert("RGB")
            img.info.clear()
            buf = io.BytesIO()
            img.save(buf, format="WEBP", quality=82)
            return buf.getvalue()
    except (Image.DecompressionBombError, OSError, ValueError, SyntaxError):
        return None
