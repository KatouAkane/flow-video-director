"""Synthetic Pack_04 proofs; no project credentials, code or media is written out."""
from dataclasses import replace
from fractions import Fraction
from hashlib import sha256
import json
import os
from pathlib import Path
from struct import pack
import subprocess
import sys
import unittest
from unittest.mock import patch

import support  # Registers the current source or installed scripts tree.
from scripts import comp_scene, pack_renderer, pv_pack, quote_gate
from scripts.comp_render_driver import resolve_tool
from scripts.pv_project_assets import AssetApproval, AssetCapture, ProjectScope, PvInputError
from test_g7_comp_sampling import native_audio


EXPECTED_SRT = ("1\n00:00:00,250 --> 00:00:00,750\n星\nほし\n\n"
                "2\n00:00:01,500 --> 00:00:02,000\n光\nひかり\n\n").encode("utf-8")


def encode(record):
    return json.dumps(record, allow_nan=False, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def digest(raw):
    return sha256(raw).hexdigest()


def _wav(rate, pcm):
    return pack("<4sI4s4sIHHIIHH4sI", b"RIFF", len(pcm) + 36, b"WAVE", b"fmt ", 16, 1, 1,
                rate, rate * 2, 2, 16, b"data", len(pcm)) + pcm


def fixture(profile="landscape_60", dry=True):
    scope = ProjectScope("synthetic_ink_pv", "mount_alpha", digest(b"synthetic project snapshot"))
    content = {}
    for name, shape, color in (
        ("book_back", (14, 10), (37, 77, 169, 255)), ("book_cover", (8, 10), (196, 133, 67, 255)),
        ("subject_matte", (6, 8), (255, 1, 255, 128)), ("mouth_closed", (8, 8), (64, 196, 116, 255)),
        ("mouth_half", (8, 8), (246, 176, 36, 255)), ("mouth_open", (8, 8), (225, 45, 145, 255)),
        ("eyes_closed", (8, 8), (32, 91, 222, 255)),
    ):
        w, h = shape
        role = "matte_rgba8" if name == "subject_matte" else "art_rgba8"
        content[name] = (role, pack(">HH", w, h) + bytes(color) * (w * h))
    grid = {
        "schema": "MuseWish/beat-grid/1", "title": "Synthetic two bars", "key": "C", "bpm": 120,
        "time_sig": "6/8", "duration_ms": 3000,
        "bars": [{"bar": 1, "ms": 0, "chord": "C"}, {"bar": 2, "ms": 1500, "chord": "F"}],
        "beats": [{"bar": i // 6 + 1, "beat": i % 6 + 1, "ms": i * 250,
                   "accent": "strong" if i % 6 == 0 else "weak"} for i in range(12)],
        "section_cuts": [{"id": "A", "start_ms": 0, "end_ms": 1500, "energy": .4, "motion": "hold"},
                         {"id": "B", "start_ms": 1500, "end_ms": 3000, "energy": .8, "climax": True}],
        "impact_peaks_ms": [250, 750, 1500],
        "words": [{"start_ms": 250, "end_ms": 750, "text": "星", "reading": "ほし", "lang": "ja", "line": 1, "section": "A"},
                  {"start_ms": 1500, "end_ms": 2000, "text": "光", "reading": "ひかり", "lang": "ja", "line": 2, "section": "B"}],
    }
    content["beat_grid"] = ("native_grid", encode(grid))
    if dry:
        _, cues = native_audio()
        content["dry_vocal"] = ("dry_vocal_pcm16", _wav(cues.rate, cues.dry_pcm16))
    plan = {"schema": "Flow/MusicMvPv/1", "mode": "music_mv_pv", "pack_id": "pack_04_anime_book_pv",
            "project_id": scope.project_id, "project_revision": scope.revision, "profile": profile,
            "bindings": {slot: "id_" + slot for slot in content}}
    approved = tuple(AssetApproval(scope, plan["bindings"][slot], role, len(data), digest(data))
                     for slot, (role, data) in content.items())
    captured = tuple(AssetCapture(scope, plan["bindings"][slot], role, data)
                     for slot, (role, data) in content.items())
    return plan, scope, approved, captured


def _changed(captured, approved, identity, data):
    return (tuple(replace(row, byte_length=len(data), sha256=digest(data)) if row.asset_id == identity else row
                  for row in approved),
            tuple(replace(row, data=data) if row.asset_id == identity else row for row in captured))


def _decode(argv, body):
    return subprocess.run(argv, input=body, capture_output=True, check=True, timeout=25).stdout


def _real_pack_proof(profile, dry=True):
    plan, scope, approved, captures = fixture(profile, dry)
    output = pv_pack.assemble_pack_04(encode(plan), scope, approved, captures)
    probe = json.loads(_decode([
        resolve_tool("ffprobe"), "-v", "error", "-protocol_whitelist", "pipe", "-show_streams", "-show_frames",
        "-show_entries", "stream=codec_name,codec_type,width,height,pix_fmt,time_base,duration_ts:frame=pts,media_type",
        "-of", "json", "pipe:0",
    ], output.mp4))
    pixels = _decode([
        resolve_tool("ffmpeg"), "-v", "error", "-nostdin", "-xerror", "-threads", "1", "-protocol_whitelist", "pipe",
        "-i", "pipe:0", "-map", "0:v:0", "-fps_mode", "passthrough", "-c:v", "rawvideo", "-threads:v", "1",
        "-pix_fmt", "yuv420p", "-f", "rawvideo", "pipe:1",
    ], output.mp4)
    manifest = json.loads(output.manifest)
    width, height = manifest["video"]["width"], manifest["video"]["height"]
    stride = width * height * 3 // 2
    return {"manifest": manifest, "manifest_sha": digest(output.manifest),
            "srt": output.srt.decode("utf-8"), "srt_sha": digest(output.srt), "mp4_sha": digest(output.mp4),
            "streams": probe["streams"], "pts": [f["pts"] for f in probe["frames"]],
            "frame_types": [f["media_type"] for f in probe["frames"]], "decoded_sha": digest(pixels), "size": len(pixels),
            "frame_sha": [digest(pixels[i:i + stride]) for i in range(0, len(pixels), stride)]}


class AnimeBookPvTests(unittest.TestCase):
    def test_built_in_pack_epoch_matches_closed_schema_without_legacy_registration(self):
        plan, _, _, _ = fixture()
        parsed = pv_pack.parse_plan(encode(plan))
        self.assertEqual(parsed.profile, "landscape_60")
        schema = json.loads((Path(__file__).resolve().parents[1] / "schemas" / "music_mv_pv.schema.json").read_bytes())
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(set(schema["required"]), set(plan))
        self.assertEqual(schema["properties"]["pack_id"]["const"], pv_pack.PACK_ID)
        self.assertEqual(tuple(schema["properties"]["profile"]["enum"]), tuple(pv_pack.PROFILES))
        scene = comp_scene.parse_scene(pv_pack._built_in_scene(pv_pack.PROFILES["landscape_60"]))
        self.assertEqual((scene.duration_ms, scene.camera.focal_mm), (3000, 35))
        self.assertEqual([layer.id for layer in scene.comp_layers], ["paper_depth", "book_page", "portrait_matte", "portrait"])
        self.assertTrue(scene.comp_layers[1].tracks[0].keys[0].easing)
        self.assertEqual(pack_renderer.PACK_IDS, ("pack_01_tvc_macro", "pack_02_product_launch", "pack_03_narrative_cinema"))
        self.assertNotIn(pv_pack.MODE, quote_gate.ALLOWED_MODES)
        self.assertEqual(pv_pack._impact_frames([250, 2999], 50, 150), [13, None])
        self.assertEqual(pv_pack._impact_frames([250, 2999], 60, 180), [15, None])

    def test_plan_cannot_add_paths_or_substitute_project_scope_roles_and_bytes(self):
        plan, scope, approved, captured = fixture()
        with patch.object(pv_pack, "render_preview_mp4") as renderer:
            for invalid in ({**plan, "provider": "local"}, {**plan, "approved_by_user": True},
                            {**plan, "bindings": {**plan["bindings"], "scope_extra": "owned"}},
                            {**plan, "bindings": {**plan["bindings"], "dry_vocal": "https://sample.invalid/vocal"}},
                            {**plan, "bindings": {**plan["bindings"], "mouth_half": plan["bindings"]["mouth_open"]}}):
                with self.assertRaises(PvInputError):
                    pv_pack.assemble_pack_04(encode(invalid), scope, approved, captured)
            duplicate = encode(plan).replace(b'"profile":', b'"profile":"portrait_50","profile":', 1)
            with self.assertRaisesRegex(PvInputError, "invalid_pv_plan"):
                pv_pack.assemble_pack_04(duplicate, scope, approved, captured)
            with self.assertRaisesRegex(PvInputError, "project_scope_mismatch"):
                pv_pack.assemble_pack_04(encode(plan), replace(scope, revision=digest(b"old")), approved, captured)
            with self.assertRaisesRegex(PvInputError, "invalid_asset_approval"):
                pv_pack.assemble_pack_04(encode(plan), scope,
                                         (replace(approved[0], scope=replace(scope, mount_id="mount_beta")), *approved[1:]), captured)
            with self.assertRaisesRegex(PvInputError, "invalid_asset_approval"):
                pv_pack.assemble_pack_04(encode(plan), scope, (*approved[:-1], replace(approved[-1], role="art_rgba8")), captured)
            with self.assertRaisesRegex(PvInputError, "invalid_asset_capture"):
                pv_pack.assemble_pack_04(encode(plan), scope, approved,
                                         (replace(captured[0], scope=replace(scope, project_id="another_project")), *captured[1:]))
            old = captured[0].data
            with self.assertRaisesRegex(PvInputError, "asset_capture_changed"):
                pv_pack.assemble_pack_04(encode(plan), scope, approved,
                                         (replace(captured[0], data=old[:-1] + bytes([old[-1] ^ 1])), *captured[1:]))
            renderer.assert_not_called()

    def test_approved_but_invalid_sprite_grid_or_dry_data_never_requests_renderer(self):
        plan, scope, approved, captured = fixture()
        grid_id = plan["bindings"]["beat_grid"]
        grid = json.loads(next(a.data for a in captured if a.asset_id == grid_id))
        with patch.object(pv_pack, "render_preview_mp4") as renderer:
            for slot, body, error in (("book_cover", pack(">HH", 64, 36) + b"\0", "invalid_rgba8"),
                                      ("beat_grid", encode({**grid, "words": []}), "missing_timed_pv_lyrics"),
                                      ("beat_grid", encode({**grid, "impact_peaks_ms": [750, 250]}), "invalid_pv_beat_grid"),
                                      ("dry_vocal", b"synthetic noncanonical audio", "invalid_dry_pcm16")):
                with self.subTest(slot=slot), self.assertRaisesRegex(PvInputError, error):
                    proofs, bytesets = _changed(captured, approved, plan["bindings"][slot], body)
                    pv_pack.assemble_pack_04(encode(plan), scope, proofs, bytesets)
            renderer.assert_not_called()

    def test_real_anime_book_pv_exact_video_timeline_reading_sidecars_and_process_restart(self):
        try:
            for tool in ("ffmpeg", "ffprobe"):
                resolve_tool(tool)
        except FileNotFoundError:
            if os.environ.get("GITHUB_ACTIONS") == "true":
                self.fail("Required real FFmpeg/ffprobe were not installed")
            self.skipTest("FFmpeg/ffprobe not installed on host")
        for profile, (fps, width, height, lens, frames, peaks) in (
            ("landscape_60", (60, 64, 36, 35, 180, [15, 45, 90])),
            ("portrait_50", (50, 36, 64, 50, 150, [13, 38, 75])),
        ):
            with self.subTest(profile=profile):
                proof = _real_pack_proof(profile)
                fresh = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--fresh-pack04", profile],
                                       check=True, capture_output=True, timeout=85,
                                       env={**os.environ, "PYTHONHASHSEED": "81917", "PYTHONDONTWRITEBYTECODE": "1"})
                self.assertEqual(proof, json.loads(fresh.stdout))
                self.assertEqual(proof["srt"].encode("utf-8"), EXPECTED_SRT)
                manifest = proof["manifest"]
                self.assertEqual(set(manifest["artifacts"]), {"preview.mp4", "lyrics.srt"})
                self.assertEqual(manifest["artifacts"]["preview.mp4"]["sha256"], proof["mp4_sha"])
                self.assertEqual(manifest["artifacts"]["lyrics.srt"]["sha256"], proof["srt_sha"])
                self.assertEqual((manifest["pack_id"], manifest["mode"], manifest["profile"]),
                                 ("pack_04_anime_book_pv", "music_mv_pv", profile))
                self.assertEqual((manifest["video"]["frames"], manifest["video"]["duration_ms"], manifest["video"]["lens_mm"]),
                                 (frames, 3000, lens))
                self.assertTrue(manifest["dry_vocal_cues"])
                self.assertFalse(manifest["video"]["audio_muxed"])
                grid = manifest["timeline"]
                self.assertEqual((grid["time_sig"], grid["bpm"], grid["downbeat_ms"]), ("6/8", 120, [0, 1500]))
                self.assertEqual(grid["beat_ms"], list(range(0, 3000, 250)))
                self.assertEqual(grid["impact_frames"], peaks)
                self.assertEqual([(x["text"], x["reading"]) for x in grid["words"]], [("星", "ほし"), ("光", "ひかり")])
                self.assertTrue(grid["section_cuts"][1]["climax"])
                self.assertEqual(proof["frame_types"], ["video"] * frames)
                self.assertEqual(len(proof["streams"]), 1)
                stream = proof["streams"][0]
                self.assertEqual((stream["codec_type"], stream["codec_name"], stream["pix_fmt"], stream["width"], stream["height"]),
                                 ("video", "h264", "yuv420p", width, height))
                self.assertEqual(Fraction(stream["time_base"]), Fraction(1, 60_000))
                self.assertEqual(Fraction(stream["duration_ts"], 60_000), Fraction(3))
                self.assertEqual(proof["pts"], [n * (60_000 // fps) for n in range(frames)])
                self.assertEqual(proof["size"], frames * width * height * 3 // 2)
                self.assertGreater(len(set(proof["frame_sha"])), 10)
                if fps == 60:
                    silent_cues = _real_pack_proof(profile, dry=False)
                    self.assertFalse(silent_cues["manifest"]["dry_vocal_cues"])
                    self.assertEqual(silent_cues["pts"], proof["pts"])
                    self.assertEqual(silent_cues["srt_sha"], proof["srt_sha"])
                    self.assertNotEqual(silent_cues["manifest"]["video"]["source_rgb_sha256"], manifest["video"]["source_rgb_sha256"])
                    self.assertNotEqual(silent_cues["decoded_sha"], proof["decoded_sha"])
                print("FLOW_G7_PACK04_REAL " + json.dumps({
                    "profile": profile, "size": [width, height], "fps": fps, "frames": frames,
                    "pts": [proof["pts"][0], proof["pts"][-1]], "time_base": stream["time_base"],
                    "impact_frames": peaks, "fresh_process_exact": True, "video_only": True, "dry_cue_control": fps == 60,
                    "source_rgb_sha256": manifest["video"]["source_rgb_sha256"], "decoded_sha256": proof["decoded_sha"],
                    "mp4_sha256": proof["mp4_sha"], "srt_sha256": proof["srt_sha"], "manifest_sha256": proof["manifest_sha"],
                }, sort_keys=True), flush=True)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--fresh-pack04":
        print(json.dumps(_real_pack_proof(sys.argv[2]), ensure_ascii=True, sort_keys=True))
    else:
        unittest.main()
