"""Restore a locked-camera corner from a registered clean reference."""
from pathlib import Path

import numpy as np
from PIL import Image

if __package__:
    from .quote_gate import output_path
else:
    from quote_gate import output_path

BOX = (.86, .88, .995, .995)


def apply_clean_base_patch(frame_rgb, clean_base_rgb, box_norm=BOX, feather_px=12, ring_px=10):
    frame = np.asarray(frame_rgb)
    h, w, channels = frame.shape
    left, top, right, bottom = box_norm
    if (channels != 3 or not 0 <= left < right <= 1 or not 0 <= top < bottom <= 1
            or feather_px < 0 or ring_px < 1):
        raise ValueError("Invalid RGB frame, normalized box, feather or ring")
    base = np.asarray(clean_base_rgb)
    if base.shape != frame.shape:
        base = np.asarray(Image.fromarray(base).resize((w, h), Image.Resampling.LANCZOS))
    x0, y0 = int(left*w), int(top*h)
    x1, y1 = int(np.ceil(right*w)), int(np.ceil(bottom*h))
    px, py = max(0, x0-feather_px), max(0, y0-feather_px)
    ex, ey = min(w, x1+feather_px), min(h, y1+feather_px)
    rx, ry = max(0, px-ring_px), max(0, py-ring_px)
    region = np.s_[ry:min(h, ey+ring_px), rx:min(w, ex+ring_px)]
    ring = np.ones(base[region].shape[:2], dtype=bool)
    ring[py-ry:ey-ry, px-rx:ex-rx] = False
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
    if dest == source:
        raise ValueError("Choose a separate output directory")
    with Image.open(clean_base_path) as im:
        base = np.array(im.convert("RGB"))
    paths = sorted(p for p in source.iterdir() if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".bmp"})
    if not paths:
        raise ValueError("No input frames")
    dest.mkdir(parents=True, exist_ok=True)
    for path in paths:
        with Image.open(path) as im:
            frame = np.asarray(im.convert("RGB"))
        patched = apply_clean_base_patch(frame, base, box_norm, feather_px)
        Image.fromarray(patched).save(output_path(dest/path.name))
    return dest
