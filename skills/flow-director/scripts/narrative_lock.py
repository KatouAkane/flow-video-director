"""Spatial anchor alignment and QA-bounded match cuts, in normalized screen space."""
import math
from pathlib import Path

import numpy as np
from PIL import Image

if __package__:
    from . import clean_patch, quote_gate
else:
    import clean_patch, quote_gate

TARGET = (.5, .382)


def _luma(frame):
    return np.asarray(frame, dtype=np.float32) @ np.array([.299, .587, .114], dtype=np.float32)


def _sobel(y):
    p = np.pad(y, 1, mode="edge")
    gx = (p[:-2, 2:] - p[:-2, :-2] + 2 * (p[1:-1, 2:] - p[1:-1, :-2])
          + p[2:, 2:] - p[2:, :-2])
    gy = (p[2:, :-2] - p[:-2, :-2] + 2 * (p[2:, 1:-1] - p[:-2, 1:-1])
          + p[2:, 2:] - p[:-2, 2:])
    return gx, gy


def detect_arc_anchor(frame_rgb, roi_norm=(.12, .08, .88, .82)):
    h, w = frame_rgb.shape[:2]
    left, top, right, bottom = roi_norm
    if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
        raise ValueError("Invalid anchor ROI")
    x, y = int(left*w), int(top*h)
    roi = frame_rgb[y:math.ceil(bottom*h), x:math.ceil(right*w)]
    strength = np.hypot(*_sobel(_luma(roi)))
    if not strength.size or strength.max() < 1e-3:
        return TARGET
    rows, cols = np.nonzero((strength > 0) & (strength >= np.quantile(strength, .90)))
    u, v = (cols+x+.5)/w, (rows+y+.5)/h
    weights = strength[rows, cols] * np.exp(-((u-.5)**2 + (v-.45)**2) / (2*.3**2))
    return tuple(float(np.clip(np.average(a, weights=weights), .05, .95)) for a in (u, v))


def compute_arc_lock_transform(source_anchor_norm, target_anchor_norm=TARGET,
                               max_zoom=1.14, width=1280, height=720):
    source = source_anchor_norm[:2]
    if (len(source) != 2 or len(target_anchor_norm) != 2 or not 1 <= max_zoom <= 1.18
            or min(width, height) <= 0 or any(not 0 <= a <= 1 for a in (*source, *target_anchor_norm))):
        raise ValueError("Invalid anchor or overscan")
    # For each axis 0 <= s*z - t <= z - 1. Both margins must fit.
    zoom = 1.
    for s, t in zip(source, target_anchor_norm):
        if s < t:
            zoom = max(zoom, t/s if s else max_zoom)
        elif s > t:
            zoom = max(zoom, (1-t)/(1-s) if s < 1 else max_zoom)
    zoom = min(zoom, max_zoom)
    scaled, crop, residual, offset = [], [], [], []
    for s, t, size in zip(source, target_anchor_norm, (width, height)):
        full = round(size * zoom)
        delta = round(s*full) - round(t*size)
        origin = min(full-size, max(0, delta))
        scaled.append(full)
        crop.append(origin)
        residual.append((delta-origin)/size)
        offset.append((full-size-2*origin)/size)
    return dict(source_anchor_norm=list(source), target_anchor_norm=list(target_anchor_norm),
                zoom=zoom, scaled_w=scaled[0], scaled_h=scaled[1],
                crop_w=width, crop_h=height, crop_x=crop[0], crop_y=crop[1],
                residual_norm=math.hypot(*residual), residual_xy=residual,
                jianying_scale=zoom, jianying_transform_xy=[offset[0], -offset[1]])


def _features(frames, target, radius, outgoing):
    h, w = frames[0].shape[:2]
    y, x = np.ogrid[:h, :w]
    mask = ((x+.5)/w-target[0])**2 + ((y+.5)/h-target[1])**2 <= radius**2
    if not mask.any():
        raise ValueError("Empty match ROI")
    edges, energy = [], []
    previous = None
    for frame in frames:
        grey = _luma(frame)
        vector = np.concatenate([component[mask] for component in _sobel(grey)])
        edges.append(vector / max(float(np.linalg.norm(vector)), 1e-8))
        pixels = grey[mask]
        if previous is not None:
            energy.append(float(np.abs(pixels-previous).mean()))
        previous = pixels
    if outgoing:
        energy.insert(0, energy[0] if energy else 0.)
    else:
        energy.append(energy[-1] if energy else 0.)
    return np.stack(edges), np.array(energy)


def _scores(out_frames, in_frames, target, radius, weight):
    if not len(out_frames) or not len(in_frames) or not 0 <= weight <= 1 or radius <= 0:
        raise ValueError("Invalid match window")
    a, e = _features(out_frames, target, radius, True)
    b, f = _features(in_frames, target, radius, False)
    contour = np.clip(a @ b.T, -1, 1)
    motion = 1 / (1 + np.abs(e[:, None] - f))
    return weight*contour + (1-weight)*motion, contour, motion


