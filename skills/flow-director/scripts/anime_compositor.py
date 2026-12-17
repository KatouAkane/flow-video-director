"""Offline 24 fps cel photography, consuming the closed Bunko and MuseWish v1 wires.

The owner-facing host supplies bounded immutable bytes captured from its approved
project. A wire path is only a key in that snapshot; it is never passed to the OS.
This module does not grant project scope or write finished media to a project.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
from io import BytesIO
from math import ceil, cos, floor, pi, sin
import json
from pathlib import Path, PureWindowsPath
import re
from struct import unpack_from
import subprocess
from tempfile import TemporaryDirectory
from threading import Timer
from unicodedata import normalize

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, UnidentifiedImageError

from .comp_render_driver import Mp4Blob, _mp4_boxes
from .fast_assembler import resolve_tool
from .pv_project_assets import PvInputError, read_json_bytes

FPS = 24
MAX_FRAMES = 576  # one 24 s offline shot; episode assembly streams individual shots
MAX_PIXEL_COUNT = 960 * 720 * 800
MAX_MP4 = 32 * 1024**2
MAX_PNG = 8 * 1024**2
MAX_AUDIO = 8 * 1024**2
OUTPUT_DEFAULT = (1280, 720)
TIME_SCALE = 24_000
EYES = ("open", "half", "closed")
MOUTHS = ("closed", "half_a_e", "open_a_o")
_IDENTIFIER = re.compile(r"[\w-]{1,64}")
_COMPONENT = re.compile(r"[\w.-]{1,96}")
_HEX6 = re.compile(r"#[a-fA-F0-9]{6}")
_DEVICE = re.compile(r"(?i:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])")
_MODES = ("skin", "hair", "uniform")
_TONES = {"base_hex", "shadow_1_hex", "highlight_hex"}


def _closed(obj, keys, error):
    if type(obj) is not dict or obj.keys() != set(keys):
        raise PvInputError(error)
    return obj


def _wire(data, limit, keys, error):
    return _closed(read_json_bytes(data, limit, error), keys, error)


def _real(value, lo, hi):
    return type(value) in (int, float) and lo <= value <= hi


def _size(size, *, max_edge=1920, output=False):
    if (type(size) not in (tuple, list) or len(size) != 2
            or any(type(n) is not int or not 16 <= n <= max_edge for n in size)
            or size[0] * size[1] > 1920 * 1080 or (output and any(n % 2 for n in size))):
        raise PvInputError("anime_invalid_canvas")
    return tuple(size)


def _rect(box, size):
    if (type(box) is not list or len(box) != 4 or any(type(v) is not int for v in box)
            or not 0 <= box[0] < box[2] <= size[0] or not 0 <= box[1] < box[3] <= size[1]):
        raise PvInputError("anime_invalid_roi")
    return tuple(box)


def _reference(value, ext):
    if (type(value) is not str or len(value) > 230 or value != normalize("NFC", value)
            or not value.endswith(ext)):
        raise PvInputError("anime_invalid_reference")
    pieces = value.split("/")
    if any(not _COMPONENT.fullmatch(p) or p[0] == "." or p[-1] == "."
           or _DEVICE.fullmatch(p.split(".")[0]) or PureWindowsPath(p).drive for p in pieces):
        raise PvInputError("anime_invalid_reference")
    return value


def _captured(captures, references):
    """Copy only relevant path keys, prohibiting ambiguous case-folded aliases."""
    if type(captures) is not dict or len(captures) > 64 or len(references) > 28:
        raise PvInputError("anime_invalid_snapshot")
    if len({x.casefold() for x in references}) != len(references):
        raise PvInputError("anime_ambiguous_reference")
    out, total = {}, 0
    for key in references:
        data = captures.get(key)
        limit = MAX_PNG if key.endswith(".png") else MAX_AUDIO if key.endswith(".wav") else 256 * 1024
        if type(data) is not bytes or not 0 < len(data) <= limit:
            raise PvInputError("anime_missing_or_large_capture")
        total += len(data)
        if total > 45 * 1024**2:
            raise PvInputError("anime_snapshot_over_budget")
        out[key] = data
    return out


def _png(data, allowed=None):
    if type(data) is not bytes or not 0 < len(data) <= MAX_PNG:
        raise PvInputError("anime_invalid_png")
    try:
        with Image.open(BytesIO(data), formats=("PNG",)) as image:
            size = image.size
            if (any(not 1 <= n <= 1920 for n in size) or size[0] * size[1] > 1920 * 1080
                    or getattr(image, "n_frames", 1) != 1 or (allowed is not None and size not in allowed)):
                raise PvInputError("anime_invalid_png_size")
            if image.info.get("icc_profile") or (image.info.get("gamma") is not None and "srgb" not in image.info):
                raise PvInputError("anime_requires_standard_srgb_png")
            pixels = np.array(image.convert("RGBA"))
    except (OSError, SyntaxError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise PvInputError("anime_invalid_png") from exc
    # No ghost RGB can bleed from invisible samples through transforms or blur.
    pixels[pixels[..., 3] <= 2] = 0
    return Image.fromarray(pixels)


def _layer(data, size, box):
    x, y, x2, y2 = box
    roi_size = (x2 - x, y2 - y)
    im = _png(data, allowed=(size, roi_size))
    if im.size == roi_size:
        return im
    bounds = im.getchannel("A").getbbox()
    if bounds and (bounds[0] < x or bounds[1] < y or bounds[2] > x2 or bounds[3] > y2):
        raise PvInputError("anime_puppet_outside_roi")
    return im.crop(box)


def _puppet(data):
    doc = _wire(data, 16 * 1024, ("schema_version", "character_id", "canvas_size", "height_cm",
                "head_pivot_xy", "eye_roi", "mouth_roi", "body_base_rgba", "eye_layers", "mouth_layers"),
                "anime_invalid_puppet")
    who = doc["character_id"]
    if (doc["schema_version"] != "1.0" or type(who) is not str or not _IDENTIFIER.fullmatch(who)
            or not _real(doc["height_cm"], 5, 500)):
        raise PvInputError("anime_invalid_puppet")
    size = _size(doc["canvas_size"])
    pivot = doc["head_pivot_xy"]
    if (type(pivot) is not list or len(pivot) != 2
            or any(not _real(v, 0, n - 1) for v, n in zip(pivot, size, strict=True))):
        raise PvInputError("anime_invalid_head_pivot")
    eye, mouth = _rect(doc["eye_roi"], size), _rect(doc["mouth_roi"], size)
    if min(eye[2], mouth[2]) > max(eye[0], mouth[0]) and min(eye[3], mouth[3]) > max(eye[1], mouth[1]):
        raise PvInputError("anime_overlapping_face_roi")
    body = _reference(doc["body_base_rgba"], ".png")
    el = _closed(doc["eye_layers"], EYES, "anime_invalid_eye_variants")
    ml = _closed(doc["mouth_layers"], MOUTHS, "anime_invalid_mouth_variants")
    return (who, size, tuple(pivot), eye, mouth, body,
            tuple(_reference(el[n], ".png") for n in EYES), tuple(_reference(ml[n], ".png") for n in MOUTHS))


def _dialogue(data):
    doc = _wire(data, 192 * 1024, ("schema_version", "fps", "mixed_master_wav", "integrated_lufs",
                "true_peak_dbtp", "tracks", "subtitles_ass", "subtitles_vtt"), "anime_invalid_dialogue")
    if (doc["schema_version"] != "1.0" or type(doc["fps"]) is not int or doc["fps"] != FPS
            or not _real(doc["integrated_lufs"], -100, 10) or not _real(doc["true_peak_dbtp"], -100, 10)):
        raise PvInputError("anime_invalid_dialogue")
    tracks = doc["tracks"]
    if type(tracks) is not dict or not 1 <= len(tracks) <= 16:
        raise PvInputError("anime_invalid_tracks")
    states = {}
    for who, track in tracks.items():
        if not _IDENTIFIER.fullmatch(who):
            raise PvInputError("anime_invalid_speaker")
        seq = _closed(track, ("mouth_track_24fps",), "anime_invalid_track")["mouth_track_24fps"]
        if type(seq) is not list or not 1 <= len(seq) <= MAX_FRAMES or any(state not in MOUTHS for state in seq):
            raise PvInputError("anime_invalid_mouth_state")
        states[who] = tuple(seq)
    return (states, _reference(doc["mixed_master_wav"], ".wav"),
            _reference(doc["subtitles_ass"], ".ass"), _reference(doc["subtitles_vtt"], ".vtt"))


def _style(data):
    """A v1 palette is a photography guide, not an implicit actor recolor."""
    doc = _wire(data, 16 * 1024, ("schema_version", "profile_id", "paper_grain", "wet_rim",
                "swatches", "iro_toresu_line_hex", "line_width_px", "max_quantized_delta_e2000"),
                "anime_invalid_cel_style")
    if (doc["schema_version"] != "1.0" or type(doc["profile_id"]) is not str or not doc["profile_id"].strip()
            or len(doc["profile_id"]) > 128 or doc["paper_grain"] is not False or doc["wet_rim"] is not False
            or not _real(doc["line_width_px"], 0, 64) or doc["line_width_px"] == 0
            or not _real(doc["max_quantized_delta_e2000"], 0, 3.5) or doc["max_quantized_delta_e2000"] == 0):
        raise PvInputError("anime_invalid_cel_style")
    swatches = _closed(doc["swatches"], _MODES, "anime_invalid_cel_style")
    colors = [doc["iro_toresu_line_hex"]]
    for swatch in swatches.values():
        colors.extend(_closed(swatch, _TONES, "anime_invalid_cel_style").values())
    if any(type(c) is not str or _HEX6.fullmatch(c) is None for c in colors):
        raise PvInputError("anime_invalid_cel_color")
    return tuple(bytes.fromhex(colors[0][1:]))


def _audio(raw, *, expected_bits=None):
    # Process bounded canonical PCM only. Names/chunk metadata never reach FFmpeg.
    # A frozen producer may also require one exact bit depth without changing
    # the depths the existing generic compositor can consume.
    if not 44 < len(raw) <= MAX_AUDIO:
        raise PvInputError("anime_invalid_pcm")
    lead = unpack_from("<4sI4s4sIHHIIHH4sI", raw)
    riff, size, wave, fmt, fmtlen, tag, channels, rate, avg, stride, bits, data, span = lead
    if ((riff, wave, fmt, fmtlen, tag, data) != (b"RIFF", b"WAVE", b"fmt ", 16, 1, b"data")
            or size != len(raw) - 8 or span != len(raw) - 44 or channels not in (1, 2)
            or bits not in (16, 24, 32) or (expected_bits is not None and bits != expected_bits)
            or not (16_000 <= rate <= 48_000) or stride != channels * (bits // 8) or avg != rate * stride or span % stride):
        raise PvInputError("anime_invalid_pcm")
    samples = span // stride
    count = (samples * FPS + rate - 1) // rate
    if not 1 <= count <= MAX_FRAMES:
        raise PvInputError("anime_duration_out_of_range")
    return rate, channels, count, samples


@dataclass(frozen=True, slots=True)
class CameraMove:
    pan_from: tuple[float, float] = (0., 0.)
    pan_to: tuple[float, float] = (0., 0.)
    bokeh_radius: int = 4
    foreground_bokeh: int = 3
    sunset_strength: float = .16
    wrap_strength: float = .32


@dataclass(frozen=True, slots=True)
class ActorPlacement:
    offset_xy: tuple[float, float] = (0., 0.)
    scale: float = 1.
    parallax: float = .75


@dataclass(frozen=True, slots=True)
class CornerPin:
    """Positions are TL, TR, BR, BL on the background's source pixel canvas."""
    quad_xy: tuple[tuple[float, float], ...]
    text: str
    font_bytes: bytes | None = field(default=None, repr=False)
    source_size: tuple[int, int] | None = None


