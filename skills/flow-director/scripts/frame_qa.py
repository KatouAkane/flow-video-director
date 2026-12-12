"""Deterministic matte, motion and loop checks."""
import math
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

if __package__:
    from .quote_gate import atomic_save_image, output_path
    from .fast_assembler import resolve_tool
else:
    from quote_gate import atomic_save_image, output_path
    from fast_assembler import resolve_tool


def _decontaminate_edges(rgb, alpha):
    # A pixel composited over white cannot be darker than (1 - a) * 255.
    floor = rgb.min(axis=2)
    white = floor > 215
    fringe = (alpha > 0) & (alpha <= 180)
    rows, cols = np.nonzero(fringe & (white | (floor >= 254 - alpha)))
    height, width = alpha.shape
    dy, dx = np.mgrid[-2:3, -2:3].reshape(2, -1)
    inner = (np.abs(dy) <= 1) & (np.abs(dx) <= 1)
    # Bound working memory on 4K cutouts. Only alpha >= 220 is sampled, so
    # writing the corrected RGB back in batches cannot affect later batches.
    for start in range(0, len(rows), 16384):
        y, x = rows[start:start+16384], cols[start:start+16384]
        a = alpha[y, x, None].astype(np.float32) / 255
        raw = rgb[y, x].astype(np.float32)
        recovered = np.clip((raw - (1 - a) * 255) / np.maximum(a, .08), 0, 255)
        iy = y[:, None] + dy
        ix = x[:, None] + dx
        valid = (iy >= 0) & (iy < height) & (ix >= 0) & (ix < width)
        iy = np.clip(iy, 0, height - 1)
        ix = np.clip(ix, 0, width - 1)
        valid &= alpha[iy, ix] >= 220
        valid &= inner | ~(valid & inner).any(axis=1, keepdims=True)
        neighbors = rgb[iy, ix].astype(np.float32)
        count = valid.sum(axis=1, keepdims=True)
        mean = (neighbors * valid[..., None]).sum(axis=1) / np.maximum(count, 1)
        # Diffuse an actual foreground color nearest the local mean. Averaging
        # complementary hues directly would introduce a new gray contour.
        distance = np.square(neighbors - mean[:, None, :]).sum(axis=2)
        distance[~valid] = np.inf
        pigment = neighbors[np.arange(len(x)), distance.argmin(axis=1)]
        # Keep already-straight colored edges. Prefer the foreground sample
        # where low coverage or clipping makes inversion poorly conditioned.
        closer = np.square(recovered - pigment).sum(1) < np.square(raw - pigment).sum(1)
        mixed = np.where((a < .25) | white[y, x, None], pigment, recovered)
        restored = np.where(count > 0, mixed, recovered)
        correct = white[y, x] | ((count[:, 0] > 0) & closer)
        # A clipped white edge without any recoverable hue retains only
        # its coverage-weighted highlight, not the white backdrop.
        residual = restored.min(1) > 215
        restored[residual] *= a[residual]
        rgb[y[correct], x[correct]] = np.rint(restored[correct]).astype(np.uint8)
    return int((fringe & white).sum())


def sanitize_transparent_rgba(rgba_image_path, out_png_path, zero_alpha_cutoff=2, dehalo=True):
    src = Path(rgba_image_path)
    dest = output_path(out_png_path)
    before_bytes = src.stat().st_size
    with Image.open(src) as im:
        arr = np.array(im.convert("RGBA"), dtype=np.uint8, copy=True)
    rgb, alpha = arr[:, :, :3], arr[:, :, 3]
    transparent = alpha <= int(zero_alpha_cutoff)
    dirty_px = int((transparent & (rgb > 0).any(axis=2)).sum())
    alpha[transparent] = 0
    rgb[transparent] = 0
    dehalo_px = _decontaminate_edges(rgb, alpha) if dehalo else 0
    cleaned = Image.fromarray(arr)
    atomic_save_image(cleaned, dest, format="PNG", optimize=True)
    after_bytes = dest.stat().st_size
    return dict(
        cleaned_png=str(dest),
        bytes_before=before_bytes,
        bytes_after=after_bytes,
        saved_pct=round((1.0 - after_bytes / max(before_bytes, 1)) * 100.0, 2),
        dirty_transparent_pixels_zeroed=dirty_px,
        fringe_white_pixels_dehaloed=dehalo_px,
    )


