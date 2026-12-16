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


def _glow_effect(core=1, halo=3, strength=1):
    return {"kind": "fake_deep_glow", "core_px": core, "halo_px": halo, "strength": strength}


def _glow_pixels(*, core=1, halo=3, strength=1, enabled=True, rgba=(224, 224, 224, 255),
                 position=(.5, -.5, 0), matte_alpha=None):
    # Focal length equals Z distance and viewport width equals sensor width,
    # so one logical unit maps to one pixel and the seed is exactly (18, 12).
    body = {"schema": comp_scene.SCHEMA, "duration_ms": 100, "seed": 0,
            "camera": {"focal_mm": 35, "position": [0, 0, 35]},
            "assets": [{"id": "lamp", "kind": "rgba"}],
            "comp_layers": [{"id": "light", "asset": "lamp", "position": position}]}
    sprites = {"lamp": sample.RgbaSprite(1, 1, bytes(rgba))}
    if enabled:
        body["adjustments"] = [_glow_effect(core, halo, strength)]
    if matte_alpha is not None:
        body["assets"].append({"id": "mask", "kind": "alpha"})
        body["comp_layers"][0]["matte"] = {"source_layer": "mask", "mode": "alpha"}
        body["comp_layers"].append({"id": "mask", "asset": "mask", "position": position})
        sprites["mask"] = sample.RgbaSprite(1, 1, bytes((255, 255, 255, matte_alpha)))
    scene = comp_scene.parse_scene(_json(body))
    return render._rgb_frame(scene, sprites, 0, 60, 36, 24, None, glow=render._supported(scene))


def _short_glow_clip(fps, *, strength=1, enabled=True):
    width, height, lens, _, _ = PROFILES[fps]
    doc = {"schema": comp_scene.SCHEMA, "duration_ms": 93, "seed": 7,
           "assets": [{"id": "lamp", "kind": "rgba"}],
           "camera": {"focal_mm": lens, "position": [0, 0, lens]},
           "comp_layers": [{"id": "lamp", "asset": "lamp", "position": [-2, 0, 0],
                            "tracks": {"position": [{"ms": 0, "value": [-2, 0, 0]},
                                                     {"ms": 93, "value": [2, 0, 0]}]}}]}
    if enabled:
        doc["adjustments"] = [_glow_effect(2, 6, strength)]
    slots = {"lamp": sample.RgbaSprite(10, 8, bytes((240, 219, 164, 255)) * 80)}
    return render.render_preview_mp4(_json(doc), slots, fps=fps, width=width, height=height)


def _glow_clip_proof(blob):
    ffprobe, ffmpeg = (render.resolve_tool(name) for name in ("ffprobe", "ffmpeg"))
    probe = json.loads(_process([
        ffprobe, "-v", "error", "-protocol_whitelist", "pipe", "-show_streams", "-show_frames",
        "-show_entries", "stream=codec_type,codec_name,width,height,pix_fmt,avg_frame_rate,time_base,duration_ts:frame=media_type,pts",
        "-of", "json", "pipe:0",
    ], blob.data))
    decoded = _process([
        ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-threads", "1", "-cpuflags", "0",
        "-protocol_whitelist", "pipe", "-i", "pipe:0", "-map", "0:v:0", "-fps_mode", "passthrough",
        "-c:v", "rawvideo", "-threads:v", "1", "-pix_fmt", "yuv420p", "-f", "rawvideo", "pipe:1",
    ], blob.data)
    step = blob.width * blob.height * 3 // 2
    return {"stream": probe["streams"], "pts": [item["pts"] for item in probe["frames"]],
            "frame_types": [item["media_type"] for item in probe["frames"]],
            "shape": [blob.mime, blob.width, blob.height, blob.fps, blob.frame_count],
            "rgb": blob.source_rgb_sha256, "encoded": sha256(blob.data).hexdigest(),
            "claimed_mp4": blob.sha256, "decoded": sha256(decoded).hexdigest(), "decoded_bytes": len(decoded),
            "frame_sha": [sha256(decoded[i:i + step]).hexdigest() for i in range(0, len(decoded), step)]}


