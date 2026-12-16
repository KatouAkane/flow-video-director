"""Bounded, inert Flow F2 scene documents.

This module only decodes and validates in-memory UTF-8. Asset IDs describe
logical slots, not paths. No media, project, browser, or renderer is opened.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
import re

SCHEMA = "Flow/comp-scene/1"
SENSOR_WIDTH_MM = 36.0
MAX_BYTES = 128 * 1024
MAX_DURATION_MS = 600_000
MAX_ASSETS = 32
MAX_LAYERS = 16
MAX_TRACK_KEYS = 32
MAX_SCENE_KEYS = 256
MAX_EFFECTS_PER_STACK = 4
MAX_SCENE_EFFECTS = 24
_ID = re.compile(r"[a-z][a-z0-9_-]{0,31}")
_LENSES = (35, 50)
_BLENDS = ("normal", "add", "screen", "multiply")
_MATTES = ("alpha", "inverse_alpha")
_ASSET_KINDS = ("rgba", "alpha")
Value = float | str | tuple[float, ...]


@dataclass(frozen=True, slots=True)
class Keyframe:
    ms: int
    value: Value
    # Outgoing cubic-bezier (x1, y1, x2, y2); None denotes linear or discrete.
    easing: tuple[float, ...] | None


@dataclass(frozen=True, slots=True)
class Track:
    property: str
    keys: tuple[Keyframe, ...]


@dataclass(frozen=True, slots=True)
class Effect:
    kind: str
    params: tuple[tuple[str, float | int | str], ...]


@dataclass(frozen=True, slots=True)
class Asset:
    id: str
    kind: str


@dataclass(frozen=True, slots=True)
class Matte:
    source_layer: str
    mode: str


@dataclass(frozen=True, slots=True)
class Camera:
    focal_mm: int
    position: tuple[float, ...]
    rotation_deg: tuple[float, ...]
    near_plane: float
    tracks: tuple[Track, ...]
    effects: tuple[Effect, ...]

    @property
    def horizontal_fov_deg(self) -> float:
        return math.degrees(2 * math.atan(SENSOR_WIDTH_MM / (2 * self.focal_mm)))


@dataclass(frozen=True, slots=True)
class Layer:
    id: str
    asset: str
    position: tuple[float, ...]
    scale: tuple[float, ...]
    rotation_deg: float
    opacity: float
    blur_px: float
    blend: str
    matte: Matte | None
    tracks: tuple[Track, ...]
    effects: tuple[Effect, ...]


@dataclass(frozen=True, slots=True)
class Scene:
    duration_ms: int
    seed: int
    camera: Camera
    assets: tuple[Asset, ...]
    # Authored order is preserved, including ties in depth for a later sampler.
    comp_layers: tuple[Layer, ...]
    adjustments: tuple[Effect, ...]
    schema: str = SCHEMA


def _fields(value, required, optional, label):
    if type(value) is not dict or not required <= value.keys() or value.keys() - (required | optional):
        raise ValueError(f"Invalid {label} fields")
    return value


def _list(value, low, high, label):
    if type(value) is not list or not low <= len(value) <= high:
        raise ValueError(f"Invalid {label} count")
    return value


def _id(value):
    if type(value) is not str or not _ID.fullmatch(value):
        raise ValueError("Invalid logical ID")
    return value


def _number(value, lo, hi):
    if type(value) not in (int, float) or not lo <= value <= hi or not math.isfinite(value):
        raise ValueError("Invalid bounded scene number")
    return float(value)


def _integer(value, lo, hi):
    if type(value) is not int or not lo <= value <= hi:
        raise ValueError("Invalid bounded scene integer")
    return value


def _choice(value, allowed):
    if type(value) is not str or value not in allowed:
        raise ValueError("Unknown scene option")
    return value


def _vec(value, *ranges):
    return tuple(_number(x, lo, hi) for x, (lo, hi) in zip(
        _list(value, len(ranges), len(ranges), "vector"), ranges, strict=True))


_WORLD = (-20_000, 20_000)
_ANGLE = (-360, 360)
_ITEM_SCHEMA = {
    "position": lambda v: _vec(v, _WORLD, _WORLD, _WORLD),
    "scale": lambda v: _vec(v, (.01, 32), (.01, 32)),
    "rotation_deg": lambda v: _number(v, *_ANGLE),
    "opacity": lambda v: _number(v, 0, 1),
    "blur_px": lambda v: _number(v, 0, 32),
    "blend": lambda v: _choice(v, _BLENDS),
}
_CAMERA_SCHEMA = {
    "position": lambda v: _vec(v, _WORLD, _WORLD, (1, _WORLD[1])),
    "rotation_deg": lambda v: _vec(v, _ANGLE, _ANGLE, _ANGLE),
}


def _tracks(value, properties, duration):
    fields = _fields(value, set(), set(properties), "track")
    tracks = []
    for name in sorted(fields):
        previous = -1
        keys = []
        for raw in _list(fields[name], 1, MAX_TRACK_KEYS, "keyframe"):
            key = _fields(raw, {"ms", "value"}, {"easing"}, "keyframe")
            ms = _integer(key["ms"], 0, duration)
            if ms <= previous:
                raise ValueError("Keyframe times must be unique and increasing")
            previous = ms
            curve = None
            if "easing" in key:
                if name == "blend":
                    raise ValueError("Discrete blend tracks cannot have easing")
                curve = _vec(key["easing"], (0, 1), (-2, 2), (0, 1), (-2, 2))
            keys.append(Keyframe(ms, properties[name](key["value"]), curve))
        tracks.append(Track(name, tuple(keys)))
    return tuple(tracks)


# The parameter order here also determines the normalized typed representation.
_FX = {
    "impact_wiggle": (("frequency_hz", .1, 24), ("amp_px", 0, 128), ("decay_frames", 1, 3)),
    "fake_deep_glow": (("core_px", 0, 16), ("halo_px", 1, 32), ("strength", 0, 1)),
    "direction_blur": (("angle_deg", -360, 360), ("length_px", 0, 48), ("duration_frames", 1, 3)),
    "rgb_split": (("offset_px", 0, 16), ("duration_frames", 1, 3)),
    "grain": (("strength", 0, 1),),
    "letterbox": (("height_ratio", 0, .25),),
}
_FRAME_PARAMS = frozenset(("decay_frames", "duration_frames"))
_LIP_IDS = ("closed", "half", "open", "blink")
_MEDIA_FX = frozenset(("fake_deep_glow", "direction_blur", "rgb_split"))
_SCOPE_FX = {
    "camera": frozenset(("impact_wiggle",)),
    "layer": _MEDIA_FX | {"lip_sync"},
    "adjustment": _MEDIA_FX | {"grain", "letterbox"},
}


def _effects(value, scope, assets):
    result = []
    seen = set()
    for raw in _list(value, 0, MAX_EFFECTS_PER_STACK, "effect"):
        if type(raw) is not dict:
            raise ValueError("Invalid effect")
        kind = _choice(raw.get("kind"), _SCOPE_FX[scope])
        if kind in seen:
            raise ValueError("Duplicate effect kind")
        seen.add(kind)
        if kind == "lip_sync":
            item = _fields(raw, {"kind", *_LIP_IDS}, set(), "lip sync")
            params = tuple((name, _id(item[name])) for name in _LIP_IDS)
            if any(assets.get(id_) != "rgba" for _, id_ in params):
                raise ValueError("Unknown RGBA lip sync asset")
        else:
            ranges = _FX[kind]
            item = _fields(raw, {"kind", *(name for name, _, _ in ranges)}, set(), "effect")
            params = tuple((name, (_integer if name in _FRAME_PARAMS else _number)(item[name], lo, hi))
                           for name, lo, hi in ranges)
            if kind == "fake_deep_glow" and dict(params)["core_px"] >= dict(params)["halo_px"]:
                raise ValueError("Glow halo must extend beyond its core")
        result.append(Effect(kind, params))
    return tuple(result)


def _camera(raw, duration, assets):
    camera = _fields(raw, {"focal_mm", "position"}, {"rotation_deg", "near_plane", "tracks", "effects"}, "camera")
    focal_mm = _integer(camera["focal_mm"], min(_LENSES), max(_LENSES))
    if focal_mm not in _LENSES:
        raise ValueError("Unsupported focal length")
    return Camera(focal_mm, _CAMERA_SCHEMA["position"](camera["position"]),
                  _CAMERA_SCHEMA["rotation_deg"](camera.get("rotation_deg", [0, 0, 0])),
                  _number(camera.get("near_plane", 1), .1, 64),
                  _tracks(camera.get("tracks", {}), _CAMERA_SCHEMA, duration),
                  _effects(camera.get("effects", []), "camera", assets))


def _layer(raw, duration, assets):
    layer = _fields(raw, {"id", "asset", "position"}, {"tracks", "matte", "effects", *_ITEM_SCHEMA}, "layer")
    layer_id, asset = _id(layer["id"]), _id(layer["asset"])
    if asset not in assets:
        raise ValueError("Unknown layer asset")
    matte = None
    if "matte" in layer:
        fields = _fields(layer["matte"], {"source_layer", "mode"}, set(), "matte")
        matte = Matte(_id(fields["source_layer"]), _choice(fields["mode"], _MATTES))
    effects = _effects(layer.get("effects", []), "layer", assets)
    if assets[asset] != "rgba" and any(effect.kind == "lip_sync" for effect in effects):
        raise ValueError("Lip sync requires an RGBA layer")
    return Layer(layer_id, asset, _ITEM_SCHEMA["position"](layer["position"]),
                 _ITEM_SCHEMA["scale"](layer.get("scale", [1, 1])),
                 _ITEM_SCHEMA["rotation_deg"](layer.get("rotation_deg", 0)),
                 _ITEM_SCHEMA["opacity"](layer.get("opacity", 1)),
                 _ITEM_SCHEMA["blur_px"](layer.get("blur_px", 0)),
                 _ITEM_SCHEMA["blend"](layer.get("blend", "normal")), matte,
                 _tracks(layer.get("tracks", {}), _ITEM_SCHEMA, duration), effects)


def _matte_graph(layers):
    by_id = {layer.id: layer for layer in layers}
    if len(by_id) != len(layers):
        raise ValueError("Duplicate layer ID")
    complete = set()
    for layer in layers:
        chain = set()
        current = layer.id
        while current not in complete:
            if current in chain:
                raise ValueError("Matte cycle")
            chain.add(current)
            matte = by_id[current].matte
            if matte is None:
                break
            current = matte.source_layer
            if current not in by_id:
                raise ValueError("Unknown matte layer")
        complete.update(chain)


def _deduplicate(pairs):
    row = {}
    for name, value in pairs:
        if name in row:
            raise ValueError("Duplicate scene field")
        row[name] = value
    return row


def _nonfinite(_):
    raise ValueError("Invalid non-finite scene value")


def parse_scene(document: bytes | str) -> Scene:
    """Normalize a scene without accepting file references or running effects."""
    if type(document) not in (bytes, str) or not 0 < len(document) <= MAX_BYTES:
        raise ValueError("Invalid scene document size or type")
    try:
        raw = document.encode("utf-8") if type(document) is str else document
        if len(raw) > MAX_BYTES:
            raise ValueError("Invalid scene document size")
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_deduplicate, parse_constant=_nonfinite)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise ValueError("Invalid scene JSON") from None

    record = _fields(value, {"schema", "duration_ms", "seed", "camera", "assets", "comp_layers"},
                     {"adjustments"}, "scene")
    _choice(record["schema"], (SCHEMA,))
    duration = _integer(record["duration_ms"], 1, MAX_DURATION_MS)
    seed = _integer(record["seed"], 0, 0xffff_ffff)
    assets = {}
    for raw_asset in _list(record["assets"], 1, MAX_ASSETS, "asset"):
        asset = _fields(raw_asset, {"id", "kind"}, set(), "asset")
        asset_id = _id(asset["id"])
        if asset_id in assets:
            raise ValueError("Duplicate asset ID")
        assets[asset_id] = _choice(asset["kind"], _ASSET_KINDS)
    camera = _camera(record["camera"], duration, assets)
    layers = tuple(_layer(item, duration, assets)
                   for item in _list(record["comp_layers"], 1, MAX_LAYERS, "layer"))
    _matte_graph(layers)
    adjustments = _effects(record.get("adjustments", []), "adjustment", assets)
    if sum(len(track.keys) for node in (camera, *layers) for track in node.tracks) > MAX_SCENE_KEYS:
        raise ValueError("Scene keyframe budget exceeded")
    if sum(len(node.effects) for node in (camera, *layers)) + len(adjustments) > MAX_SCENE_EFFECTS:
        raise ValueError("Scene effect budget exceeded")
    return Scene(duration, seed, camera, tuple(Asset(id_, kind) for id_, kind in assets.items()), layers, adjustments)
