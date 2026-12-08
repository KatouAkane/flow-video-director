"""Restore a locked-camera corner from a registered clean reference."""
import os
from pathlib import Path

import numpy as np
from PIL import Image

if __package__:
    from .quote_gate import (
        DEFAULT_PATCH_FEATHER_PX,
        DEFAULT_PATCH_RING_PX,
        atomic_save_image,
        compute_clean_ring_geometry,
        output_path,
    )
else:
    from quote_gate import (
        DEFAULT_PATCH_FEATHER_PX,
        DEFAULT_PATCH_RING_PX,
        atomic_save_image,
        compute_clean_ring_geometry,
        output_path,
    )

BOX = (.86, .88, .995, .995)


def apply_clean_base_patch(frame_rgb, clean_base_rgb, box_norm=BOX,
                           feather_px=DEFAULT_PATCH_FEATHER_PX, ring_px=DEFAULT_PATCH_RING_PX):
    frame = np.asarray(frame_rgb)
    if frame.ndim != 3 or frame.shape[2] != 3:
        raise ValueError("Invalid RGB frame, normalized box, feather or ring")
    h, w, _channels = frame.shape
    try:
        geom = compute_clean_ring_geometry(w, h, box_norm, feather_px, ring_px)
    except ValueError as exc:
        raise ValueError("Invalid RGB frame, normalized box, feather or ring") from exc
    if not geom["has_clean_ring"]:
        raise ValueError("No clean reference ring available")
    base = np.asarray(clean_base_rgb)
    if base.shape != frame.shape:
        base = np.asarray(Image.fromarray(base).resize((w, h), Image.Resampling.LANCZOS))
    x0, y0, x1, y1 = geom["x0"], geom["y0"], geom["x1"], geom["y1"]
    px, py, ex, ey = geom["px"], geom["py"], geom["ex"], geom["ey"]
    rx, ry, rex, rey = geom["rx"], geom["ry"], geom["rex"], geom["rey"]
    region = np.s_[ry:rey, rx:rex]
    ring = np.ones(base[region].shape[:2], dtype=bool)
    ring[py - ry:ey - ry, px - rx:ex - rx] = False
    if not ring.any():
        raise ValueError("No clean reference ring available")
    source, target = base[region][ring], frame[region][ring]
    gain = np.clip(target.std(0) / np.maximum(source.std(0), 1.), .75, 1.35)
    bias = target.mean(0) - gain*source.mean(0)

    def taper(coords, start, end):
        distance = np.maximum(0, np.maximum(start-coords, coords-end+1))
        phase = np.minimum(1., distance/max(1, feather_px))
        return .5 + .5*np.cos(np.pi*phase)

    alpha = (taper(np.arange(py, ey), y0, y1)[:, None] * taper(np.arange(px, ex), x0, x1))[..., None]
    patch = np.s_[py:ey, px:ex]
    aligned = gain*base[patch] + bias
    out = frame.copy()
    out[patch] = np.clip(np.rint((1-alpha)*frame[patch] + alpha*aligned), 0, 255).astype(np.uint8)
    return out


def patch_frame_directory(frames_dir, clean_base_path, out_dir, box_norm=BOX, feather_px=12):
    dest = output_path(out_dir)
    source = Path(frames_dir).resolve()
    if dest == source or (dest.exists() and source.exists() and os.path.samefile(dest, source)):
        raise ValueError("Choose a separate output directory")
    with Image.open(clean_base_path) as im:
        base = np.array(im.convert("RGB"))
    paths = sorted(p for p in source.iterdir() if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".bmp"})
    if not paths:
        raise ValueError("No input frames")
    targets = [output_path(dest / path.name) for path in paths]
    dest.mkdir(parents=True, exist_ok=True)
    for path, target in zip(paths, targets):
        with Image.open(path) as im:
            frame = np.asarray(im.convert("RGB"))
        patched = apply_clean_base_patch(frame, base, box_norm, feather_px)
        atomic_save_image(Image.fromarray(patched), target)
    return dest
