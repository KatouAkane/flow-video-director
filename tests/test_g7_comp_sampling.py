"""Pure fixed-frame compositor evidence using only synthetic scenes and PCM."""
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path
import json
import math
import os
import struct
import subprocess
import sys
import unittest

import support  # Registers the current source or installed scripts tree.
from scripts import comp_scene, comp_sampling as sample, stage1
from test_g7_comp_scene import fixture as music_scene

RATE = 48000


def parse(value):
    return comp_scene.parse_scene(json.dumps(value))


def tone(hz, peak, count):
    period = RATE // math.gcd(RATE, hz)
    cycle = struct.pack("<" + "h" * period, *(
        peak if (i * hz) % RATE < RATE // 2 else -peak for i in range(period)))
    return (cycle * ((count + period - 1) // period))[:2 * count]


def native_audio():
    grid = stage1.native_grid({
        "schema": "MuseWish/beat-grid/1", "bpm": 120, "time_sig": "6/8", "duration_ms": 3000,
        "beats": [{"bar": i // 6 + 1, "beat": i % 6 + 1, "ms": 250 * i} for i in range(12)],
        "impact_peaks_ms": [250, 750, 1500],
        "words": [{"text": "星", "reading": "ほし", "start_ms": 250, "end_ms": 750}],
    })
    dry = b"\0\0" * (RATE // 2) + tone(180, 1600, RATE * 3 // 4) + tone(1800, 9600, RATE * 7 // 4)
    bgm = tone(1800, 11000, RATE * 3)
    return grid, sample.AudioCues(RATE, dry, bgm, tuple(grid["impact_peaks_ms"]))


def layer(id_, asset, position=(0, 0, 0), **fields):
    return {"id": id_, "asset": asset, "position": list(position), **fields}


def visual_scene(layers, assets, camera=None):
    return parse({"schema": comp_scene.SCHEMA, "duration_ms": 3000, "seed": 3, "assets": assets,
                  "camera": camera or {"focal_mm": 35, "position": [0, 0, 35]}, "comp_layers": layers})


def sprite(w, h, c):
    return sample.RgbaSprite(w, h, bytes(c) * (w * h))


def rgba_at(raw, width, x, y):
    i = (y * width + x) * 4
    return tuple(raw[i:i + 4])


def witnessed(order):
    scene = parse(music_scene())
    _, audio = native_audio()
    assets = {a.id: sprite(4, 4, (20 * i, 30, 150, 220)) for i, a in enumerate(scene.assets, 1)}
    output = {}
    for frame in order:
        sampled = sample.sample_frame(scene, frame, 60, 40, 24, audio)
        body = json.dumps(asdict(sampled), sort_keys=True, allow_nan=False).encode()
        rgba = sample.reference_rgba(sampled, assets)
        output[str(frame)] = (sha256(body).hexdigest(), sha256(rgba).hexdigest())
    return json.dumps(output, sort_keys=True)


class CompSamplingTests(unittest.TestCase):
    def test_exact_frame_clock_and_bezier_solves_eased_x_not_parameter_time(self):
        def bernstein(a, b, u):
            w = 1 - u
            return sum((0, 3*w*w*u*a, 3*w*u*u*b, u**3))

        easing = (.87, .07, .96, .81)
        x = bernstein(easing[0], easing[2], .25)
        expected = bernstein(easing[1], easing[3], .25)
        self.assertAlmostEqual(sample.cubic_bezier(x, easing), expected, places=12)
        self.assertNotAlmostEqual(sample.cubic_bezier(x, easing), bernstein(easing[1], easing[3], x), places=3)
        self.assertEqual(sample.cubic_bezier(0, easing), 0.0)
        self.assertEqual(sample.cubic_bezier(1, easing), 1.0)
        scene = parse(music_scene())
        for frame, mode in ((44, "normal"), (45, "screen")):
            out = sample.sample_frame(scene, frame, 60, 64, 36)
            title = next(l for l in out.layers if l.id == "copy")
            self.assertEqual((title.blend, title.opacity), (mode, 1))
        self.assertEqual(sample.sample_frame(scene, 0, 60, 64, 36).layers[1].opacity, 0)
        for fps, last in ((24, 71), (30, 89), (50, 149), (60, 179)):
            self.assertEqual(sample.sample_frame(scene, last, fps, 64, 36).frame, last)
            with self.assertRaisesRegex(ValueError, "Invalid frame"):
                sample.sample_frame(scene, last + 1, fps, 64, 36)
        for frame, fps in ((True, 60), (1, 60.0), (-1, 60), (1, 25)):
            with self.subTest(frame=frame, fps=fps), self.assertRaises(ValueError):
                sample.sample_frame(scene, frame, fps, 64, 36)

    def test_35_50_projection_parallax_stable_depth_ties_and_near_plane(self):
        planes = [layer("back", "flat", (0, 0, -300)), layer("top", "flat", (0, 0, 120)),
                  layer("tie", "flat", (0, 0, 120)), layer("clipped", "flat", (0, 0, 639.5))]
        assets = [{"id": "flat", "kind": "rgba"}]
        for dims in ((1280, 720), (720, 1280), (720, 720)):
            camera = {"focal_mm": 35, "position": [20, 0, 640]}
            first = sample.sample_frame(visual_scene(planes, assets, camera), 0, 60, *dims)
            self.assertEqual([p.id for p in first.layers], ["back", "top", "tie"])
            self.assertEqual([p.depth for p in first.layers], [940, 520, 520])
            left, right = first.layers[:2]
            self.assertAlmostEqual(left.center[0], dims[0]/2 - 20 * (35 * dims[0] / 36) / 940)
            self.assertLess(right.center[0], left.center[0])
            self.assertEqual(right.center[1], dims[1]/2)
            camera["focal_mm"] = 50
            long = sample.sample_frame(visual_scene(planes, assets, camera), 0, 60, *dims)
            self.assertAlmostEqual(long.layers[1].scale[0] / right.scale[0], 50/35)
            camera["rotation_deg"] = [0, 20, 0]
            turned = sample.sample_frame(visual_scene(planes, assets, camera), 0, 60, *dims)
            self.assertTrue(all(math.isfinite(v) for p in turned.layers for v in p.center))
            self.assertNotEqual(turned.layers[0].center, long.layers[0].center)

    def test_half_open_6_8_window_activations_and_dry_only_mouth_selector(self):
        grid, audio = native_audio()
        self.assertEqual(grid["downbeat_times_sec"], [0, 1.5])
        self.assertEqual(grid["beat_times_sec"], [i / 4 for i in range(12)])
        self.assertEqual(grid["words"][0]["reading"], "ほし")
        scene = parse(music_scene())
        for fps, ordinals in ((60, (15, 45, 90)), (50, (13, 38, 75))):
            for ordinal in ordinals:
                at = sample.sample_frame(scene, ordinal, fps, 64, 36, audio)
                after = sample.sample_frame(scene, ordinal + 2, fps, 64, 36, audio)
                before = sample.sample_frame(scene, ordinal - 1, fps, 64, 36, audio)
                self.assertEqual(at.peak_age_frames, 0)
                self.assertEqual(at.audio_window, (ordinal * RATE // fps, (ordinal + 1) * RATE // fps))
                self.assertTrue(any(e.effect.kind == "rgb_split" for e in at.adjustments))
                self.assertFalse(any(e.effect.kind == "rgb_split" for e in after.adjustments))
                self.assertFalse(any(e.effect.kind == "rgb_split" for e in before.adjustments))
                self.assertNotEqual(at.shake_px, (0, 0))
        states = [sample.sample_frame(scene, f, 60, 64, 36, audio) for f in (0, 45, 90)]
        self.assertEqual([state.mouth for state in states], ["closed", "half", "open"])
        self.assertLess(states[1].vocal_brightness, states[-1].vocal_brightness)
        self.assertEqual(states[-1], sample.sample_frame(scene, 90, 60, 64, 36, replace(audio, bgm_pcm16=b"")))
        bgm_only = sample.sample_frame(scene, 90, 60, 64, 36, replace(audio, dry_pcm16=b""))
        self.assertEqual((bgm_only.mouth, bgm_only.vocal_rms, bgm_only.peak_age_frames), ("closed", 0, 0))
        for state in states:
            actor = next(p for p in state.layers if p.id == "subject")
            self.assertEqual(actor.asset, "eyes_closed" if actor.blink else "mouth_" + state.mouth)
        values = [sample.sample_frame(scene, f, 60, 64, 36) for f in range(180)]
        self.assertTrue(any(next(p for p in v.layers if p.id == "subject").blink for v in values))
        with self.assertRaisesRegex(ValueError, "Invalid ordered impact"):
            sample.sample_frame(scene, 30, 60, 64, 36, replace(audio, peaks_ms=(750, 250)))
        with self.assertRaisesRegex(ValueError, "Invalid mono PCM"):
            sample.sample_frame(scene, 30, 60, 64, 36, replace(audio, dry_pcm16=b"\0"))

    def test_exact_rgba_sentinels_with_alpha_only_matte_and_stable_author_order(self):
        assets = [{"id": id_, "kind": kind} for id_, kind in (
            ("background", "rgba"), ("title", "rgba"), ("mask", "alpha"), ("petal", "rgba"))]
        planes = [layer("back", "background"),
                  layer("copy", "title", matte={"source_layer": "m", "mode": "inverse_alpha"}),
                  layer("m", "mask"), layer("front", "petal", (5, 0, 0))]
        scene = visual_scene(planes, assets)
        sprites = {"background": sprite(36, 24, (20, 30, 40, 255)),
                   "title": sprite(20, 8, (240, 220, 100, 255)),
                   "mask": sprite(4, 4, (255, 0, 0, 255)), "petal": sprite(2, 2, (5, 245, 7, 255))}
        frame = sample.sample_frame(scene, 0, 60, 36, 24)
        self.assertFalse(frame.layers[2].draw)
        flat = sample.reference_rgba(frame, sprites)
        self.assertEqual(len(flat), 36 * 24 * 4)
        self.assertEqual(rgba_at(flat, 36, 1, 1), (20, 30, 40, 255))
        self.assertEqual(rgba_at(flat, 36, 12, 12), (240, 220, 100, 255))
        self.assertEqual(rgba_at(flat, 36, 18, 12), (20, 30, 40, 255))
        self.assertEqual(rgba_at(flat, 36, 22, 12), (5, 245, 7, 255))
        planes[1]["matte"]["mode"] = "alpha"
        inside = sample.reference_rgba(sample.sample_frame(visual_scene(planes, assets), 0, 60, 36, 24), sprites)
        self.assertEqual(rgba_at(inside, 36, 12, 12), (20, 30, 40, 255))
        self.assertEqual(rgba_at(inside, 36, 18, 12), (240, 220, 100, 255))

    def test_rgba_blends_semitransparency_rotation_and_strict_reference_bounds(self):
        assets = [{"id": id_, "kind": "rgba"} for id_ in ("a", "b")]
        sprites = {"a": sprite(4, 4, (100, 50, 200, 255)), "b": sprite(4, 4, (150, 100, 20, 128))}
        for mode, expected in {"normal": (125, 75, 110), "add": (175, 100, 210),
                               "screen": (146, 90, 202), "multiply": (79, 35, 108)}.items():
            scene = visual_scene([layer("back", "a"), layer("top", "b", blend=mode, rotation_deg=90)], assets)
            frame = sample.sample_frame(scene, 0, 60, 36, 24)
            result = sample.reference_rgba(frame, sprites)
            self.assertEqual(rgba_at(result, 36, 18, 12), (*expected, 255), mode)
            self.assertEqual(rgba_at(result, 36, 0, 0), (0, 0, 0, 0))
        with self.assertRaisesRegex(ValueError, "budget"):
            sample.reference_rgba(replace(frame, width=512, height=512), sprites)
        with self.assertRaisesRegex(ValueError, "Invalid reference projected"):
            sample.reference_rgba(replace(frame, layers=(replace(frame.layers[0], scale=(0, 1)),)), sprites)

    def test_shuffled_direct_and_fresh_interpreter_have_same_state_and_pixels(self):
        frames = [0, 14, 15, 16, 44, 45, 89, 90, 179]
        expected = witnessed(frames)
        self.assertEqual(witnessed(reversed(frames)), expected)
        self.assertEqual(json.loads(witnessed([45]))["45"], json.loads(expected)["45"])
        runner = ("import sys; sys.path.insert(0,sys.argv[1]); "
                  "from test_g7_comp_sampling import witnessed; "
                  "print(witnessed(tuple(map(int,sys.argv[2:]))))")
        proc = subprocess.run([sys.executable, "-B", "-c", runner, str(Path(__file__).parent),
                               *(str(f) for f in [90, 44, 179, 16, 0, 45, 89, 14, 15])],
                              check=True, capture_output=True, text=True, timeout=20,
                              env={**os.environ, "PYTHONHASHSEED": "71"})
        self.assertEqual(proc.stdout.strip(), expected)


if __name__ == "__main__":
    unittest.main()
