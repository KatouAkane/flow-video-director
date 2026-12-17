"""Owner-confirmed Pack_04 film (MusicMvPv/2), independent of silent v1."""
from __future__ import annotations

from hashlib import sha256
from types import MappingProxyType

from . import comp_scene, pv_pack as v1
from .comp_sampling import AudioCues
from .pv_film_audio import decode_pair
from .pv_project_assets import (AssetApproval, AssetCapture, GRID_LIMIT, ProjectScope, PvInputError, Role,
                                bind_owned_assets, decode_rgba8, read_json_bytes, require_project_scope,
                                valid_asset_id, valid_digest, valid_project_id)

SCHEMA = "Flow/MusicMvPv/2"
SLOTS: tuple[tuple[str, Role], ...] = (*v1._SLOT_ROLES[:8], ("bgm_master", "bgm_master_pcm16"),
                                      ("vocal_dry", "vocal_dry_wav"))
PROFILES = MappingProxyType({"landscape_1080p60": (1920, 1080, 60, "landscape_60"),
                             "portrait_1080p50": (1080, 1920, 50, "portrait_50")})


def parse_plan(document: bytes) -> v1.PvPlan:
    err = "invalid_pv_film_plan"
    data = v1._closed(read_json_bytes(document, v1.PLAN_LIMIT, err),
                      {"schema", "mode", "pack_id", "project_id", "project_revision", "profile", "bindings"},
                      set(), err)
    if ((data["schema"], data["mode"], data["pack_id"]) != (SCHEMA, v1.MODE, v1.PACK_ID)
            or not valid_project_id(data["project_id"]) or not valid_digest(data["project_revision"])
            or type(data["profile"]) is not str or data["profile"] not in PROFILES):
        raise PvInputError(err)
    slots = v1._closed(data["bindings"], {key for key, _ in SLOTS}, set(), "invalid_pv_film_bindings")
    if any(not valid_asset_id(val) for val in slots.values()) or len(set(slots.values())) != len(SLOTS):
        raise PvInputError("invalid_pv_film_bindings")
    return v1.PvPlan(data["project_id"], data["project_revision"], data["profile"],
                     tuple((key, slots[key]) for key, _ in SLOTS))


def _score(document: bytes) -> tuple[dict, list[dict]]:
    """Also accept MuseWish's redundant grouped beats, without exporting raw lyric lines."""
    code = "invalid_pv_beat_grid"
    raw = read_json_bytes(document, GRID_LIMIT, code)
    if "sections" in raw:
        flat = []
        for section in v1._rows(raw, "sections", 128):
            v1._closed(section, {"id", "bars", "beats", "lyrics_lines"}, set(), code)
            if (not v1._plain(section["id"], 64) or not v1._int(section["bars"], 1, 256)
                    or any(not v1._plain(line, 512, True) for line in v1._rows(section, "lyrics_lines", 256))):
                raise PvInputError(code)
            flat.extend(v1._rows(section, "beats", 512))
        if not flat or v1._stable_json(flat) != v1._stable_json(raw.get("beats")):
            raise PvInputError(code)
        del raw["sections"]
    for word in v1._rows(raw, "words", 128):
        if type(word) is dict and word.get("line") is None:
            word.pop("line", None)
    return v1._grid(v1._stable_json(raw))


def assemble(document: bytes, scope: ProjectScope, approvals: tuple[AssetApproval, ...],
             captures: tuple[AssetCapture, ...]) -> v1.PvPreview:
    """No paths or codecs supplied by the plan. Publish only through the owner transaction."""
    plan = parse_plan(document)
    require_project_scope(scope, plan.project_id, plan.project_revision)
    ids = dict(plan.bindings)
    owned = bind_owned_assets(scope, tuple((ids[key], role) for key, role in SLOTS), approvals, captures)
    sprites = {key: decode_rgba8(owned[ids[key]]) for key, _ in SLOTS[:7]}
    grid, bars = _score(owned[ids["beat_grid"]])
    subtitles = v1._lyrics(grid)
    master, dry = owned[ids["bgm_master"]], owned[ids["vocal_dry"]]
    track, mono = decode_pair(master, dry)
    cues = AudioCues(track.rate, dry_pcm16=mono, peaks_ms=tuple(grid["impact_peaks_ms"]))
    width, height, fps, reference = PROFILES[plan.profile]
    scene = comp_scene.parse_scene(v1._built_in_scene(v1.PROFILES[reference]))
    from .pv_film_render import render_film

    video = render_film(scene, sprites, cues, master, track.channels, width, height, fps)
    manifest = v1._stable_json({
        "schema": "Flow/MusicMvPvFilm/1", "mode": v1.MODE, "pack_id": v1.PACK_ID, "profile": plan.profile,
        "video": {"width": width, "height": height, "fps": fps, "lens_mm": scene.camera.focal_mm,
                  "frames": video.frame_count, "duration_ms": v1.DURATION_MS, "codec": "h264", "audio_muxed": True,
                  "source_rgb_sha256": video.source_rgb_sha256, "impact_fx": ["wiggle", "two_radius_glow"]},
        "audio": {"codec": "aac", "source": "bgm_master", "sample_rate": track.rate, "channels": track.channels,
                  "master_sha256": sha256(master).hexdigest(), "tail_frames_trimmed": track.frames - track.rate * 3,
                  "dry_cue_sha256": sha256(dry).hexdigest(), "dry_muxed": False},
        "timeline": {"bpm": grid["bpm"], "time_sig": grid["time_sig"], "bars": bars,
                     "beat_ms": [round(t * 1000) for t in grid["beat_times_sec"]],
                     "downbeat_ms": [round(t * 1000) for t in grid["downbeat_times_sec"]],
                     "impact_peaks_ms": grid["impact_peaks_ms"],
                     "impact_frames": v1._impact_frames(grid["impact_peaks_ms"], fps, video.frame_count),
                     "section_cuts": grid["section_cuts"], "words": grid["words"]},
        "artifacts": {"preview.mp4": {"mime": video.mime, "bytes": len(video.data), "sha256": video.sha256},
                      "lyrics.srt": {"mime": "application/x-subrip", "bytes": len(subtitles),
                                     "sha256": sha256(subtitles).hexdigest()}},
    })
    return v1.PvPreview(video.data, subtitles, manifest)
