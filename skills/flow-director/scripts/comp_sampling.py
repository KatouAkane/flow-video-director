"""Fixed-frame, in-memory F2 sampling and a small reference RGBA compositor.

The scene must come from comp_scene.parse_scene. This is a CPU reference for
billboards, mattes and blend math, not a production media renderer. Effect
activation is sampled as data; the RGBA oracle does not render FX kernels.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from hashlib import sha256
import math
import struct

from .comp_scene import MAX_ASSETS, MAX_DURATION_MS, MAX_LAYERS, Effect, Matte, Scene, SENSOR_WIDTH_MM

FPS = (24, 30, 50, 60)
MAX_VIEWPORT = 4096
MAX_REFERENCE_PIXELS = 65_536
MAX_PEAKS = 1024


@dataclass(frozen=True, slots=True)
class AudioCues:
    """Already-normalized mono PCM16 little-endian; an empty track is absent."""
    rate: int
    dry_pcm16: bytes = b""
    bgm_pcm16: bytes = b""
    peaks_ms: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class EffectSample:
    effect: Effect
    weight: float
    age_frames: int | None = None


@dataclass(frozen=True, slots=True)
class ProjectedLayer:
    id: str
    asset: str
    center: tuple[float, float]
    scale: tuple[float, float]
    depth: float
    rotation_deg: float
    opacity: float
    blur_px: float
    blend: str
    matte: Matte | None
    draw: bool
    mouth: str | None
    blink: bool
    effects: tuple[EffectSample, ...]


@dataclass(frozen=True, slots=True)
class FrameSample:
    frame: int
    fps: int
    width: int
    height: int
    lens_mm: int
    shake_px: tuple[float, float]
    peak_age_frames: int | None
    audio_window: tuple[int, int] | None
    vocal_rms: float
    vocal_brightness: float
    mouth: str
    layers: tuple[ProjectedLayer, ...]
    adjustments: tuple[EffectSample, ...]


@dataclass(frozen=True, slots=True)
class RgbaSprite:
    width: int
    height: int
    rgba: bytes


def _clamp(x, a, b):
    return min(b, max(a, x))


def cubic_bezier(progress: float, easing: tuple[float, ...]) -> float:
    """Invert Bernstein x in a fixed number of steps; never treat x as t."""
    if (type(progress) not in (float, int) or not 0 <= progress <= 1
            or type(easing) is not tuple or len(easing) != 4
            or any(type(v) not in (float, int) or not lo <= v <= hi
                   for v, (lo, hi) in zip(easing, ((0, 1), (-2, 2), (0, 1), (-2, 2)), strict=True))):
        raise ValueError("Invalid cubic-bezier input")
    if progress in (0, 1):
        return float(progress)
    x1, y1, x2, y2 = easing

    def axis(a, b, t):
        u = 1 - t
        return 3 * u * u * t * a + 3 * u * t * t * b + t * t * t

    lo, hi = 0.0, 1.0
    for _ in range(48):
        mid = (lo + hi) / 2
        if axis(x1, x2, mid) < progress:
            lo = mid
        else:
            hi = mid
    return axis(y1, y2, (lo + hi) / 2)


def _keys(keys, tick, fps):
    index = bisect_right(tuple(key.ms * fps for key in keys), tick)
    if index == 0:
        return keys[0].value
    left = keys[index - 1]
    if index == len(keys) or left.ms * fps == tick or isinstance(left.value, str):
        return left.value
    right = keys[index]
    progress = (tick - left.ms * fps) / ((right.ms - left.ms) * fps)
    t = progress if left.easing is None else cubic_bezier(progress, left.easing)
    if isinstance(left.value, tuple):
        return tuple(a + (b - a) * t for a, b in zip(left.value, right.value, strict=True))
    return left.value + (right.value - left.value) * t


def _sampled(tracks, tick, fps):
    return {track.property: _keys(track.keys, tick, fps) for track in tracks}


def _hash_int(seed, layer_id):
    return int.from_bytes(sha256(f"{seed}:{layer_id}".encode("ascii")).digest()[:8], "big")


def _audio(scene, audio, frame, fps):
    if audio is None:
        return None, 0.0, 0.0, None
    if type(audio) is not AudioCues or type(audio.rate) is not int or not 8000 <= audio.rate <= 96000:
        raise ValueError("Invalid frame audio")
    total = (scene.duration_ms * audio.rate + 999) // 1000
    for pcm in (audio.dry_pcm16, audio.bgm_pcm16):
        if type(pcm) is not bytes or len(pcm) not in (0, total * 2):
            raise ValueError("Invalid mono PCM16 duration")
    peaks = audio.peaks_ms
    if (type(peaks) is not tuple or len(peaks) > MAX_PEAKS
            or any(type(t) is not int or not 0 <= t < scene.duration_ms for t in peaks)
            or any(a >= b for a, b in zip(peaks, peaks[1:]))):
        raise ValueError("Invalid ordered impact times")
    index = bisect_right(peaks, (frame * 1000) // fps)
    age = frame - (peaks[index - 1] * fps + 999) // 1000 if index else None
    start, stop = frame * audio.rate // fps, min((frame + 1) * audio.rate // fps, total)
    if not audio.dry_pcm16:
        return (start, stop), 0.0, 0.0, age
    dry = memoryview(audio.dry_pcm16)[start * 2:stop * 2]
    samples = tuple(v for (v,) in struct.iter_unpack("<h", dry))
    power = sum(v * v for v in samples)
    if not power:
        return (start, stop), 0.0, 0.0, age
    rms = math.sqrt(power / len(samples)) / 32768

    def probe(hz):
        coefficient = 2 * math.cos(2 * math.pi * hz / audio.rate)
        a, b = 0.0, 0.0
        for v in samples:
            a, b = v + coefficient * a - b, a
        return max(0.0, a * a + b * b - coefficient * a * b)

    low, high = probe(180), probe(1800)
    return (start, stop), rms, high / (low + high) if low + high else 0.0, age


def _effects(effects, age):
    samples = []
    for effect in effects:
        params = dict(effect.params)
        lifetime = params.get("duration_frames", params.get("decay_frames"))
        if lifetime is None:
            samples.append(EffectSample(effect, 1.0))
        elif age is not None and age < lifetime:
            samples.append(EffectSample(effect, (lifetime - age) / lifetime, age))
    return tuple(samples)


def _trig(degrees):
    r = math.radians(degrees)
    return math.cos(r), math.sin(r)


def _project(point, origin, angles, focal_px, near, viewport, shake):
    # Angles are (pitch, yaw, roll), with camera looking along negative Z.
    # Apply inverse yaw, inverse pitch, inverse roll to world-minus-camera.
    x, y, z = (a - b for a, b in zip(point, origin, strict=True))
    pitch, yaw, roll = angles
    c, s = _trig(yaw)
    x, z = c * x - s * z, s * x + c * z
    c, s = _trig(pitch)
    y, z = c * y + s * z, -s * y + c * z
    c, s = _trig(roll)
    x, y = c * x + s * y, -s * x + c * y
    if -z <= near:
        return None
    zoom = focal_px / -z
    w, h = viewport
    return (w / 2 + x * zoom + shake[0], h / 2 - y * zoom + shake[1]), zoom, -z


def sample_frame(scene: Scene, frame: int, fps: int, width: int, height: int,
                 audio: AudioCues | None = None) -> FrameSample:
    """Sample one half-open frame by integer time, independent of call order."""
    if (type(scene) is not Scene or type(scene.duration_ms) is not int
            or not 0 < scene.duration_ms <= MAX_DURATION_MS
            or type(fps) is not int or fps not in FPS or type(frame) is not int
            or not 0 <= frame * 1000 < scene.duration_ms * fps
            or any(type(n) is not int or not 1 <= n <= MAX_VIEWPORT for n in (width, height))):
        raise ValueError("Invalid frame, fps or viewport")
    tick = frame * 1000
    window, rms, bright, age = _audio(scene, audio, frame, fps)
    mouth = "closed" if rms < .018 else ("half" if rms < .07 or rms < .14 and bright < .25 else "open")
    camera = scene.camera
    controls = _sampled(camera.tracks, tick, fps)
    origin = controls.get("position", camera.position)
    origin = (_clamp(origin[0], -20000, 20000), _clamp(origin[1], -20000, 20000),
              _clamp(origin[2], 1, 20000))
    angles = controls.get("rotation_deg", camera.rotation_deg)
    shake = (0.0, 0.0)
    for sampled in _effects(camera.effects, age):
        params = dict(sampled.effect.params)
        phase = math.tau * (_hash_int(scene.seed, f"peak:{frame - age}") % 65536) / 65536
        angle = phase + math.tau * params["frequency_hz"] * age / fps
        amp = params["amp_px"] * sampled.weight
        shake = amp * math.cos(angle), amp * math.sin(angle)

    focal_px = camera.focal_mm * width / SENSOR_WIDTH_MM
    asset_kinds = {asset.id: asset.kind for asset in scene.assets}
    result = []
    for layer in scene.comp_layers:
        props = _sampled(layer.tracks, tick, fps)
        point = tuple(_clamp(x, -20000, 20000) for x in props.get("position", layer.position))
        projection = _project(point, origin, angles, focal_px, camera.near_plane, (width, height), shake)
        if projection is None:
            continue
        center, zoom, depth = projection
        sx, sy = props.get("scale", layer.scale)
        active = _effects(layer.effects, age)
        lip = next((s for s in active if s.effect.kind == "lip_sync"), None)
        asset, blink = layer.asset, False
        if lip:
            blink_seed = _hash_int(scene.seed, layer.id)
            period = 2 * fps + blink_seed % fps
            blink = (frame + (blink_seed >> 8) % period) % period < (fps * 8 + 99) // 100
            asset = dict(lip.effect.params)["blink" if blink else mouth]
        result.append(ProjectedLayer(
            layer.id, asset, center, (zoom * _clamp(sx, .01, 32), zoom * _clamp(sy, .01, 32)), depth,
            props.get("rotation_deg", layer.rotation_deg) - angles[2],
            _clamp(props.get("opacity", layer.opacity), 0, 1),
            _clamp(props.get("blur_px", layer.blur_px), 0, 32),
            props.get("blend", layer.blend), layer.matte, asset_kinds[asset] == "rgba",
            mouth if lip else None, blink, active))
    # Far to near for compositing; Python's stable sort keeps authored ties.
    return FrameSample(frame, fps, width, height, camera.focal_mm, shake, age, window, rms, bright, mouth,
                       tuple(sorted(result, key=lambda z: -z.depth)), _effects(scene.adjustments, age))


def _round_ratio(num, den):
    return (num + den // 2) // den


def _blend_channel(back, front, mode):
    if mode == "normal":
        return front
    if mode == "add":
        return min(255, back + front)
    if mode == "screen":
        return 255 - _round_ratio((255 - back) * (255 - front), 255)
    if mode == "multiply":
        return _round_ratio(back * front, 255)
    raise ValueError("Unknown reference blend")


def _over(back, front, alpha, mode):
    ab = back[3]
    mixed_alpha = alpha * 255 + (255 - alpha) * ab
    if not mixed_alpha:
        return 0, 0, 0, 0
    rgb = tuple(_round_ratio(
        alpha * (255 - ab) * cf + alpha * ab * _blend_channel(cb, cf, mode) + (255 - alpha) * ab * cb,
        mixed_alpha) for cb, cf in zip(back[:3], front[:3], strict=True))
    return (*rgb, _round_ratio(mixed_alpha, 255))


def reference_rgba(frame: FrameSample, assets: dict[str, RgbaSprite]) -> bytes:
    """Tiny deterministic nearest-neighbor RGBA8 oracle, no real rendering IO."""
    if (type(frame) is not FrameSample or any(type(x) is not int or x < 1 for x in (frame.width, frame.height))
            or frame.width * frame.height > MAX_REFERENCE_PIXELS
            or type(frame.layers) is not tuple or len(frame.layers) > MAX_LAYERS
            or type(assets) is not dict or len(assets) > MAX_ASSETS):
        raise ValueError("Reference pixel budget exceeded")
    compiled = {}
    previous_depth = math.inf
    for layer in frame.layers:
        if (type(layer) is not ProjectedLayer or type(layer.center) is not tuple or len(layer.center) != 2
                or type(layer.scale) is not tuple or len(layer.scale) != 2
                or any(type(v) not in (float, int) or not -1e16 < v < 1e16
                       for v in (*layer.center, *layer.scale, layer.rotation_deg))
                or min(layer.scale) <= 0 or type(layer.depth) not in (float, int)
                or not 0 < layer.depth <= previous_depth or not math.isfinite(layer.depth)
                or type(layer.opacity) not in (float, int) or not 0 <= layer.opacity <= 1
                or layer.blend not in ("normal", "add", "screen", "multiply")
                or (layer.matte is not None and (type(layer.matte) is not Matte
                     or layer.matte.mode not in ("alpha", "inverse_alpha")))):
            raise ValueError("Invalid reference projected layer")
        previous_depth = layer.depth
        sprite = assets.get(layer.asset)
        if (type(sprite) is not RgbaSprite or any(type(x) is not int or x < 1 for x in (sprite.width, sprite.height))
                or sprite.width * sprite.height > MAX_REFERENCE_PIXELS
                or type(sprite.rgba) is not bytes or len(sprite.rgba) != sprite.width * sprite.height * 4
                or layer.id in compiled):
            raise ValueError("Invalid reference sprite")
        compiled[layer.id] = layer, sprite, *_trig(layer.rotation_deg)

    def pixel(x, y):
        colors, alphas, active = {}, {}, set()

        def opacity(id_):
            if id_ in alphas:
                return alphas[id_]
            if id_ not in compiled:  # A near-clipped matte contributes zero.
                return 0
            if id_ in active:
                raise ValueError("Invalid reference matte")
            active.add(id_)
            layer, sprite, c, s = compiled[id_]
            dx, dy = x + .5 - layer.center[0], y + .5 - layer.center[1]
            sx = (c * dx + s * dy) / layer.scale[0] + sprite.width / 2
            sy = (-s * dx + c * dy) / layer.scale[1] + sprite.height / 2
            rgb = (0, 0, 0, 0)
            if 0 <= sx < sprite.width and 0 <= sy < sprite.height:
                offset = (int(sy) * sprite.width + int(sx)) * 4
                rgb = tuple(sprite.rgba[offset:offset + 4])
            a = math.floor(rgb[3] * layer.opacity + .5)
            if layer.matte:
                amount = opacity(layer.matte.source_layer)
                a = _round_ratio(a * (255 - amount if layer.matte.mode == "inverse_alpha" else amount), 255)
            active.remove(id_)
            colors[id_], alphas[id_] = rgb, a
            return a

        out = (0, 0, 0, 0)
        for layer in frame.layers:
            if layer.draw:
                alpha = opacity(layer.id)
                if alpha:
                    out = _over(out, colors[layer.id], alpha, layer.blend)
        return bytes(out)

    return b"".join(pixel(x, y) for y in range(frame.height) for x in range(frame.width))