def pin_from_stage(screen_quads: bytes, surface_id: str, text: str, *, font_bytes=None):
    err = "anime_invalid_stage_quads"
    doc = _wire(screen_quads, 32 * 1024, ("schema_version", "canvas_size", "quads"), err)
    size = _size(doc["canvas_size"])
    rows = doc["quads"]
    if (doc["schema_version"] != "1.0" or type(surface_id) is not str
            or not _IDENTIFIER.fullmatch(surface_id) or type(rows) is not list or not 1 <= len(rows) <= 32):
        raise PvInputError(err)
    matches = []
    seen = set()
    for row in rows:
        _closed(row, ("id", "points_xy"), err)
        name = row["id"]
        if type(name) is not str or not _IDENTIFIER.fullmatch(name) or name in seen:
            raise PvInputError(err)
        seen.add(name)
        pts = _quad(row["points_xy"], size)
        if name == surface_id:
            matches.append(pts)
    if len(matches) != 1:
        raise PvInputError("anime_stage_surface_missing")
    return size, CornerPin(matches[0], text, font_bytes, size)


def _xy(point, xbounds, ybounds, error):
    if (type(point) not in (list, tuple) or len(point) != 2
            or not _real(point[0], *xbounds) or not _real(point[1], *ybounds)):
        raise PvInputError(error)
    return tuple(map(float, point))


