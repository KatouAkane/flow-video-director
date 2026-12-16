"""Local F2 raster-to-real-FFmpeg witness. All scene and media grids are synthetic."""
from dataclasses import replace
from fractions import Fraction
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import support  # Registers the current source or installed scripts tree.
from scripts import comp_render_driver as render, comp_scene, comp_sampling as sample
from test_g7_comp_sampling import native_audio


PROFILES = {60: (64, 36, 35, 180, (15, 45, 90)), 50: (36, 64, 50, 150, (13, 38, 75))}


def _json(value):
    return json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode("ascii")


def fixture(fps):
    width, height, lens, _, _ = PROFILES[fps]
    colors = {
        "closed": (64, 196, 116, 255), "half": (246, 176, 36, 255),
        "open": (225, 45, 145, 255), "blink": (32, 91, 222, 255),
        "mask": (255, 1, 255, 128), "back": (39, 106, 202, 255), "clip": (255, 255, 255, 255),
    }
    sprites = {}
    for name, color in colors.items():
        w, h = (6, 8) if name == "mask" else (8, 8)
        sprites[name] = sample.RgbaSprite(w, h, bytes(color) * (w * h))
    doc = {
        "schema": comp_scene.SCHEMA, "duration_ms": 3000, "seed": 17,
        "assets": [{"id": k, "kind": "alpha" if k == "mask" else "rgba"} for k in sprites],
        "camera": {"focal_mm": lens, "position": [0, 0, 36], "near_plane": 1,
                   "effects": [{"kind": "impact_wiggle", "frequency_hz": 3, "amp_px": 3, "decay_frames": 2}]},
        "comp_layers": [
            {"id": "rear", "asset": "back", "position": [-18, -5, -32], "scale": [1.5, 1.5],
             "tracks": {"position": [{"ms": 0, "value": [-18, -5, -32], "easing": [.25, .1, .25, 1]},
                                      {"ms": 2000, "value": [-16, 8, -32]}]}},
            {"id": "mask", "asset": "mask", "position": [0, 0, 0]},
            {"id": "actor", "asset": "closed", "position": [0, 0, 0],
             "matte": {"source_layer": "mask", "mode": "alpha"},
             "effects": [{"kind": "lip_sync", "closed": "closed", "half": "half", "open": "open", "blink": "blink"}]},
            {"id": "near_clipped", "asset": "clip", "position": [0, 0, 35.6]},
        ],
    }
    return doc, sprites, native_audio(), width, height


def _pixel(body, width, x, y):
    offset = (width * y + x) * 3
    return tuple(body[offset:offset + 3])


def _process(argv, data):
    return subprocess.run(argv, input=data, capture_output=True, check=True, timeout=25).stdout


def _real_proof(fps):
    doc, sprites, (_, cues), width, height = fixture(fps)
    blob = render.render_preview_mp4(_json(doc), sprites, fps=fps, width=width, height=height, audio=cues)
    ffprobe, ffmpeg = (render.resolve_tool(name) for name in ("ffprobe", "ffmpeg"))
    prober = json.loads(_process([
        ffprobe, "-v", "error", "-protocol_whitelist", "pipe", "-show_streams", "-show_frames",
        "-show_entries", "stream=codec_name,codec_type,width,height,pix_fmt,avg_frame_rate,time_base,duration_ts:frame=media_type,pts",
        "-of", "json", "pipe:0",
    ], blob.data))
    decoded = _process([
        ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-threads", "1",
        "-protocol_whitelist", "pipe", "-i", "pipe:0", "-map", "0:v:0", "-fps_mode", "passthrough",
        "-c:v", "rawvideo", "-threads:v", "1", "-pix_fmt", "yuv420p", "-f", "rawvideo", "pipe:1",
    ], blob.data)
    frame_size = width * height * 3 // 2
    return {
        "shape": [blob.mime, blob.width, blob.height, blob.fps, blob.frame_count],
        "source": blob.source_rgb_sha256, "mp4": blob.sha256,
        "mp4_body": sha256(blob.data).hexdigest(), "mp4_bytes": len(blob.data),
        "streams": prober["streams"], "frame_types": [f["media_type"] for f in prober["frames"]],
        "pts": [f["pts"] for f in prober["frames"]], "decoded_size": len(decoded),
        "decoded": sha256(decoded).hexdigest(),
        "decoded_frames": [sha256(decoded[i:i + frame_size]).hexdigest()
                           for i in range(0, len(decoded), frame_size)],
    }