def audit_cutout_dark_matte(rgba_image_path, out_check_jpg=None, dark_bg_rgb=(17, 17, 17), halo_threshold=0.08, clean_out_png=None):
    clean_stats = None
    target_src = Path(rgba_image_path)
    if clean_out_png:
        clean_stats = sanitize_transparent_rgba(target_src, clean_out_png)
        target_src = Path(clean_stats["cleaned_png"])
    src = target_src
    dest = output_path(out_check_jpg or src.with_name(src.stem + "_dark_matte_check.jpg"))
    with Image.open(src) as im:
        rgba = im.convert("RGBA")
    pixels = np.asarray(rgba)
    rgb, alpha = pixels[:, :, :3], pixels[:, :, 3]
    edge = (alpha >= 16) & (alpha <= 240)
    count = int(edge.sum())
    white = edge & (alpha <= 180) & (rgb > 215).all(axis=2)
    ratio = int(white.sum()) / count if count else 0.
    bg = Image.new("RGB", rgba.size, dark_bg_rgb)
    bg.paste(rgba, mask=rgba.getchannel("A"))
    atomic_save_image(bg, dest, format="JPEG", quality=94)
    res = dict(passed=ratio <= halo_threshold, halo_ratio=ratio, edge_pixel_count=count,
               edge_luma_mean=float((rgb[edge] @ [0.299, 0.587, 0.114]).mean()) if count else 0.)
    if clean_stats:
        res.update(clean_stats)
    return res


