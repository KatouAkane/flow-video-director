"""Synthetic Pack_04 film. Real codec, decoded pixels, audio and owner transaction."""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import replace
import json
import os
from pathlib import Path
from struct import pack
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import numpy as np

import support
from scripts import comp_scene, pv_film as film, pv_film_render as render, pv_local_cli as owner, pv_pack
from scripts.comp_sampling import AudioCues, sample_frame
from scripts.fast_assembler import resolve_tool
from scripts.pv_film_audio import decode_pair
from scripts.pv_project_assets import AssetApproval, AssetCapture, PvInputError, decode_rgba8
from test_g7_pv_pack import EXPECTED_SRT, _changed, digest, encode, fixture
from test_g7_pv_pack_cli import CLI


def _wav(rate, channels, signal, floating=False):
    samples = np.repeat(signal, channels)
    body = samples.astype("<f4").tobytes() if floating else np.rint(samples * 32767).astype("<i2").tobytes()
    stride = channels * (4 if floating else 2)
    chunks = pack("<4sIHHIIHH", b"fmt ", 16, 3 if floating else 1, channels, rate,
                  rate * stride, stride, 32 if floating else 16)
    if floating:
        chunks += pack("<4sII", b"fact", 4, len(signal))
        chunks += pack("<4sIII", b"PEAK", 8 + channels * 8, 1, 1234)
        chunks += pack("<fI", float(np.max(abs(signal))), int(np.argmax(abs(signal)))) * channels
    chunks += pack("<4sI", b"data", len(body)) + body
    return pack("<4sI4s", b"RIFF", len(chunks) + 4, b"WAVE") + chunks


def _pair(rate, tail):
    t = np.arange(rate * 3 + (int(rate * .35) if tail else 0)) / rate
    master = .24 * np.sin(2 * np.pi * 440 * t)
    dry = np.where(t < 1, 0, np.where(t < 2, .05 * np.sin(2 * np.pi * 180 * t),
                                      .36 * np.sin(2 * np.pi * 1800 * t)))
    return _wav(rate, 2, master), _wav(rate, 2 if tail else 1, dry, floating=tail)


def _fixture(profile="landscape_1080p60", rate=44_100, tail=True):
    plan, scope, approvals, captures = fixture(dry=False)
    plan.update(schema=film.SCHEMA, profile=profile)
    grid = json.loads(captures[-1].data)
    grid["sections"] = [{"id": name, "bars": 1, "lyrics_lines": ["synthetic-only"],
                         "beats": grid["beats"][i * 6:(i + 1) * 6]} for i, name in enumerate(("A", "B"))]
    approvals, captures = _changed(captures, approvals, captures[-1].asset_id, encode(grid))
    for (name, role), raw in zip(film.SLOTS[-2:], _pair(rate, tail), strict=True):
        plan["bindings"][name] = name
        approvals += (AssetApproval(scope, name, role, len(raw), digest(raw)),)
        captures += (AssetCapture(scope, name, role, raw),)
    return plan, scope, approvals, captures


def _project(plan, approvals, captures):
    doc = encode(plan)
    manifest = encode({"schema": "Flow/MusicMvPvAssets/1", "project_id": plan["project_id"],
                       "project_revision": plan["project_revision"], "plan_sha256": digest(doc),
                       "assets": [dict(asset_id=a.asset_id, role=a.role, byte_length=a.byte_length, sha256=a.sha256)
                                  for a in approvals]})
    files = {("plans", "film.json"): doc, ("approvals", "film.json"): manifest}
    for capture in captures:
        files["assets", capture.asset_id + "." + owner._EXTENSION[capture.role]] = capture.data
    return files


def _cli(root, *args):
    return subprocess.run([sys.executable, "-B", str(CLI), "render-pv", "--pv-plan", "film", "--project-dir", str(root),
                           *args], timeout=210, capture_output=True)


def _media(binary, blob, *args):
    return subprocess.run([resolve_tool(binary), "-v", "error", "-threads", "1", "-protocol_whitelist", "pipe", *args],
                          input=blob, capture_output=True, check=True, timeout=40).stdout


