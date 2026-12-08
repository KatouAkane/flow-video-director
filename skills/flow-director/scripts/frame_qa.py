"""Deterministic matte, motion and loop checks."""
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

if __package__:
    from .quote_gate import output_path
    from .fast_assembler import resolve_tool
else:
    from quote_gate import output_path
    from fast_assembler import resolve_tool


def audit_cutout_dark_matte(rgba_image_path, out_check_jpg=None, dark_bg_rgb=(17, 17, 17), halo_threshold=0.08):
    src = Path(rgba_image_path)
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
    dest.parent.mkdir(parents=True, exist_ok=True)
    bg.save(dest, format="JPEG", quality=94)
    return dict(passed=ratio <= halo_threshold, halo_ratio=ratio, edge_pixel_count=count,
                edge_luma_mean=float((rgb[edge] @ [0.299, 0.587, 0.114]).mean()) if count else 0.)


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
    dest.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(dest, format="JPEG", quality=95)
    return dest


def extract_video_frames_ffmpeg(video_path, max_fps=None):
    cmd = [resolve_tool("ffmpeg"), "-v", "error", "-i", str(video_path)]
    if max_fps is not None:
        if max_fps <= 0:
            raise ValueError("Positive max_fps required")
        cmd += ["-vf", f"fps={max_fps}"]
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(cmd + ["-vsync", "0", str(Path(tmp)/"%09d.png")], check=True)
        frames = []
        for path in sorted(Path(tmp).glob("*.png")):
            with Image.open(path) as im:
                frames.append(np.array(im.convert("RGB")))
    return frames