def analyze_frame_sequence(frames, fps, target_window_sec=None, check_loop_seam=False):
    n = len(frames)
    if not n or fps <= 0 or (target_window_sec is not None and target_window_sec <= 0):
        raise ValueError("Positive fps, duration and at least one frame required")
    weights = np.array([.299, .587, .114], dtype=np.float32)
    first = previous = np.asarray(frames[0]) @ weights
    steps, mse = [], []
    for i in range(1, n):
        current = np.asarray(frames[i]) @ weights
        delta = current - previous
        steps.append(float(np.abs(delta).mean()))
        mse.append(float(np.square(delta).mean()))
        previous = current
    d = np.array(steps)
    jitter = []
    for i, value in enumerate(d):
        local = np.median(d[max(0, i-3):i+4])
        if local > .5 and value > 1.85 * local:
            jitter.append(i+1)
    collapse = (np.flatnonzero(d > max(18., 3.2 * np.median(d))) + 1).tolist() if steps else []
    length = n if target_window_sec is None else min(n, max(1, round(target_window_sec * fps)))
    # A transition into the first retained frame is outside the window.
    def counts(indices):
        flags = np.zeros(n, dtype=int)
        flags[indices] = 1
        sums = flags.cumsum()
        return sums[length-1:] - sums[:n-length+1]

    if length > 1:
        prefix = np.r_[0., d.cumsum()]
        squared = np.r_[0., np.square(d).cumsum()]
        width = length - 1
        means = (prefix[width:] - prefix[:-width]) / width
        variance = (squared[width:] - squared[:-width]) / width - means**2
    else:
        variance = np.zeros(n)
    start = int(np.lexsort((np.arange(len(variance)), variance.round(8), counts(jitter), counts(collapse)))[0])
    result = dict(jitter_frame_indices=jitter, collapse_frame_indices=collapse, frame_displacements=steps,
                  trim_start_sec=start/fps, trim_end_sec=(start+length)/fps,
                  best_start_frame=start, best_end_frame=start+length-1)
    if check_loop_seam:
        seam = float(np.square(first-previous).mean())
        typical = float(np.median(mse)) if mse else 0.
        ok = seam <= max(4., 2.5 * typical)
        result.update(seam_mse=seam, median_step_mse=typical, loop_seamless=ok,
                      recommend_crossfade_frames=0 if ok else min(n//2, max(1, round(fps*.12))))
    return result


def _period_bounds(frames, fps, minimum):
    """Find the closest head/tail pair within the first/last quarter (up to 1s)."""
    n = len(frames)
    width = 1 + min(n // 4, n - minimum, math.ceil(fps))
    if width == 1:
        return 0, n - 1
    head, tail = frames[:width], frames[-width:][::-1]
    # Accumulate full-resolution luminance SSE in strips instead of retaining
    # two stacks of 4K float images or forming a (head, tail, H, W) tensor.
    cost = np.zeros((width, width))
    h, w = frames[0].shape[:2]
    rows = max(1, 524288 // (width * w))
    luma = np.array([.299, .587, .114])
    for y in range(0, h, rows):
        a = np.stack([f[y:y+rows] @ luma for f in head]).reshape(width, -1)
        b = np.stack([f[y:y+rows] @ luma for f in tail]).reshape(width, -1)
        cost += np.square(a).sum(1)[:, None] + np.square(b).sum(1) - 2 * (a @ b.T)
    # Resolve sub-pixel arithmetic ties by retaining the longest interval.
    _, _, start, removed = min(
        (round(float(cost[i, j] / (h*w)), 8), i+j, i, j)
        for i in range(width) for j in range(width) if i+j <= n-minimum
    )
    return start, n - 1 - removed


def make_seamless_loop_frames(frames, fps, crossfade_frames=None, min_loop_sec=1.5):
    """Return RGB frames and the measured post-dissolve Gate 2 report."""
    if not (math.isfinite(fps) and fps > 0 and math.isfinite(min_loop_sec) and min_loop_sec > 0):
        raise ValueError("Expected a positive fps and minimum loop duration")
    minimum = max(2, math.ceil(fps * min_loop_sec))
    if len(frames) < minimum:
        raise ValueError(f"Minimum loop duration requires at least {minimum} frames")
    source = [np.asarray(f) for f in frames]
    shape = source[0].shape
    if (len(shape) != 3 or shape[2] != 3 or min(shape) < 1
            or any(f.shape != shape or f.dtype != np.uint8 for f in source)):
        raise ValueError("Expected matching uint8 RGB frames")
    start, end = _period_bounds(source, fps, minimum)
    loop = source[start:end+1]
    k = crossfade_frames
    if k is None:
        k = 0 if np.array_equal(loop[0], loop[-1]) else min(len(loop)//2, max(1, round(.12*fps)))
    if isinstance(k, bool) or not isinstance(k, int) or not 0 <= k < len(loop):
        raise ValueError("crossfade_frames must be a nonnegative integer shorter than the selected loop")
    # Use real pre-roll when available. Clamp at frame zero instead of
    # reversing the animation or wrapping into uncorrected tail frames.
    for i in range(k):
        weight = .5 - .5 * math.cos(math.pi * (i+1) / k)
        before = source[max(0, start - k + 1 + i)]
        tail = loop[i-k].astype(np.float32)
        loop[i-k] = np.rint((1-weight)*tail + weight*before).astype(np.uint8)
    report = analyze_frame_sequence(loop, fps, check_loop_seam=True)
    if not report["loop_seamless"]:
        raise ValueError("The selected cut still needs a positive crossfade")
    report.update(start_frame=start, end_frame=end, frame_count=len(loop), fps=fps, crossfade_frames=k)
    return loop, report


def close_loop_frame_directory(frames_dir, out_dir, fps, crossfade_frames=None, min_loop_sec=1.5):
    dest = output_path(out_dir)
    source = Path(frames_dir).resolve()
    if dest == source or (dest.exists() and any(dest.iterdir())):
        raise ValueError("Choose a separate empty output directory for the closed loop")
    frames = []
    for path in sorted(source.iterdir()):
        if path.is_file() and path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}:
            with Image.open(path) as image:
                frames.append(np.array(image.convert("RGB")))
    loop, report = make_seamless_loop_frames(frames, fps, crossfade_frames, min_loop_sec)
    for i, frame in enumerate(loop, 1):
        atomic_save_image(Image.fromarray(frame), dest / f"{i:05d}.png", format="PNG")
    return dict(out_dir=str(dest), **report)


def build_contact_sheet_12(frames, fps, out_jpg, cols=4, rows=3):
    dest = output_path(out_jpg)
    if not len(frames) or min(fps, rows, cols) <= 0:
        raise ValueError("Positive frame count, fps and grid dimensions required")
    indices = np.linspace(0, len(frames)-1, min(12, len(frames), rows*cols), dtype=int)
    w, h = Image.fromarray(np.asarray(frames[0])).size
    w = min(w, 480)
    h = max(18, round(h * w / frames[0].shape[1]))
    w = max(96, w)
    sheet = Image.new("RGB", (cols*w, rows*h), "#111111")
    draw = ImageDraw.Draw(sheet)
    for i, idx in enumerate(indices):
        x, y = i % cols*w, i // cols*h
        thumb = Image.fromarray(np.asarray(frames[idx]))
        thumb.thumbnail((w, h), Image.Resampling.LANCZOS)
        sheet.paste(thumb, (x, y))
        label = f"#{idx:02} {idx/fps:.2f}s"
        draw.rectangle(draw.textbbox((x+3, y+2), label), fill="black")
        draw.text((x+3, y+2), label, fill="white")
    return atomic_save_image(sheet, dest, format="JPEG", quality=95)


def extract_video_frames_ffmpeg(video_path, max_fps=None):
    media = Path(video_path).resolve()
    fmt = ["-protocol_whitelist", "file", "-f", "mov"] if media.suffix.lower() == ".mp4" else []
    cmd = [resolve_tool("ffmpeg"), "-nostdin", "-v", "error", *fmt, "-i", str(media)]
    if max_fps is not None:
        if max_fps <= 0:
            raise ValueError("Positive max_fps required")
        cmd += ["-vf", f"fps={max_fps}"]
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(cmd + ["-vsync", "0", str(output_path(Path(tmp)/"%09d.png"))], check=True)
        frames = []
        for path in sorted(Path(tmp).glob("*.png")):
            with Image.open(path) as im:
                frames.append(np.array(im.convert("RGB")))
    return frames