class Pack04FilmTests(unittest.TestCase):
    def test_audio_roles_schema_scope_and_owner_digests_before_encoder(self):
        plan, scope, approvals, captures = _fixture()
        schema = json.loads((support.ROOT / "schemas/music_mv_pv_film.schema.json").read_bytes())
        self.assertEqual(schema["properties"]["schema"]["const"], film.SCHEMA)
        self.assertEqual(schema["properties"]["profile"]["enum"], list(film.PROFILES))
        self.assertEqual(set(schema["properties"]["bindings"]["required"]), set(plan["bindings"]))
        with self.assertRaises(PvInputError):
            pv_pack.parse_plan(encode(plan))
        with patch.object(render, "render_film") as encoder:
            for change in ({"profile": "portrait_50"}, {"schema": pv_pack.PLAN_SCHEMA}, {"ffmpeg": "override"},
                           {"bindings": {k: v for k, v in plan["bindings"].items() if k != "vocal_dry"}},
                           {"bindings": {**plan["bindings"], "vocal_dry": "bgm_master"}},
                           {"bindings": {**plan["bindings"], "vocal_dry": "../private.wav"}},
                           {"bindings": {**plan["bindings"], "vocal_dry": "bgm_master", "bgm_master": "vocal_dry"}}):
                with self.assertRaises(PvInputError):
                    film.assemble(encode({**plan, **change}), scope, approvals, captures)
            for bad in (replace(captures[-1], scope=replace(scope, mount_id="wrong_mount")),
                        replace(captures[-1], data=captures[-1].data[:-1]), replace(captures[-1], role="bgm_master_pcm16")):
                with self.assertRaises(PvInputError):
                    film.assemble(encode(plan), scope, approvals, (*captures[:-1], bad))
            encoder.assert_not_called()

    def test_musewish_pair_is_closed_finite_and_clock_locked(self):
        master, dry = _pair(44_100, True)
        other, control = _pair(48_000, False)
        track, pcm = decode_pair(master, dry)
        self.assertEqual((track.rate, track.frames, len(pcm)), (44_100, 132_300 + int(44_100 * .35), 264_600))
        for a, b in ((dry, master), (master, control), (other, dry), (master, dry + b"x"),
                     (master, dry[:-4] + pack("<f", float("nan"))), (master, dry.replace(b"fact", b"data", 1)),
                     (master, dry.replace(b"PEAK", b"LIST", 1)), (master[:43], dry), (master, _pair(44_100, False)[1])):
            with self.assertRaises(PvInputError):
                decode_pair(a, b)
        grid = json.loads(_fixture()[3][7].data)
        grid["sections"][0]["beats"][0]["ms"] = 42
        with self.assertRaises(PvInputError):
            film._score(encode(grid))

    def test_dry_controls_three_mouth_states_and_peaks_affect_wiggle_and_glow_separately(self):
        plan, _, _, captures = _fixture()
        track, pcm = decode_pair(captures[-2].data, captures[-1].data)
        scene = comp_scene.parse_scene(pv_pack._built_in_scene(pv_pack.PROFILES["landscape_60"]))
        rows = {row.asset_id: row.data for row in captures}
        images = render._images({key: decode_rgba8(rows[plan["bindings"][key]]) for key, _ in film.SLOTS[:7]})
        cues = AudioCues(track.rate, dry_pcm16=pcm, peaks_ms=(250,))

        def at(i, signal=cues):
            return sample_frame(scene, i, 60, 320, 180, signal)

        self.assertEqual([at(i).mouth for i in (6, 66, 126)], ["closed", "half", "open"])
        self.assertEqual(at(126, replace(cues, dry_pcm16=b"")).mouth, "closed")
        hit, still = at(15), at(15, replace(cues, peaks_ms=()))
        self.assertNotEqual(hit.shake_px, still.shake_px)
        self.assertEqual(at(18).shake_px, still.shake_px)
        no_light = render._raster(replace(hit, peak_age_frames=None), images)
        self.assertNotEqual(no_light, render._raster(still, images))
        self.assertGreater(sum(render._raster(hit, images)), sum(no_light))
        self.assertEqual(render._raster(at(18), images), render._raster(replace(at(18), peak_age_frames=None), images))

    def test_owner_rechecks_dry_after_render_before_atomic_publication(self):
        plan, scope, approvals, captures = _fixture()
        inputs = _project(plan, approvals, captures)
        project = Mock(uid=42, mount_scope=scope.mount_id, ids={"root": (1, 2, 3)})
        project.read.side_effect = lambda group, name, cap: inputs[group, name]

        def swapped(*_):
            inputs["assets", "vocal_dry.wav"] = captures[-1].data[:-1] + b"x"
            return pv_pack.PvPreview(b"film", b"srt", b"manifest")

        with patch.object(owner, "owner_project", side_effect=lambda *args, **kwargs: nullcontext(project)), \
                patch.object(film, "assemble", side_effect=swapped) as encoder:
            review = owner.run_local_preview("synthetic", "film", review=True, approve_snapshot=None)
            with self.assertRaisesRegex(PvInputError, "pv_film_owner_cli_required"):
                owner.run_local_preview("synthetic", "film", review=True, approve_snapshot=None, check_selected=Mock())
            with self.assertRaisesRegex(PvInputError, "pv_review_snapshot_changed"):
                owner.run_local_preview("synthetic", "film", review=False, approve_snapshot="0" * 64)
            encoder.assert_not_called()
            with self.assertRaisesRegex(PvInputError, "pv_approved_asset_changed"):
                owner.run_local_preview("synthetic", "film", review=False, approve_snapshot=review["snapshot_sha256"])
            encoder.assert_called_once()
            project.publish.assert_not_called()

    def _publish(self, root, plan, approvals, captures):
        for group in ("plans", "approvals", "assets", "output"):
            (root / "pv" / group).mkdir(mode=0o700, parents=True)
        for (group, leaf), data in _project(plan, approvals, captures).items():
            (root / "pv" / group / leaf).write_bytes(data)
        review = _cli(root, "--review")
        self.assertEqual(review.returncode, 0, review.stderr)
        prepared = json.loads(review.stdout)
        self.assertEqual((prepared["input_count"], prepared["audio"], prepared["vocal_dry"]),
                         (10, "bgm_master_only_aac", "mouth_cues_only"))
        self.assertFalse(prepared["asset_bytes_verified"])
        self.assertEqual(list((root / "pv/output").iterdir()), [])
        approve = ("--approve-snapshot", prepared["snapshot_sha256"])
        result = _cli(root, *approve)
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads(result.stdout)
        self.assertEqual((receipt["status"], receipt["durability_confirmed"]), ("published", True))
        final = root / prepared["output_directory"]
        self.assertEqual(list((root / "pv/output").iterdir()), [final])
        self.assertEqual({p.name for p in final.iterdir()}, {"preview.mp4", "lyrics.srt", "preview.json"})
        again = _cli(root, *approve)
        self.assertEqual((again.returncode, again.stderr.strip()), (2, b"pv_preview_already_exists"))
        media = {p.name: p.read_bytes() for p in final.iterdir()}
        self.assertEqual(receipt["artifacts"], {k: digest(v) for k, v in media.items()})
        return pv_pack.PvPreview(media["preview.mp4"], media["lyrics.srt"], media["preview.json"])

    def test_real_full_size_decoded_mouth_aac_timestamps_and_no_overwrite(self):
        try:
            for tool in ("ffmpeg", "ffprobe"):
                resolve_tool(tool)
        except FileNotFoundError:
            if os.environ.get("GITHUB_ACTIONS") == "true":
                self.fail("Required real FFmpeg/ffprobe were not installed")
            self.skipTest("FFmpeg/ffprobe not installed on host")
        for profile, w, h, fps, rate, tail, impacts in (
            ("landscape_1080p60", 1920, 1080, 60, 44_100, True, [15, 45, 90]),
            ("portrait_1080p50", 1080, 1920, 50, 48_000, False, [13, 38, 75]),
        ):
            with self.subTest(profile=profile), TemporaryDirectory(prefix="synthetic_film_") as tmp:
                plan, scope, approvals, captures = _fixture(profile, rate, tail)
                linux_owner = sys.platform == "linux" and os.geteuid() != 0
                if linux_owner:
                    clip = self._publish(Path(tmp) / "owner", plan, approvals, captures)
                else:
                    # Exercise both real encodes even without a supported owner filesystem.
                    clip = film.assemble(encode(plan), scope, approvals, captures)
                self.assertEqual(clip.srt, EXPECTED_SRT)
                manifest = json.loads(clip.manifest)
                self.assertNotIn(b"synthetic-only", clip.manifest)
                self.assertEqual(manifest["video"]["frames"], fps * 3)
                self.assertTrue(manifest["video"]["audio_muxed"])
                self.assertEqual(manifest["timeline"]["impact_frames"], impacts)
                self.assertEqual(manifest["timeline"]["beat_ms"], list(range(0, 3000, 250)))
                self.assertEqual(manifest["artifacts"]["preview.mp4"]["sha256"], digest(clip.mp4))
                self.assertEqual(manifest["audio"]["master_sha256"], approvals[-2].sha256)
                self.assertEqual(manifest["audio"]["dry_cue_sha256"], approvals[-1].sha256)
                self.assertFalse(manifest["audio"]["dry_muxed"])
                self.assertEqual(manifest["audio"]["tail_frames_trimmed"], int(rate * .35) if tail else 0)
                probe = json.loads(_media("ffprobe", clip.mp4, "-show_streams", "-show_frames", "-show_entries",
                    "stream=codec_name,channels,sample_rate,width,height,time_base:frame=media_type,pts", "-of", "json", "pipe:0"))
                video, audio = probe["streams"]
                self.assertEqual((video["codec_name"], video["width"], video["height"], video["time_base"]),
                                 ("h264", w, h, "1/60000"))
                self.assertEqual((audio["codec_name"], audio["channels"], audio["sample_rate"]), ("aac", 2, str(rate)))
                pts = [f["pts"] for f in probe["frames"] if f["media_type"] == "video"]
                self.assertEqual(pts, [i * (60_000 // fps) for i in range(fps * 3)])
                # Decode the actual center pixels over all frames; blink and impact outliers cannot set the median.
                rgb = _media("ffmpeg", clip.mp4, "-nostdin", "-xerror", "-i", "pipe:0", "-map", "0:v:0",
                             "-vf", "crop=2:2:(iw-2)/2:(ih-2)/2,format=rgb24", "-threads:v", "1", "-f", "rawvideo", "pipe:1")
                colors = np.median(np.frombuffer(rgb, dtype="u1").reshape(3, fps * 4, 3), axis=1).astype(int).tolist()
                self.assertEqual([list(np.argsort(c)) for c in colors], [[0, 2, 1], [2, 1, 0], [1, 2, 0]])
                decoded = _media("ffmpeg", clip.mp4, "-nostdin", "-xerror", "-i", "pipe:0", "-map", "0:a:0",
                                 "-ac", "1", "-f", "s16le", "pipe:1")
                mono = np.frombuffer(decoded, dtype="<i2")
                self.assertTrue(3 * rate <= len(mono) < 3 * rate + 1024)
                power = abs(np.fft.rfft(mono[2 * rate:3 * rate]))
                self.assertEqual(int(power.argmax()), 440)
                self.assertLess(power[1800], power[440] * .01)
                print("FLOW_G12_PACK04_FILM " + json.dumps({
                    "profile": profile, "frames": len(pts), "pixels": [w, h], "center_rgb": colors, "aac_hz": rate,
                    "peak_hz": int(power.argmax()), "dry_to_master_ratio": round(float(power[1800] / power[440]), 7),
                    "linux_owner_no_replace": linux_owner, "sha256": digest(clip.mp4),
                }, sort_keys=True), flush=True)
