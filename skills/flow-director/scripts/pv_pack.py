"""Anime Book PV: a bounded local CPU pack returning MP4/SRT/manifest bytes.

Separate from legacy browser motion packs, quote gates, the CLI and Studio.
Caller owns the current-project authority; imported plans merely select IDs.
Only the fixed installed recipe is read from disk, never project files here.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from hashlib import sha256
import json
from pathlib import Path
from types import MappingProxyType
import unicodedata

from . import comp_scene, stage1
from .comp_render_driver import render_preview_mp4
from .comp_sampling import AudioCues
from .pv_project_assets import (AssetApproval, AssetCapture, GRID_LIMIT, ProjectScope, PvInputError, Role,
                                bind_owned_assets, decode_dry_wav, decode_rgba8, read_json_bytes,
                                require_project_scope, valid_asset_id, valid_digest, valid_project_id)

PACK_ID = "pack_04_anime_book_pv"
MODE = "music_mv_pv"
PLAN_SCHEMA = "Flow/MusicMvPv/1"
DURATION_MS = 3000
PLAN_LIMIT = 8192
_PACK_BASE = Path(__file__).resolve().parents[1] / "packs" / PACK_ID
_SLOT_ROLES: tuple[tuple[str, Role], ...] = (
    ("book_back", "art_rgba8"), ("book_cover", "art_rgba8"), ("subject_matte", "matte_rgba8"),
    ("mouth_closed", "art_rgba8"), ("mouth_half", "art_rgba8"), ("mouth_open", "art_rgba8"),
    ("eyes_closed", "art_rgba8"), ("beat_grid", "native_grid"), ("dry_vocal", "dry_vocal_pcm16"),
)
_SLOTS = tuple(name for name, _ in _SLOT_ROLES)


@dataclass(frozen=True, slots=True)
class Profile:
    width: int
    height: int
    fps: int
    lens_mm: int


PROFILES = MappingProxyType({"landscape_60": Profile(64, 36, 60, 35), "portrait_50": Profile(36, 64, 50, 50)})


@dataclass(frozen=True, slots=True)
class PvPlan:
    project_id: str
    project_revision: str
    profile: str
    bindings: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class PvPreview:
    mp4: bytes = field(repr=False)
    srt: bytes = field(repr=False)
    manifest: bytes = field(repr=False)


def _stable_json(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def _closed(obj: object, required: set[str], optional: set[str], code: str) -> dict:
    if type(obj) is not dict or not required <= obj.keys() or obj.keys() - (required | optional):
        raise PvInputError(code)
    return obj


def parse_plan(document: bytes) -> PvPlan:
    data = _closed(read_json_bytes(document, PLAN_LIMIT, "invalid_pv_plan"),
                   {"schema", "mode", "pack_id", "project_id", "project_revision", "profile", "bindings"},
                   set(), "invalid_pv_plan")
    if ((data["schema"], data["mode"], data["pack_id"]) != (PLAN_SCHEMA, MODE, PACK_ID)
            or not valid_project_id(data["project_id"]) or not valid_digest(data["project_revision"])
            or type(data["profile"]) is not str or data["profile"] not in PROFILES):
        raise PvInputError("invalid_pv_plan")
    slots = _closed(data["bindings"], set(_SLOTS[:-1]), set(_SLOTS[-1:]), "invalid_pv_bindings")
    if any(not valid_asset_id(value) for value in slots.values()) or len(set(slots.values())) != len(slots):
        raise PvInputError("invalid_pv_bindings")
    return PvPlan(data["project_id"], data["project_revision"], data["profile"],
                  tuple((name, slots[name]) for name in _SLOTS if name in slots))


def _installed_bytes(name: str, limit: int) -> bytes:
    try:
        with (_PACK_BASE / name).open("rb") as stream:
            result = stream.read(limit + 1)
    except OSError:
        raise PvInputError("invalid_installed_pv_recipe") from None
    if not 0 < len(result) <= limit:
        raise PvInputError("invalid_installed_pv_recipe")
    return result


def _built_in_scene(profile: Profile) -> bytes:
    code = "invalid_installed_pv_recipe"
    installed = read_json_bytes(_installed_bytes("pack.json", 4096), 4096, code)
    expected = dict(schema="Flow/LocalPreviewPack/1", pack_id=PACK_ID, mode=MODE, name="Ink and Pages",
                    license="MIT", backend="local_cpu_f2", duration_ms=DURATION_MS,
                    profiles={key: asdict(value) for key, value in PROFILES.items()},
                    subtitle_sidecar="srt_utf8", mux_audio=False, external_network_dependencies=False)
    if installed != expected:
        raise PvInputError(code)
    source = _installed_bytes("scene.json", comp_scene.MAX_BYTES)
    scene = comp_scene.parse_scene(source)
    if (scene.duration_ms != DURATION_MS or len(scene.assets) != 7
            or {a.id: a.kind for a in scene.assets}
            != {key: "alpha" if key == "subject_matte" else "rgba" for key in _SLOTS[:7]}):
        raise PvInputError(code)
    data = read_json_bytes(source, comp_scene.MAX_BYTES, code)
    data["camera"]["focal_mm"] = profile.lens_mm
    return _stable_json(data)


def _int(value: object, low: int, high: int) -> bool:
    return type(value) is int and low <= value <= high


def _plain(value: object, limit: int, allow_empty: bool = False) -> bool:
    return (type(value) is str and len(value) <= limit and (allow_empty or bool(value.strip()))
            and not any(ch in "<>" or unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Zl", "Zp") for ch in value))


def _rows(raw: dict, key: str, limit: int) -> list:
    rows = raw.get(key, [])
    if type(rows) is not list or len(rows) > limit:
        raise PvInputError("invalid_pv_beat_grid")
    return rows


def _grid(document: bytes) -> tuple[dict, list[dict]]:
    code = "invalid_pv_beat_grid"
    data = _closed(read_json_bytes(document, GRID_LIMIT, code),
                   {"schema", "bpm", "time_sig", "duration_ms", "words"},
                   {"title", "key", "bars", "beats", "section_cuts", "impact_peaks_ms"}, code)
    if (data["schema"] != stage1.GRID or type(data["duration_ms"]) is not int or data["duration_ms"] != DURATION_MS
            or any(k in data and not _plain(data[k], 128, True) for k in ("title", "key"))):
        raise PvInputError(code)
    bars = _rows(data, "bars", 256)
    for row in bars:
        _closed(row, {"bar", "ms"}, {"chord"}, code)
        if (not _int(row["bar"], 1, 512) or not _int(row["ms"], 0, DURATION_MS - 1)
                or ("chord" in row and not _plain(row["chord"], 48, True))):
            raise PvInputError(code)
    for row in _rows(data, "beats", 512):
        _closed(row, {"ms"}, {"bar", "beat", "accent"}, code)
        if (not _int(row["ms"], 0, DURATION_MS - 1)
                or any(k in row and not _int(row[k], 1, 512 if k == "bar" else 99) for k in ("bar", "beat"))
                or ("accent" in row and not _plain(row["accent"], 24))):
            raise PvInputError(code)
    peaks = _rows(data, "impact_peaks_ms", 256)
    if any(not _int(peak, 0, DURATION_MS - 1) for peak in peaks) or any(a >= b for a, b in zip(peaks, peaks[1:])):
        raise PvInputError(code)
    for row in _rows(data, "section_cuts", 128):
        _closed(row, {"start_ms", "end_ms"}, {"id", "energy", "motion", "climax"}, code)
        if (not _int(row["start_ms"], 0, DURATION_MS - 1) or not _int(row["end_ms"], row["start_ms"] + 1, DURATION_MS)
                or any(k in row and not _plain(row[k], 64) for k in ("id", "motion"))
                or ("energy" in row and (type(row["energy"]) not in (int, float) or not 0 <= row["energy"] <= 1))
                or ("climax" in row and type(row["climax"]) is not bool)):
            raise PvInputError(code)
    for row in _rows(data, "words", 128):
        _closed(row, {"start_ms", "end_ms", "text"}, {"reading", "lang", "line", "section", "pitch"}, code)
        if (not _int(row["start_ms"], 0, DURATION_MS - 1) or not _int(row["end_ms"], row["start_ms"] + 1, DURATION_MS)
                or not _plain(row["text"], 256) or ("reading" in row and not _plain(row["reading"], 256, True))
                or any(k in row and not _plain(row[k], 64) for k in ("lang", "section"))
                or ("line" in row and not _int(row["line"], 0, 4096))
                or ("pitch" in row and not _int(row["pitch"], 0, 127))):
            raise PvInputError(code)
    try:
        normalized = stage1.native_grid(data)
    except ValueError:
        raise PvInputError(code) from None
    return normalized, bars


def _srt_time(ms: int) -> str:
    hours, rest = divmod(ms, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    seconds, rest = divmod(rest, 1000)
    return f"{hours:02}:{minutes:02}:{seconds:02},{rest:03}"


def _lyrics(grid: dict) -> bytes:
    entries = [f"{n}\n{_srt_time(start)} --> {_srt_time(end)}\n{text}\n\n"
               for n, (start, end, text) in enumerate(stage1.lyric_cues(grid), 1)]
    if not entries:
        raise PvInputError("missing_timed_pv_lyrics")
    data = "".join(entries).encode("utf-8")
    if len(data) > GRID_LIMIT:
        raise PvInputError("pv_lyrics_over_budget")
    return data


def _impact_frames(peaks: list[int], fps: int, count: int) -> list[int | None]:
    # Keep a terminal-window peak in the raw clock, but never promise a frame beyond the MP4.
    ordinals = ((ms * fps + 999) // 1000 for ms in peaks)
    return [n if n < count else None for n in ordinals]


def assemble_pack_04(document: bytes, scope: ProjectScope, approvals: tuple[AssetApproval, ...],
                     captures: tuple[AssetCapture, ...]) -> PvPreview:
    """Build all three bytestrings or fail. Never publish, mux or open project media."""
    plan = parse_plan(document)
    require_project_scope(scope, plan.project_id, plan.project_revision)
    profile = PROFILES[plan.profile]
    bindings = dict(plan.bindings)
    required = tuple((bindings[slot], role) for slot, role in _SLOT_ROLES if slot in bindings)
    owned = bind_owned_assets(scope, required, approvals, captures)
    sprites = {slot: decode_rgba8(owned[bindings[slot]]) for slot in _SLOTS[:7]}
    grid, bars = _grid(owned[bindings["beat_grid"]])
    subtitles = _lyrics(grid)
    dry = bindings.get("dry_vocal")
    rate, pcm = decode_dry_wav(owned[dry], DURATION_MS) if dry is not None else (48_000, b"")
    cues = AudioCues(rate, dry_pcm16=pcm, peaks_ms=tuple(grid["impact_peaks_ms"]))
    video = render_preview_mp4(_built_in_scene(profile), sprites, fps=profile.fps,
                               width=profile.width, height=profile.height, audio=cues)
    manifest = _stable_json({
        "schema": "Flow/MusicMvPvPreview/1", "pack_id": PACK_ID, "mode": MODE, "profile": plan.profile,
        "video": {**asdict(profile), "frames": video.frame_count, "duration_ms": DURATION_MS,
                  "source_rgb_sha256": video.source_rgb_sha256, "audio_muxed": False, "codec": "h264"},
        "dry_vocal_cues": dry is not None, "subtitles": "srt_sidecar_original_and_reading",
        "timeline": {"bpm": grid["bpm"], "time_sig": grid["time_sig"], "bars": bars,
                     "beat_ms": [round(t * 1000) for t in grid["beat_times_sec"]],
                     "downbeat_ms": [round(t * 1000) for t in grid["downbeat_times_sec"]],
                     "impact_peaks_ms": grid["impact_peaks_ms"],
                     "impact_frames": _impact_frames(grid["impact_peaks_ms"], profile.fps, video.frame_count),
                     "section_cuts": grid["section_cuts"], "words": grid["words"]},
        "artifacts": {"preview.mp4": {"mime": video.mime, "bytes": len(video.data), "sha256": video.sha256},
                      "lyrics.srt": {"mime": "application/x-subrip", "bytes": len(subtitles),
                                     "sha256": sha256(subtitles).hexdigest()}},
    })
    return PvPreview(video.data, subtitles, manifest)