class CompRenderDriverTests(unittest.TestCase):
    def test_synthetic_6_8_has_exact_opaque_rgb_mattes_and_dry_only_mouth(self):
        for fps, (_, _, _, _, peaks) in PROFILES.items():
            with self.subTest(fps=fps):
                doc, sprites, (grid, cues), width, height = fixture(fps)
                scene = comp_scene.parse_scene(_json(doc))
                self.assertEqual(grid["downbeat_times_sec"], [0, 1.5])
                self.assertEqual(grid["beat_times_sec"], [i / 4 for i in range(12)])
                self.assertEqual(grid["words"][0]["reading"], "ほし")
                cx, cy = width // 2, height // 2

                def rgb(n, audio=cues):
                    return render._rgb_frame(scene, sprites, n, fps, width, height, audio)

                windows = ((range(1, 10), (40, 108, 72)),
                           (range(fps * 3 // 5, fps * 3 // 5 + 7), (131, 98, 32)),
                           (range(fps * 5 // 3, fps * 5 // 3 + 7), (121, 33, 87)))
                for ordinals, independent_center in windows:
                    found = [n for n in ordinals if _pixel(rgb(n), width, cx, cy) == independent_center]
                    self.assertTrue(found, independent_center)  # non-blink sample in each window
                    ordinal = found[0]
                    self.assertEqual(_pixel(rgb(ordinal), width, 0, 0), (16, 20, 28))
                    self.assertEqual(_pixel(rgb(ordinal), width, cx + (6 if fps == 60 else 5), cy), (16, 20, 28))
                self.assertEqual(rgb(ordinal), rgb(ordinal, replace(cues, bgm_pcm16=b"")))
                self.assertEqual(_pixel(rgb(ordinal, replace(cues, dry_pcm16=b"")), width, cx, cy), (40, 108, 72))
                for n in peaks:
                    before, at, after = [sample.sample_frame(scene, i, fps, width, height, cues)
                                         for i in (n - 1, n, n + 2)]
                    self.assertEqual((before.shake_px, at.peak_age_frames, after.shake_px), ((0.0, 0.0), 0, (0.0, 0.0)))
                    self.assertNotIn("near_clipped", [layer.id for layer in at.layers])
                    self.assertNotEqual(rgb(n), rgb(n, replace(cues, peaks_ms=())))

    def test_real_libx264_preview_restarts_with_exact_50_and_60fps_pts_and_decoded_frames(self):
        try:
            for name in ("ffmpeg", "ffprobe"):
                render.resolve_tool(name)
        except FileNotFoundError:
            if os.environ.get("GITHUB_ACTIONS") == "true":
                self.fail("The real preview check requires the gate's FFmpeg and ffprobe")
            self.skipTest("Host has no FFmpeg/ffprobe")
        for fps, (width, height, lens, count, peaks) in PROFILES.items():
            with self.subTest(fps=fps):
                proof = _real_proof(fps)
                child = subprocess.run([
                    sys.executable, "-B", str(Path(__file__).resolve()), "--fresh-preview", str(fps),
                ], check=True, capture_output=True, timeout=85,
                    env={**os.environ, "PYTHONHASHSEED": "913141", "PYTHONDONTWRITEBYTECODE": "1"})
                self.assertEqual(proof, json.loads(child.stdout))
                self.assertEqual(proof["shape"], ["video/mp4", width, height, fps, count])
                self.assertEqual(proof["mp4"], proof["mp4_body"])
                self.assertGreater(proof["mp4_bytes"], 128)
                self.assertEqual(len(proof["streams"]), 1)
                s = proof["streams"][0]
                self.assertEqual((s["codec_type"], s["codec_name"], s["pix_fmt"], s["width"], s["height"]),
                                 ("video", "h264", "yuv420p", width, height))
                self.assertEqual(Fraction(s["avg_frame_rate"]), fps)
                self.assertEqual(Fraction(s["time_base"]), Fraction(1, 60_000))
                self.assertEqual(proof["pts"], [i * (60_000 // fps) for i in range(count)])
                self.assertEqual(Fraction(s["duration_ts"], 60_000), Fraction(count, fps))
                self.assertEqual(proof["frame_types"], ["video"] * count)
                self.assertEqual(proof["decoded_size"], count * width * height * 3 // 2)
                self.assertEqual(len(proof["decoded_frames"]), count)
                self.assertGreater(len(set(proof["decoded_frames"])), 10)
                print("FLOW_G7_F2_REAL_MP4 " + json.dumps({
                    "fps": fps, "lens_mm": lens, "size": [width, height], "frames": count,
                    "pts_first_last": [proof["pts"][0], proof["pts"][-1]], "time_base": s["time_base"],
                    "impact_ordinals": peaks, "video_only": True, "fresh_process_exact": True,
                    "source_rgb_sha256": proof["source"], "mp4_sha256": proof["mp4"],
                    "decoded_yuv420p_sha256": proof["decoded"],
                }, sort_keys=True), flush=True)

    def test_all_bounds_and_deferred_effects_fail_before_encoder(self):
        doc, sprites, (_, audio), width, height = fixture(60)
        base = {"fps": 60, "width": width, "height": height, "audio": audio}
        with patch.object(render, "resolve_tool") as tool:
            for change in ({"fps": True}, {"fps": 60.0}, {"width": 63}, {"height": 0},
                           {"width": 512, "height": 512}, {"width": 256, "height": 256},
                           {"audio": replace(audio, dry_pcm16=b"\0")}):
                with self.subTest(change=tuple(change)), self.assertRaises(ValueError):
                    render.render_preview_mp4(_json(doc), sprites, **{**base, **change})
            for altered in ({**doc, "duration_ms": 10_000},
                            {**doc, "camera": {**doc["camera"], "near_plane": 0}},
                            {**doc, "adjustments": [{"kind": "grain", "strength": 0}]},
                            {**doc, "comp_layers": [{**doc["comp_layers"][0], "blur_px": 1}, *doc["comp_layers"][1:]]},
                            {**doc, "comp_layers": [{**doc["comp_layers"][0], "tracks": {
                                "blur_px": [{"ms": 0, "value": 0}, {"ms": 10, "value": 1}]}}, *doc["comp_layers"][1:]]}):
                with self.assertRaises(ValueError):
                    render.render_preview_mp4(_json(altered), sprites, **base)
            with self.assertRaisesRegex(render.PreviewError, "snapshot coverage"):
                render.render_preview_mp4(_json(doc), {k: v for k, v in sprites.items() if k != "mask"}, **base)
            with self.assertRaisesRegex(render.PreviewError, "snapshot shape"):
                render.render_preview_mp4(_json(doc), {**sprites, "mask": replace(sprites["mask"], rgba=b"")}, **base)
            tool.assert_not_called()
        short = comp_scene.parse_scene(_json({**doc, "duration_ms": 2001}))
        self.assertEqual(render._raster_budget(short, 50, 36, 64), 101)

    def test_timeout_and_partial_encode_do_not_return_blob_and_always_clean_temp(self):
        seen = []

        def encoder(argv, **kwargs):
            scratch = Path(kwargs["cwd"])
            self.assertTrue(scratch.is_dir())
            self.assertEqual(argv[-1], "preview.mp4")
            self.assertIn("libx264", argv)
            seen.append(scratch)
            (scratch / argv[-1]).write_bytes(b"incomplete synthetic")
            if len(seen) == 1:
                raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
            return subprocess.CompletedProcess(argv, 0, b"frame=0\nprogress=end\n")

        with patch.object(render, "resolve_tool", return_value="trusted ffmpeg"), \
             patch.object(render.subprocess, "run", side_effect=encoder):
            for message in ("encode failed", "did not finish every frame"):
                with self.assertRaisesRegex(render.PreviewError, message):
                    render._encode(bytes(16 * 16 * 3), width=16, height=16, fps=60, count=1)
        self.assertEqual(len(seen), 2)
        self.assertTrue(all(not path.exists() for path in seen))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--fresh-preview":
        print(json.dumps(_real_proof(int(sys.argv[2])), sort_keys=True))
    else:
        unittest.main()
