"""Pure same-project PV asset binding; no file opening or authorization minting.

A trusted owner-facing host must supply independent approvals and actual
bounded captures from its current scoped project. Untrusted plan bytes cannot
supply either record. This module compares the in-memory witnesses only;
mount/owner identity and filesystem lease enforcement belong to the host.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
from hmac import compare_digest
import json
from math import isfinite
import re
from struct import unpack, unpack_from
from types import MappingProxyType
from typing import Literal, Mapping

from .comp_sampling import RgbaSprite

Role = Literal["art_rgba8", "matte_rgba8", "native_grid", "dry_vocal_pcm16",
               "bgm_master_pcm16", "vocal_dry_wav"]
GRID_LIMIT = 64 * 1024
SPRITE_EDGE = 256
WAV_HEADER = 44
WAV_LIMIT = WAV_HEADER + 3 * 96_000 * 2
_CAPTURE_LIMITS = MappingProxyType({
    "art_rgba8": 4 + SPRITE_EDGE**2 * 4, "matte_rgba8": 4 + SPRITE_EDGE**2 * 4,
    "native_grid": GRID_LIMIT, "dry_vocal_pcm16": WAV_LIMIT,
    # MusicMvPv/2: stereo master + dry, including MuseWish’s 350 ms release tail.
    "bgm_master_pcm16": 44 + 160_800 * 4, "vocal_dry_wav": 128 + 160_800 * 8,
})
_MAX_CAPTURE_COUNT = 9
_MAX_CAPTURE_BYTES = 3 * 1024**2
_PROJECT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{1,63}", re.ASCII)
_ASSET = re.compile(r"[a-z][a-z0-9_-]{0,31}", re.ASCII)
_SHA = re.compile(r"[a-f0-9]{64}", re.ASCII)


class PvInputError(ValueError):
    """A fixed failure code, without asset contents or host-private metadata."""


@dataclass(frozen=True, slots=True)
class ProjectScope:
    project_id: str
    mount_id: str
    revision: str


@dataclass(frozen=True, slots=True)
class AssetApproval:
    scope: ProjectScope
    asset_id: str
    role: Role
    byte_length: int
    sha256: str


@dataclass(frozen=True, slots=True)
class AssetCapture:
    scope: ProjectScope
    asset_id: str
    role: Role
    data: bytes = field(repr=False)


def _matches(value: object, pattern: re.Pattern[str], cap: int) -> bool:
    return type(value) is str and len(value) <= cap and pattern.fullmatch(value) is not None


def valid_project_id(value: object) -> bool:
    return _matches(value, _PROJECT, 64)


def valid_asset_id(value: object) -> bool:
    return _matches(value, _ASSET, 32)


def valid_digest(value: object) -> bool:
    return _matches(value, _SHA, 64)


def _valid_scope(scope: object) -> bool:
    return (type(scope) is ProjectScope and valid_project_id(scope.project_id)
            and valid_project_id(scope.mount_id) and valid_digest(scope.revision))


def require_project_scope(scope: ProjectScope, project_id: str, revision: str) -> None:
    if not _valid_scope(scope) or scope.project_id != project_id or scope.revision != revision:
        raise PvInputError("project_scope_mismatch")


def bind_owned_assets(scope: ProjectScope, required: tuple[tuple[str, Role], ...],
                      approvals: tuple[AssetApproval, ...], captures: tuple[AssetCapture, ...]) -> Mapping[str, bytes]:
    """Return immutable approved bytes for exactly the requested IDs and roles."""
    if (not _valid_scope(scope) or type(required) is not tuple or type(approvals) is not tuple
            or type(captures) is not tuple or not 1 <= len(required) <= _MAX_CAPTURE_COUNT + 1
            or len(approvals) != len(required) or len(captures) != len(required)):
        raise PvInputError("invalid_asset_snapshot")
    expected: dict[str, Role] = {}
    for row in required:
        if (type(row) is not tuple or len(row) != 2 or not valid_asset_id(row[0]) or type(row[1]) is not str
                or row[1] not in _CAPTURE_LIMITS or row[0] in expected):
            raise PvInputError("invalid_asset_request")
        expected[row[0]] = row[1]
    roles = tuple(expected.values())
    if len(roles) > _MAX_CAPTURE_COUNT or "bgm_master_pcm16" in roles or "vocal_dry_wav" in roles:
        # Only the closed film layout may use a tenth capture or these audio roles.
        if sorted(roles) != sorted(["art_rgba8"] * 6 + ["matte_rgba8", "native_grid",
                                                      "bgm_master_pcm16", "vocal_dry_wav"]):
            raise PvInputError("invalid_asset_snapshot")
    review: dict[str, AssetApproval] = {}
    total = 0
    for item in approvals:
        if (type(item) is not AssetApproval or not _valid_scope(item.scope) or item.scope != scope
                or not valid_asset_id(item.asset_id) or item.asset_id in review
                or type(item.role) is not str or expected.get(item.asset_id) != item.role
                or type(item.byte_length) is not int or not 1 <= item.byte_length <= _CAPTURE_LIMITS[item.role]
                or not valid_digest(item.sha256)):
            raise PvInputError("invalid_asset_approval")
        total += item.byte_length
        if total > _MAX_CAPTURE_BYTES:
            raise PvInputError("asset_snapshot_over_budget")
        review[item.asset_id] = item
    acquired: dict[str, bytes] = {}
    for item in captures:
        if (type(item) is not AssetCapture or not _valid_scope(item.scope) or item.scope != scope
                or not valid_asset_id(item.asset_id) or item.asset_id in acquired
                or type(item.role) is not str or expected.get(item.asset_id) != item.role or type(item.data) is not bytes):
            raise PvInputError("invalid_asset_capture")
        proof = review[item.asset_id]
        if len(item.data) != proof.byte_length or not compare_digest(sha256(item.data).hexdigest(), proof.sha256):
            raise PvInputError("asset_capture_changed")
        acquired[item.asset_id] = item.data
    return MappingProxyType(acquired)


def read_json_bytes(raw: bytes, limit: int, code: str) -> dict:
    if type(raw) is not bytes or not 0 < len(raw) <= limit:
        raise PvInputError(code)

    def finite(value):
        parsed = float(value)
        if not isfinite(parsed):
            raise ValueError
        return parsed

    def pairs(values):
        data = {}
        for key, value in values:
            if key in data:
                raise ValueError
            data[key] = value
        return data

    def reject_constant(_):
        raise ValueError

    try:
        result = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_float=finite,
                            parse_constant=reject_constant)
    except (ValueError, RecursionError):
        raise PvInputError(code) from None
    if type(result) is not dict:
        raise PvInputError(code)
    return result


def decode_rgba8(raw: bytes) -> RgbaSprite:
    """Big-endian u16 width and height then exactly width*height RGBA8 bytes."""
    if type(raw) is not bytes or not 8 <= len(raw) <= _CAPTURE_LIMITS["art_rgba8"]:
        raise PvInputError("invalid_rgba8")
    width, height = unpack_from(">HH", raw)
    if not (1 <= width <= SPRITE_EDGE and 1 <= height <= SPRITE_EDGE and len(raw) == 4 + width * height * 4):
        raise PvInputError("invalid_rgba8")
    return RgbaSprite(width, height, raw[4:])


def decode_dry_wav(raw: bytes, duration_ms: int) -> tuple[int, bytes]:
    """Only canonical 44-byte-header mono PCM16 LE of the exact preview span."""
    if type(raw) is not bytes or not WAV_HEADER < len(raw) <= WAV_LIMIT or duration_ms != 3000:
        raise PvInputError("invalid_dry_pcm16")
    (riff, riff_size, wave, fmt, fmt_size, tag, channels, rate, byte_rate, stride, bits,
     data, size) = unpack("<4sI4s4sIHHIIHH4sI", raw[:WAV_HEADER])
    if ((riff, wave, fmt, fmt_size, tag, channels, stride, bits, data)
            != (b"RIFF", b"WAVE", b"fmt ", 16, 1, 1, 2, 16, b"data")
            or not 8000 <= rate <= 96_000 or byte_rate != rate * 2
            or size != (duration_ms * rate + 999) // 1000 * 2
            or len(raw) != WAV_HEADER + size or riff_size != len(raw) - 8):
        raise PvInputError("invalid_dry_pcm16")
    return rate, raw[WAV_HEADER:]
