"""Focused G17 compositor proofs. G18 four-repository and listening are separate."""
from hashlib import sha256
import json
import os
import subprocess
import unittest

import numpy as np
from PIL import Image

import support
from g18_cut_001_fixture import CHARACTER, RATE, SPEECH, encode, make_fixture
from scripts import anime_compositor as anime
from scripts.fast_assembler import resolve_tool
from scripts.pv_project_assets import PvInputError


def _rgba(frame, size):
    return np.frombuffer(frame, dtype=np.uint8).reshape(size[1], size[0], 3)


def _shot(source, camera=None, *, visible=True, puppet=None, dialogue=None, captures=None):
    size, pin = anime.pin_from_stage(source.screens_json, "blackboard", source.text)
    if size != source.size:
        raise AssertionError(size)
    return anime.prepare_shot(source.puppet_json if puppet is None else puppet,
                              source.dialogue_json if dialogue is None else dialogue,
                              source.captures if captures is None else captures,
                              background_png=source.background_png, foreground_png=source.foreground_png,
                              size=size, camera=camera or anime.CameraMove(), pin=pin if visible else None)


class AnimeCompositorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = make_fixture()

    def test_actor_exposures_hold_exactly_while_camera_moves_on_tick(self):
        static = _shot(self.source)
        moving = _shot(self.source, anime.CameraMove((-18, 1), (21, -4)))
        ordinal = 36
        self.assertEqual(static.pose(ordinal), static.pose(ordinal + 1))
        self.assertEqual(static.pose(ordinal)[0].mouth, "open_a_o")
        self.assertEqual(static.frame(ordinal), static.frame(ordinal + 1))
        self.assertNotEqual(moving.frame(ordinal), moving.frame(ordinal + 1))
        self.assertNotEqual(moving.frame(ordinal + 1), moving.frame(ordinal + 2))
        phases = [name.eye for i in range(0, static.frame_count, 2) for name in static.pose(i)]
        self.assertTrue({"half", "closed", "open"} <= set(phases))
        self.assertGreater(len({static.pose(i)[0].breath for i in range(0, 24, 2)}), 8)
        for start, stop, mode in SPEECH:
            for index in range(start, stop):
                self.assertEqual(static.pose(index)[0].mouth, mode)

    def test_odd_track_start_is_delayed_one_tick_but_audio_not_trimmed(self):
        doc = json.loads(self.source.dialogue_json)
        doc["tracks"][CHARACTER]["mouth_track_24fps"][3:5] = ["open_a_o"] * 2
        shot = _shot(self.source, dialogue=encode(doc))
        self.assertEqual([shot.pose(i)[0].mouth for i in range(3, 7)],
                         ["closed", "open_a_o", "open_a_o", "closed"])
        self.assertEqual(shot.master_pcm, self.source.captures["audio/control.wav"])

    def test_matches_clock_and_cast_no_silent_substitution(self):
        doc = json.loads(self.source.dialogue_json)
        doc["tracks"][CHARACTER]["mouth_track_24fps"].pop()
        with self.assertRaisesRegex(PvInputError, "clock"):
            _shot(self.source, dialogue=encode(doc))
        doc = json.loads(self.source.dialogue_json)
        doc["tracks"][CHARACTER]["mouth_track_24fps"][0] = "unknown"
        with self.assertRaisesRegex(PvInputError, "mouth_state"):
            _shot(self.source, dialogue=encode(doc))
        doc = json.loads(self.source.puppet_json)
        doc["mouth_roi"][2] = 22
        with self.assertRaisesRegex(PvInputError, "invalid_roi"):
            _shot(self.source, puppet=encode(doc))
        missing = {k: v for k, v in self.source.captures.items() if k != "puppet/eye_half.png"}
        with self.assertRaisesRegex(PvInputError, "missing"):
            _shot(self.source, captures=missing)

    def test_wrapping_is_local_and_preserves_matte(self):
        bg = Image.new("RGBA", (40, 40), (230, 120, 33, 255))
        puppet = Image.new("RGBA", bg.size)
        puppet.paste((15, 27, 50, 255), (9, 9, 30, 30))
        without = bg.copy()
        with_wrap = bg.copy()
        anime._wrap(without, puppet, 0.)
        anime._wrap(with_wrap, puppet, .4)
        self.assertEqual(without.getpixel((8, 21)), with_wrap.getpixel((8, 21)))
        self.assertEqual(without.getpixel((19, 20)), with_wrap.getpixel((19, 20)))
        self.assertGreater(with_wrap.getpixel((9, 20))[0], without.getpixel((9, 20))[0])
        self.assertTrue(all(p[3] == 255 for p in with_wrap.getdata()))

    def test_bokeh_disk_has_natural_support_and_keeps_alpha_weighted(self):
        plate = Image.new("RGBA", (19, 19), (255, 255, 255, 0))
        plate.putpixel((9, 9), (210, 121, 40, 255))
        out = anime._disk_blur(plate, 3)
        self.assertEqual(out.getpixel((9, 12))[3], out.getpixel((12, 9))[3])
        self.assertGreater(out.getpixel((9, 12))[3], 0)
        self.assertEqual(out.getpixel((12, 12))[3], 0)
        self.assertLess(out.getpixel((9, 9))[2], out.getpixel((9, 9))[0] // 2)

    def test_corner_pin_retains_bright_vector_text_in_region_for_three_seconds(self):
        cam = anime.CameraMove((-11, 0), (13, 0))
        pinned, bare = _shot(self.source, cam), _shot(self.source, cam, visible=False)
        for i in (0, 24, 48, 72, 95):
            on = _rgba(pinned.frame(i), pinned.size)
            off = _rgba(bare.frame(i), pinned.size)
            delta = np.max(np.abs(on.astype(np.int16) - off), axis=-1)
            ink = (delta > 45) & (on[..., 0] > 190) & (on[..., 1] > 190)
            self.assertGreater(np.count_nonzero(ink[36:108, 141:306]), 100)
            self.assertFalse(np.any(delta[:23, :]))
            self.assertFalse(np.any(delta[113:, :]))

    def test_stage_quad_cannot_be_applied_to_a_different_source_canvas(self):
        _, pin = anime.pin_from_stage(make_fixture(2).screens_json, "blackboard", "SUNSET")
        with self.assertRaisesRegex(PvInputError, "pin_canvas_mismatch"):
            anime.prepare_shot(self.source.puppet_json, self.source.dialogue_json, self.source.captures,
                               background_png=self.source.background_png, size=self.source.size, pin=pin)

    def test_multi_actor_listening_role_keeps_closed_mouth(self):
        doc = json.loads(self.source.puppet_json)
        doc["character_id"] = "listener"
        wire = json.loads(self.source.dialogue_json)
        wire["tracks"]["listener"] = {"mouth_track_24fps": ["closed"] * 96}
        shot = _shot(self.source, puppet=((self.source.puppet_json, anime.ActorPlacement()),
                                          (encode(doc), anime.ActorPlacement((105, 0), .83))),
                     dialogue=encode(wire))
        self.assertEqual([p.mouth for p in shot.pose(32)], ["open_a_o", "closed"])
        self.assertEqual([p.character_id for p in shot.pose(32)], [CHARACTER, "listener"])
        self.assertEqual(len(shot.frame(32)), 320*180*3)

    def test_real_mp4_contains_24fps_causal_picture_and_audible_pcm(self):
        try:
            for tool in ("ffmpeg", "ffprobe"):
                resolve_tool(tool)
        except FileNotFoundError:
            if os.environ.get("GITHUB_ACTIONS") == "true":
                self.fail("Required real FFmpeg/ffprobe were not installed")
            self.skipTest("FFmpeg/ffprobe not installed on host")
        shot = _shot(self.source, anime.CameraMove((-12, 0), (12, 0)))
        film = anime.render_anime(shot)  # independent internal ffprobe checks every video/audio PTS
        self.assertEqual((film.width, film.height, film.fps, film.frame_count), (320, 180, 24, 96))
        self.assertEqual(film.sha256, sha256(film.data).hexdigest())
        decode = subprocess.run([resolve_tool("ffmpeg"), "-v", "error", "-f", "mov", "-i", "pipe:0",
                                 "-map", "0:a:0", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "pipe:1"],
                                input=film.data, capture_output=True, timeout=30, check=True)
        pcm = np.frombuffer(decode.stdout, dtype="<i2")
        self.assertGreaterEqual(len(pcm), 4*RATE-1024)
        self.assertGreater(np.max(np.abs(pcm.astype(np.int32))), 3000)
        self.assertLess(len(pcm), 4*RATE+2048)