def score_match_cut_pair(out_tail_frames, in_head_frames, target_anchor_norm=TARGET,
                         radius_norm=.22, match_cut_weight=.6):
    scores, contour, motion = _scores(out_tail_frames, in_head_frames, target_anchor_norm,
                                      radius_norm, match_cut_weight)
    i, j = np.unravel_index(scores[::-1].argmax(), scores.shape)
    i, j = len(scores)-1-int(i), int(j)
    return dict(out_index=i, in_index=j, score=float(scores[i, j]),
                edge_similarity=float(contour[i, j]), motion_continuity=float(motion[i, j]))


def optimize_narrative_cut_points(clips, frames_by_shot, fps=24., max_shift_sec=.18,
                                  target_anchor_norm=TARGET, match_cut_weight=.6):
    """Refine beat-snapped clips in place. A callable can decode just the requested handles."""
    if not math.isfinite(fps) or fps <= 0 or not math.isfinite(max_shift_sec) or max_shift_sec < 0:
        raise ValueError("Invalid cut search interval")
    span = math.floor(max_shift_sec * fps)

    def read(clip, first, stop):
        if callable(frames_by_shot):
            return frames_by_shot(clip, first, stop)
        return frames_by_shot[clip["shot_id"]][first:stop]

    for a, b in zip(clips, clips[1:]):
        if not span:
            break
        # Both the cut on the timeline and the incoming source handle may move.
        # Keep the next timeline boundary fixed, so shifts cannot accumulate.
        start = a["source_start_sec"]
        end = start + a["duration_sec"]
        head = b["source_start_sec"]
        stop = head + b["duration_sec"]
        a_max = a.get("trim_end_sec", end)
        b_max = b.get("trim_end_sec", stop)
        first = max(math.ceil(start*fps-1e-4), round(end*fps)-span-2)
        last = min(math.floor(a_max*fps+1e-4), round(end*fps)+span)
        base = max(math.ceil(b.get("trim_start_sec", head)*fps-1e-4), round(head*fps)-span)
        upper = min(math.floor(b_max*fps+1e-4), round(head*fps)+span+2)
        if last <= first or upper <= base:
            continue
        tail, incoming = read(a, first, last), read(b, base, upper)
        if not len(tail) or not len(incoming):
            continue
        scores, _, _ = _scores(tail, incoming, target_anchor_norm,
                                b.get("radius_norm", .22), match_cut_weight)
        best = None
        for i, row in enumerate(scores):
            cut = round((first+i+1)/fps, 6)
            shift = round(cut-end, 6)
            remaining = round(b["duration_sec"]-shift, 6)
            if (abs(shift) > max_shift_sec or cut > a_max or cut <= start or remaining <= 0):
                continue
            for j, score in enumerate(row):
                entry = round((base+j)/fps, 6)
                if (entry < b.get("trim_start_sec", head) or abs(entry-head) > max_shift_sec+1e-8
                        or round(entry+remaining, 6) > b_max):
                    continue
                rank = (round(float(score), 6), -abs(shift), -abs(entry-head))
                if best is None or rank > best[0]:
                    best = rank, cut, shift, entry, remaining
        if best:
            rank, cut, shift, entry, remaining = best
            a.update(duration_sec=round(cut-start, 6), source_end_sec=cut)
            b.update(start_sec=round(b["start_sec"]+shift, 6), source_start_sec=entry,
                     duration_sec=remaining, source_end_sec=round(entry+remaining, 6), match_score=rank[0])
    return clips


def extract_clean_relay_tail(video_or_frames, out_png: Path, *, fps=24., qa_frames_report=None,
                             clean_base_image=None, watermark_box_norm=None):
    if __package__:
        from .frame_qa import extract_video_frames_ffmpeg
    else:
        from frame_qa import extract_video_frames_ffmpeg
    if not math.isfinite(fps) or fps <= 0:
        raise ValueError("Invalid fps")
    frames = (extract_video_frames_ffmpeg(video_or_frames, fps)
              if isinstance(video_or_frames, (str, Path)) else video_or_frames)
    report = qa_frames_report or {}
    start = max(report.get("best_start_frame", 0), math.ceil(report.get("trim_start_sec", 0)*fps-1e-4))
    end = report.get("best_end_frame", len(frames)-1)
    if "trim_end_sec" in report:
        end = min(end, math.ceil(report["trim_end_sec"]*fps-1e-4)-1)
    end = min(end, len(frames)-1)
    if not 0 <= start <= end:
        raise ValueError("No frames in QA window")
    frame = frames[end]
    if clean_base_image is not None and watermark_box_norm is not None:
        with Image.open(clean_base_image) as image:
            frame = clean_patch.apply_clean_base_patch(frame, np.array(image.convert("RGB")), watermark_box_norm)
    return quote_gate.atomic_save_image(Image.fromarray(frame), out_png, format="PNG")