class CompRenderDriverTests(unittest.TestCase):
    def test_glow_two_soft_supports_and_zero_strength_have_exact_synthetic_pixels(self):
        enabled = _glow_pixels()
        # For a single seed of 169, use independent tent weights at x=1,2,3:
        # core is 2/16, 0, 0; halo is 12/256, 8/256, 4/256. Mix 3:1.
        self.assertEqual([_pixel(enabled, 36, x, 12) for x in (18, 19, 20, 21, 22)],
                         [(255, 255, 255), (34, 38, 46), (17, 21, 29), (17, 21, 29), render.BACKGROUND_RGB])
        self.assertEqual(_pixel(enabled, 36, 17, 12), _pixel(enabled, 36, 18, 11))
        self.assertEqual(_pixel(_glow_pixels(core=0), 36, 19, 12), (18, 22, 30))
        self.assertEqual(_pixel(_glow_pixels(halo=2), 36, 21, 12), render.BACKGROUND_RGB)
        self.assertEqual(_glow_pixels(core=1.75, halo=2.01), enabled)
        self.assertEqual(_glow_pixels(strength=0), _glow_pixels(enabled=False))
        self.assertEqual(_glow_pixels(strength=1 / (1 << 18)), _glow_pixels(enabled=False))

    def test_glow_cannot_create_light_from_hidden_or_dark_layers_and_does_not_wrap(self):
        # Scene alpha multiplies the highlight before both kernel spreads.
        half = _glow_pixels(rgba=(224, 224, 224, 128))
        self.assertEqual(_pixel(half, 36, 19, 12), (25, 29, 37))
        self.assertEqual(half, _glow_pixels(matte_alpha=128))
        self.assertEqual(_glow_pixels(matte_alpha=0), _glow_pixels(enabled=False, matte_alpha=0))
        for color in ((255, 255, 255, 0), (80, 80, 80, 255)):
            with self.subTest(color=color):
                self.assertEqual(_glow_pixels(rgba=color), _glow_pixels(enabled=False, rgba=color))
        edge = _glow_pixels(position=(-17.5, 11.5, 0))
        self.assertEqual(_pixel(edge, 36, 1, 0), (34, 38, 46))
        self.assertEqual(_pixel(edge, 36, 0, 1), (34, 38, 46))
        self.assertEqual(_pixel(edge, 36, 35, 0), render.BACKGROUND_RGB)
        self.assertEqual(_pixel(edge, 36, 0, 23), render.BACKGROUND_RGB)
        self.assertEqual(_glow_pixels(position=(-20, 16, 0)), _glow_pixels(enabled=False, position=(-20, 16, 0)))

    def test_glow_scope_and_aggregate_raster_work_fail_before_sampling_or_encoding(self):
        doc, sprites, _, width, height = fixture(60)
        refused = [
            {**doc, "comp_layers": [{**doc["comp_layers"][0], "effects": [_glow_effect(strength=0)]},
                                    *doc["comp_layers"][1:]]},
        ]
        unsupported = [
            {"kind": "direction_blur", "angle_deg": 0, "length_px": 0, "duration_frames": 1},
            {"kind": "rgb_split", "offset_px": 0, "duration_frames": 1},
            {"kind": "grain", "strength": 0},
            {"kind": "letterbox", "height_ratio": 0},
        ]
        refused.extend({**doc, "adjustments": [_glow_effect(strength=0), effect]} for effect in unsupported)
        with patch.object(render, "_rgb_frame") as frame, patch.object(render, "resolve_tool") as tool:
            for i, rejected in enumerate(refused):
                with self.subTest(i=i), self.assertRaisesRegex(render.PreviewError, "Effect is not rendered"):
                    render.render_preview_mp4(_json(rejected), sprites, fps=60, width=width, height=height)
            expensive = {**doc, "duration_ms": 2000, "adjustments": [_glow_effect(16, 32)]}
            self.assertEqual(render._raster_budget(comp_scene.parse_scene(_json(expensive)), 60, 128, 128), 120)
            with self.assertRaisesRegex(render.PreviewError, "glow budget exceeded"):
                render.render_preview_mp4(_json(expensive), sprites, fps=60, width=128, height=128)
            frame.assert_not_called()
            tool.assert_not_called()

    def test_real_glow_changes_rgb_and_encoded_frames_but_never_the_50_60fps_pts(self):
        try:
            for name in ("ffmpeg", "ffprobe"):
                render.resolve_tool(name)
        except FileNotFoundError:
            if os.environ.get("GITHUB_ACTIONS") == "true":
                self.fail("The real glow test requires the gate's FFmpeg and ffprobe")
            self.skipTest("Host has no FFmpeg/ffprobe")
        for fps, count in ((60, 6), (50, 5)):
            width, height, lens, _, _ = PROFILES[fps]
            with self.subTest(fps=fps):
                off = _short_glow_clip(fps, enabled=False)
                self.assertEqual(_short_glow_clip(fps, strength=0), off)
                zero = _glow_clip_proof(off)
                proof = _glow_clip_proof(_short_glow_clip(fps))
                child = subprocess.run([
                    sys.executable, "-B", str(Path(__file__).resolve()), "--fresh-glow", str(fps),
                ], check=True, capture_output=True, timeout=25,
                    env={**os.environ, "PYTHONHASHSEED": "18917", "PYTHONDONTWRITEBYTECODE": "1"})
                self.assertEqual(proof, json.loads(child.stdout))
                for arm in (zero, proof):
                    self.assertEqual(arm["shape"], ["video/mp4", width, height, fps, count])
                    self.assertEqual(arm["pts"], [i * (60_000 // fps) for i in range(count)])
                    self.assertEqual(arm["frame_types"], ["video"] * count)
                    self.assertEqual(arm["decoded_bytes"], width * height * count * 3 // 2)
                    self.assertEqual(len(arm["frame_sha"]), count)
                    self.assertEqual(arm["encoded"], arm["claimed_mp4"])
                    self.assertEqual(len(arm["stream"]), 1)
                    stream = arm["stream"][0]
                    self.assertEqual((stream["codec_type"], stream["codec_name"], stream["pix_fmt"]),
                                     ("video", "h264", "yuv420p"))
                    self.assertEqual((stream["width"], stream["height"]), (width, height))
                    self.assertEqual(Fraction(stream["avg_frame_rate"]), fps)
                    self.assertEqual(Fraction(stream["time_base"]), Fraction(1, 60_000))
                    self.assertEqual(Fraction(stream["duration_ts"], 60_000), Fraction(count, fps))
                for field in ("rgb", "encoded", "decoded"):
                    self.assertNotEqual(proof[field], zero[field])
                self.assertTrue(all(a != b for a, b in zip(proof["frame_sha"], zero["frame_sha"], strict=True)))
                print("FLOW_G7_F2_FAKE_DEEP_GLOW " + json.dumps({
                    "fps": fps, "lens_mm": lens, "size": [width, height], "frames": count,
                    "pts": proof["pts"], "time_base": proof["stream"][0]["time_base"],
                    "video_only": True, "fresh_process_exact": True, "zero_strength_exact": True,
                    "source_rgb_sha256": proof["rgb"], "mp4_sha256": proof["encoded"],
                    "decoded_yuv420p_sha256": proof["decoded"], "no_glow_rgb_sha256": zero["rgb"],
                    "no_glow_mp4_sha256": zero["encoded"], "no_glow_decoded_sha256": zero["decoded"],
                }, sort_keys=True), flush=True)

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
    elif len(sys.argv) == 3 and sys.argv[1] == "--fresh-glow":
        print(json.dumps(_glow_clip_proof(_short_glow_clip(int(sys.argv[2]))), sort_keys=True))
    else:
        unittest.main()