def _quad(points, size):
    err = "anime_invalid_pin_quad"
    if type(points) not in (list, tuple) or len(points) != 4:
        raise PvInputError(err)
    pts = tuple(_xy(p, (0, size[0]), (0, size[1]), err) for p in points)
    for i in range(4):
        ax, ay = pts[i]
        bx, by = pts[(i + 1) % 4]
        cx, cy = pts[(i + 2) % 4]
        # Strictly convex i.e. no folded surface, no horizon through sticker.
        if (bx - ax) * (cy - by) - (by - ay) * (cx - bx) <= 8:
            raise PvInputError(err)
    return pts


def _canvas_fit(source, size, limit):
    w, h = size
    sw, sh = source
    overscan = 1 if max(limit) > 0 else 0
    scale = max((w + 2 * (limit[0] + overscan)) / sw, (h + 2 * (limit[1] + overscan)) / sh)
    return scale, ((w - sw * scale) / 2, (h - sh * scale) / 2)


def _disk_blur(image, radius):
    if radius == 0:
        return image
    rgba = np.asarray(image.convert("RGBa"))
    h, w = rgba.shape[:2]
    pad = np.pad(rgba, ((radius, radius), (radius, radius), (0, 0)), mode="edge")
    out = np.zeros_like(rgba, dtype=np.uint32)
    n = 0
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            if dx*dx + dy*dy <= radius*radius:
                out += pad[radius+dy:radius+dy+h, radius+dx:radius+dx+w]
                n += 1
    return Image.frombytes("RGBa", (w, h), ((out + n // 2) // n).astype(np.uint8).tobytes()).convert("RGBA")


def _sunset(image, strength):
    # A broad warm screen field, baked into the distant plate before the sticker.
    if strength == 0:
        return image
    h, w = image.height, image.width
    y, x = np.ogrid[:h, :w]
    field = strength * np.exp(-((x / w - .18)**2 / .14 + (y / h - .15)**2 / .09))
    rgb = np.asarray(image.convert("RGB"), dtype=np.float32)
    gain = field[..., None] * np.array((1., .51, .21))
    return Image.fromarray(np.rint(rgb + (255 - rgb) * gain).astype(np.uint8)).convert("RGBA")


def _plate(image, size, fit, pan):
    scale, origin = fit
    tx, ty = origin[0] + pan[0], origin[1] + pan[1]
    return image.transform(size, Image.Transform.AFFINE, (1/scale, 0, -tx/scale, 0, 1/scale, -ty/scale),
                           resample=Image.Resampling.BICUBIC)


def _vector_sticker(pin, ink, aspect):
    err = "anime_invalid_pin_text"
    phrase = pin.text
    if (type(phrase) is not str or not 1 <= len(phrase) <= 120 or not phrase.strip()
            or any(not c.isprintable() for c in phrase) or type(pin.font_bytes) not in (type(None), bytes)
            or (pin.font_bytes is not None and not 1 <= len(pin.font_bytes) <= 4 * 1024**2)
            or (pin.font_bytes is None and not phrase.isascii())):
        raise PvInputError(err)
    iw = int(max(300, min(2048, 540 * aspect)))
    ih = int(min(880, max(160, iw / aspect)))
    panel = Image.new("RGBA", (iw, ih), (0, 0, 0, 0))
    draw = ImageDraw.Draw(panel)
    pad = max(8, min(iw, ih) // 22)
    outline = (*ink, 255)
    # A dark neutral field keeps the text readable regardless of plate color.
    draw.rounded_rectangle((1, 1, iw - 2, ih - 2), radius=pad * 2, fill=(22, 37, 36, 250),
                           outline=outline, width=max(3, pad // 3))

    def font_at(n):
        try:
            if pin.font_bytes is not None:
                return ImageFont.truetype(BytesIO(pin.font_bytes), size=n)
            return ImageFont.load_default(size=n)  # bundled Aileron vector outlines
        except (OSError, ValueError, TypeError) as exc:
            raise PvInputError("anime_pin_font_unavailable") from exc

    lo, hi, font = 6, ih, None
    while lo <= hi:
        n = (lo + hi) // 2
        f = font_at(n)
        x1, y1, x2, y2 = draw.textbbox((0, 0), phrase, font=f, stroke_width=1)
        if x2 - x1 <= iw - pad * 4 and y2 - y1 <= ih - pad * 4:
            font = f
            lo = n + 1
        else:
            hi = n - 1
    if font is None:
        raise PvInputError("anime_pin_text_overflow")
    x1, y1, x2, y2 = draw.textbbox((0, 0), phrase, font=font, stroke_width=1)
    draw.text(((iw - x2 - x1)//2, (ih - y2 - y1)//2), phrase, font=font,
              fill=(245, 243, 216, 255), stroke_width=1, stroke_fill=(245, 243, 216, 255))
    return panel


def _inverse_map(quad, texture_size):
    """Solve target -> texture with points local to the projected patch."""
    sw, sh = texture_size
    dst = ((0., 0.), (sw, 0.), (sw, sh), (0., sh))
    equations, result = [], []
    for (x, y), (u, v) in zip(quad, dst, strict=True):
        equations.extend(((x, y, 1, 0, 0, 0, -u*x, -u*y), (0, 0, 0, x, y, 1, -v*x, -v*y)))
        result.extend((u, v))
    try:
        vector = np.linalg.solve(np.asarray(equations, dtype=float), np.asarray(result, dtype=float))
    except np.linalg.LinAlgError as exc:
        raise PvInputError("anime_pin_singular") from exc
    denominators = [1 + vector[6]*x + vector[7]*y for x, y in quad]
    if (not np.isfinite(vector).all() or min(map(abs, denominators)) < 1e-5
            or (min(denominators) < 0 < max(denominators))):
        raise PvInputError("anime_pin_horizon")
    return tuple(vector)


def _project_pin(canvas, sticker, quad, fit, pan):
    scale, (tx, ty) = fit
    at = tuple((x*scale + tx + pan[0], y*scale + ty + pan[1]) for x, y in quad)
    # Invert around the first vertex (which cannot be a pole), not a clipped edge.
    ax, ay = at[0]
    local = tuple((x - ax, y - ay) for x, y in at)
    a, b, c, d, e, f, g, h = _inverse_map(local, sticker.size)
    l, t = max(0, floor(min(x for x, _ in at))), max(0, floor(min(y for _, y in at)))
    r, btm = min(canvas.width, ceil(max(x for x, _ in at))), min(canvas.height, ceil(max(y for _, y in at)))
    if r <= l or btm <= t:
        return
    dx, dy = l - ax, t - ay
    z = g*dx + h*dy + 1
    if abs(z) < 1e-5:
        # The bounding-box origin need not lie on the physical sticker. Shift
        # the origin to a safe reference rather than dividing through a pole.
        raise PvInputError("anime_pin_off_canvas_horizon")
    coeff = tuple(n/z for n in (a, b, a*dx+b*dy+c, d, e, d*dx+e*dy+f, g, h))
    patch = sticker.transform((r - l, btm - t), Image.Transform.PERSPECTIVE, coeff,
                              resample=Image.Resampling.BICUBIC)
    # The rectangle around a projective sticker may straddle its vanishing
    # line; clip the projected raster to its authored convex polygon.
    mask = Image.new("L", patch.size, 0)
    ImageDraw.Draw(mask).polygon([(x-l, y-t) for x, y in at], fill=255)
    patch.putalpha(ImageChops.multiply(mask, patch.getchannel("A")))
    canvas.alpha_composite(patch, (l, t))


def _wrap(canvas, posed, strength):
    alpha = posed.getchannel("A")
    bounds = alpha.getbbox()
    if bounds is None:
        return
    l, t, r, b = bounds
    part = posed.crop(bounds)
    if strength:
        alpha = part.getchannel("A")
        padded = Image.new("L", (alpha.width + 8, alpha.height + 8), 0)
        padded.paste(alpha, (4, 4))
        inner = padded.filter(ImageFilter.MinFilter(7)).crop((4, 4, alpha.width + 4, alpha.height + 4))
        rim = ImageChops.subtract(alpha, inner).filter(ImageFilter.GaussianBlur(1.15))
        # Limit tint to the interior of the matte, with a bounded backplate
        # glow that cannot make transparent pixels opaque.
        mix = rim.point([round(v * strength) for v in range(256)])
        ext = (max(0, l-18), max(0, t-18), min(canvas.width, r+18), min(canvas.height, b+18))
        ambient = canvas.crop(ext).convert("RGB").filter(ImageFilter.GaussianBlur(6)).crop(
            (l-ext[0], t-ext[1], r-ext[0], b-ext[1]))
        toned = Image.composite(ambient, part.convert("RGB"), mix).convert("RGBA")
        toned.putalpha(alpha)
        part = toned
    canvas.alpha_composite(part, (l, t))


@dataclass(frozen=True, slots=True)
class Pose:
    character_id: str
    source_frame: int
    eye: str
    mouth: str
    breath: float


@dataclass(slots=True)
class _Actor:
    who: str
    body: Image.Image = field(repr=False)
    pivot: tuple[float, float]
    eye_box: tuple[int, int, int, int]
    mouth_box: tuple[int, int, int, int]
    eyes: tuple[Image.Image, ...] = field(repr=False)
    mouths: tuple[Image.Image, ...] = field(repr=False)
    track: tuple[str, ...] = field(repr=False)
    place: ActorPlacement
    blink: int
    _painted: Image.Image | None = field(default=None, repr=False)
    _tokens: tuple[str, str] | None = None

    def pose(self, ordinal):
        held = ordinal & ~1  # even at 24 fps: causal sample, then one held frame
        cycle = (held - self.blink) % 104
        eye = {0: "half", 2: "closed", 4: "half"}.get(cycle, "open")
        return Pose(self.who, held, eye, self.track[held], sin(2 * pi * held / 84))

    def paint(self, pose, size, pan):
        tokens = (pose.eye, pose.mouth)
        if tokens != self._tokens:
            self._painted = self.body.copy()
            self._painted.alpha_composite(self.eyes[EYES.index(pose.eye)], self.eye_box[:2])
            self._painted.alpha_composite(self.mouths[MOUTHS.index(pose.mouth)], self.mouth_box[:2])
            self._tokens = tokens
        fit, origin = _canvas_fit(self.body.size, size, (0, 0))
        x, y = self.pivot
        scale = fit * self.place.scale * (1 + .003 * pose.breath)
        px, py = self.place.offset_xy
        tx = origin[0] + (fit - scale) * x + px + pan[0] * self.place.parallax
        ty = origin[1] + (fit - scale) * y + py + pan[1] * self.place.parallax - pose.breath * 1.25
        return self._painted.transform(size, Image.Transform.AFFINE,
            (1/scale, 0, -tx/scale, 0, 1/scale, -ty/scale), resample=Image.Resampling.BICUBIC)


@dataclass(slots=True)
class AnimeShot:
    """Prepared pixels plus immutable dialogue clock; a shot instance is serial."""
    size: tuple[int, int]
    frame_count: int
    master_pcm: bytes = field(repr=False)
    sample_rate: int
    channels: int
    samples: int
    camera: CameraMove
    background: Image.Image = field(repr=False)
    foreground: Image.Image | None = field(repr=False)
    bg_fit: tuple
    fg_fit: tuple | None
    actors: tuple[_Actor, ...] = field(repr=False)
    pin: tuple | None = field(repr=False)
    subtitles_ass: bytes = field(repr=False)
    subtitles_vtt: bytes = field(repr=False)

    def _index(self, ordinal):
        if type(ordinal) is not int or not 0 <= ordinal < self.frame_count:
            raise PvInputError("anime_frame_outside_shot")

    def pose(self, ordinal):
        self._index(ordinal)
        return tuple(actor.pose(ordinal) for actor in self.actors)

    def frame(self, ordinal):
        """Return a raw padded-free RGB8 frame, not an encoded image."""
        self._index(ordinal)
        u = ordinal / max(1, self.frame_count - 1)
        # Analytic ease in/out at every video tick; independent of actor exposures.
        mix = (1 - cos(pi * u)) / 2
        pan = tuple(a + (b - a) * mix for a, b in zip(self.camera.pan_from, self.camera.pan_to, strict=True))
        bg_pan = tuple(v * .38 for v in pan)
        image = _plate(self.background, self.size, self.bg_fit, bg_pan)
        if self.pin is not None:
            sticker, quad = self.pin
            _project_pin(image, sticker, quad, self.bg_fit, bg_pan)
        for actor in self.actors:
            _wrap(image, actor.paint(actor.pose(ordinal), self.size, pan), self.camera.wrap_strength)
        if self.foreground is not None:
            image.alpha_composite(_plate(self.foreground, self.size, self.fg_fit, tuple(v*1.2 for v in pan)))
        return image.convert("RGB").tobytes()


def _subtitle(raw, header):
    try:
        doc = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise PvInputError("anime_invalid_subtitle") from exc
    if not doc.startswith(header) or "\0" in doc:
        raise PvInputError("anime_invalid_subtitle")
    return raw


def prepare_shot(puppet_json, dialogue_json: bytes, captures: dict[str, bytes], *,
                 background_png: bytes, foreground_png: bytes | None = None,
                 size: tuple[int, int] = OUTPUT_DEFAULT, camera: CameraMove = CameraMove(),
                 pin: CornerPin | None = None, style_profile: bytes | None = None) -> AnimeShot:
    """Compose one actor from bytes, or up to three (document, ActorPlacement) rows.

    Mouth tracks are 24 fps and must cover the entire mux clock. Actor holds
    sample the earlier (even) video frame; an odd transition is delayed by
    exactly 1/24 s rather than making a half-exposure or truncating the audio.
    Immutable ASS/VTT sidecars are not executed or treated as input filenames.
    """
    size = _size(size, output=True)
    w, h = size
    if (type(camera) is not CameraMove
            or any(type(v) is not int or not 0 <= v <= 8 for v in (camera.bokeh_radius, camera.foreground_bokeh))
            or not _real(camera.sunset_strength, 0, .60) or not _real(camera.wrap_strength, 0, .50)):
        raise PvInputError("anime_invalid_camera")
    pan_a, pan_b = (_xy(p, (-w/4, w/4), (-h/4, h/4), "anime_invalid_pan")
                    for p in (camera.pan_from, camera.pan_to))
    camera = CameraMove(pan_a, pan_b, camera.bokeh_radius, camera.foreground_bokeh,
                        camera.sunset_strength, camera.wrap_strength)
    span = tuple(max(abs(a), abs(b)) for a, b in zip(pan_a, pan_b, strict=True))
    wanted = ((puppet_json, ActorPlacement()),) if type(puppet_json) is bytes else puppet_json
    if type(wanted) is not tuple or not 1 <= len(wanted) <= 3:
        raise PvInputError("anime_invalid_cast")
    parsed = []
    states, wav, ass, vtt = _dialogue(dialogue_json)
    keys, cast = {wav, ass, vtt}, set()
    for row in wanted:
        if type(row) is not tuple or len(row) != 2 or type(row[1]) is not ActorPlacement:
            raise PvInputError("anime_invalid_placement")
        doc, placement = row
        role = _puppet(doc)
        who, _, _, _, _, body, eyes, mouths = role
        if who in cast or who not in states or not _real(placement.scale, .25, 2.5) or not _real(placement.parallax, 0, 2):
            raise PvInputError("anime_invalid_cast")
        offset = _xy(placement.offset_xy, (-w, w), (-h, h), "anime_invalid_placement")
        parsed.append((role, ActorPlacement(offset, placement.scale, placement.parallax)))
        keys.update((body, *eyes, *mouths))
        cast.add(who)
    bound = _captured(captures, keys)
    rate, channels, count, samples = _audio(bound[wav])
    if any(len(seq) != count for seq in states.values()) or w * h * count > MAX_PIXEL_COUNT:
        raise PvInputError("anime_clock_or_raster_budget")
    if sum(role[1][0] * role[1][1] for role, _ in parsed) > 3 * 1280 * 720:
        raise PvInputError("anime_cast_raster_budget")
    actors = []
    for (who, canvas, pivot, eye_box, mouth_box, body, eyes, mouths), place in parsed:
        actors.append(_Actor(who, _png(bound[body], (canvas,)), pivot, eye_box, mouth_box,
                             tuple(_layer(bound[p], canvas, eye_box) for p in eyes),
                             tuple(_layer(bound[p], canvas, mouth_box) for p in mouths),
                             states[who], place, 20 + 2*(sha256(who.encode("utf-8")).digest()[0] % 12)))
    background = _png(background_png)
    if background.getchannel("A").getextrema() != (255, 255):
        raise PvInputError("anime_background_must_be_opaque")
    bg_fit = _canvas_fit(background.size, size, tuple(v*.38 for v in span))
    foreground, fg_fit = None, None
    if foreground_png is not None:
        foreground = _disk_blur(_png(foreground_png), camera.foreground_bokeh)
        fg_fit = _canvas_fit(foreground.size, size, tuple(v*1.2 for v in span))
    artwork = None
    ink = _style(style_profile) if style_profile is not None else (105, 157, 127)
    if pin is not None:
        if type(pin) is not CornerPin:
            raise PvInputError("anime_invalid_pin")
        if pin.source_size is not None and pin.source_size != background.size:
            raise PvInputError("anime_pin_canvas_mismatch")
        quad = _quad(pin.quad_xy, background.size)
        x0, y0 = quad[0]
        x1, y1 = quad[1]
        x3, y3 = quad[3]
        aspect = max(.2, min(8., ((x1-x0)**2 + (y1-y0)**2)**.5 / ((x3-x0)**2 + (y3-y0)**2)**.5))
        artwork = (_vector_sticker(pin, ink, aspect), quad)
    return AnimeShot(size, count, bound[wav], rate, channels, samples, camera,
                     _sunset(_disk_blur(background, camera.bokeh_radius), camera.sunset_strength),
                     foreground, bg_fit, fg_fit, tuple(actors), artwork,
                     _subtitle(bound[ass], "[Script Info]"), _subtitle(bound[vtt], "WEBVTT"))


def _verify(out, shot):
    run = subprocess.run([
        resolve_tool("ffprobe"), "-v", "error", "-protocol_whitelist", "file", "-f", "mov",
        "-show_streams", "-show_frames", "-show_entries",
        "stream=codec_type,codec_name,width,height,pix_fmt,time_base,duration_ts,sample_rate,channels:frame=media_type,pts",
        "-of", "json", "anime.mp4",
    ], cwd=out, stdin=subprocess.DEVNULL, capture_output=True, timeout=40, check=True)
    if run.stderr or len(run.stdout) > 1024**2:
        raise PvInputError("anime_probe_failed")
    try:
        probe = json.loads(run.stdout)
        video, audio = probe["streams"]
        picture = [f["pts"] for f in probe["frames"] if f["media_type"] == "video"]
        sound = [f["pts"] for f in probe["frames"] if f["media_type"] == "audio"]
        expected = round(shot.samples * 48_000 / shot.sample_rate)
        if ((video["codec_type"], video["codec_name"], video["width"], video["height"], video["pix_fmt"],
             video["time_base"], video["duration_ts"]) !=
                ("video", "h264", *shot.size, "yuv420p", f"1/{TIME_SCALE}", shot.frame_count * 1000)
                or picture != [i * 1000 for i in range(shot.frame_count)]
                or (audio["codec_type"], audio["codec_name"], audio["channels"], audio["sample_rate"],
                    audio["time_base"]) != ("audio", "aac", shot.channels, "48000", "1/48000")
                or abs(audio["duration_ts"] - expected) > 1024 or not sound or sound[0] != 0
                or not expected - 1024 <= sound[-1] <= expected
                or any(b - a != 1024 for a, b in zip(sound, sound[1:]))):
            raise PvInputError("anime_probe_mismatch")
    except (TypeError, ValueError, KeyError, IndexError) as exc:
        raise PvInputError("anime_probe_mismatch") from exc


def render_anime(shot: AnimeShot) -> Mp4Blob:
    """H.264 + AAC software render, RGB image pipe and only private scratch paths."""
    if type(shot) is not AnimeShot:
        raise PvInputError("anime_prepare_required")
    w, h = shot.size
    if (_size(shot.size, output=True) != shot.size
            or _audio(shot.master_pcm) != (shot.sample_rate, shot.channels, shot.frame_count, shot.samples)):
        raise PvInputError("anime_shot_clock_changed")
    try:
        with TemporaryDirectory(prefix="flow_anime_") as temp:
            root = Path(temp)
            (root / "master.wav").write_bytes(shot.master_pcm)
            command = [resolve_tool("ffmpeg"), "-hide_banner", "-nostdin", "-v", "error", "-xerror",
                       "-filter_threads", "1", "-protocol_whitelist", "pipe", "-f", "rawvideo",
                       "-pixel_format", "rgb24", "-video_size", f"{w}x{h}", "-framerate", "24", "-i", "pipe:0",
                       "-protocol_whitelist", "file", "-f", "wav", "-i", "master.wav", "-map", "0:v:0",
                       "-map", "1:a:0", "-map_metadata", "-1", "-map_chapters", "-1", "-sn", "-dn",
                       "-vf", "scale=flags=accurate_rnd+bitexact,format=yuv420p", "-fps_mode", "passthrough",
                       "-threads:v", "1", "-c:v", "libx264",
                       "-x264-params", "threads=1:lookahead-threads=1:sliced-threads=0", "-bf", "0",
                       "-preset", "veryfast", "-crf", "17", "-maxrate", "8M", "-bufsize", "8M",
                       "-video_track_timescale", str(TIME_SCALE), "-flags:v", "+bitexact", "-c:a", "aac",
                       "-ar", "48000", "-b:a", "128k", "-flags:a", "+bitexact", "-fflags", "+bitexact",
                       "-movflags", "+faststart", "-fs", str(MAX_MP4), "-f", "mp4", "anime.mp4"]
            digest = sha256()
            with subprocess.Popen(command, cwd=root, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, shell=False) as proc:
                def timeout():
                    try:
                        proc.kill()
                    except OSError:
                        pass

                timer = Timer(180, timeout)
                timer.start()
                try:
                    for i in range(shot.frame_count):
                        raw = shot.frame(i)
                        if len(raw) != w*h*3 or proc.stdin.write(raw) != len(raw):
                            raise PvInputError("anime_short_frame_write")
                        digest.update(raw)
                    proc.stdin.close()
                    if proc.wait(timeout=180):
                        raise PvInputError("anime_encoder_failed")
                finally:
                    timer.cancel()
                    timer.join()
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=5)
            with (root / "anime.mp4").open("rb") as stream:
                data = stream.read(MAX_MP4 + 1)
            if not 0 < len(data) < MAX_MP4 or not _mp4_boxes(data):
                raise PvInputError("anime_invalid_mp4")
            _verify(root, shot)
    except (OSError, subprocess.SubprocessError) as exc:
        raise PvInputError("anime_media_failed") from exc
    return Mp4Blob(data, w, h, FPS, shot.frame_count, digest.hexdigest(), sha256(data).hexdigest())
