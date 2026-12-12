import io
import json
import subprocess
import tempfile
import unittest
import wave
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

from support import example
from scripts import audio_sync, clean_patch, director_cli, fast_assembler, frame_qa, quote_gate


class MediaUpgradeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def cli(self, *args):
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(director_cli.main(list(map(str, args))), 0)
        return json.loads(output.getvalue())

    def test_nano_banana_3_quote_uses_candidate_count(self):
        plan = example("tvc_trailer")
        plan["shots"][0].update(image_model="nano_banana_3", candidates_multiplier=3)
        self.assertEqual(quote_gate.validate_project_plan(plan), [])
        item = quote_gate.estimate_quote(plan)["items"][0]
        self.assertEqual((item["model"], item["flow"]), ("nano_banana_3", 6))

    def test_cli_clean_out_restores_saturated_color_in_both_rings(self):
        raw = np.full((13, 13, 4), 255, np.uint8)
        raw[..., 3] = 0
        raw[1:12, 1:12, 3] = 120
        raw[3:10, 3:10] = [12, 101, 254, 230]
        src, clean = self.root / "raw.png", self.root / "clean.png"
        Image.fromarray(raw).save(src)
        self.assertFalse(frame_qa.audit_cutout_dark_matte(src)["passed"])
        report = self.cli("qa-cutout", "--image", src, "--clean-out", clean)
        self.assertTrue(report["passed"])
        self.assertLessEqual(report["halo_ratio"], .08)
        self.assertEqual(report["dirty_transparent_pixels_zeroed"], 48)
        self.assertEqual(report["fringe_white_pixels_dehaloed"], 72)
        with Image.open(clean) as image:
            pixels = np.asarray(image)
        self.assertTrue((pixels[raw[..., 3] == 120] == [12, 101, 254, 120]).all())
        self.assertTrue((pixels[0] == 0).all())
        np.testing.assert_array_equal(pixels[3:10, 3:10], raw[3:10, 3:10])

    def test_inverse_matte_preserves_straight_alpha_and_resolves_white(self):
        raw = np.array([[[255, 127, 127, 128], [255, 0, 0, 255], [255, 0, 0, 128],
                         [0, 0, 0, 0], [255, 255, 255, 180]]], dtype=np.uint8)
        src, clean = self.root / "input.png", self.root / "result.png"
        Image.fromarray(raw).save(src)
        frame_qa.sanitize_transparent_rgba(src, clean)
        with Image.open(clean) as image:
            pixels = np.asarray(image)
        np.testing.assert_array_equal(pixels[0, 0], [255, 0, 0, 128])
        np.testing.assert_array_equal(pixels[0, 2], raw[0, 2])
        self.assertLess(pixels[0, 4, 1], 215)

    def test_ring_registration_excludes_mark_and_recovers_signed_offsets(self):
        base = np.random.default_rng(4).integers(8, 220, (80, 120, 3), dtype=np.uint8)
        box = (.5, .5, .75, .75)
        core = np.s_[40:60, 60:90]
        for delta in [(-4, 2), (3, -4)]:
            original = np.roll(base, delta, (0, 1)) + 12
            marked = original.copy()
            marked[core] = 255
            fixed = clean_patch.apply_clean_base_patch(marked, base, box, 4, 5)
            np.testing.assert_array_equal(fixed, original)
            zero = clean_patch.apply_clean_base_patch(marked, base, box, 4, 5, max_shift_px=0)
            self.assertFalse(np.array_equal(zero[core], original[core]))
        with self.assertRaises(ValueError):
            clean_patch.apply_clean_base_patch(marked, base, box, max_shift_px=-1)

    def test_ring_tie_keeps_identity(self):
        base = np.full((64, 64, 3), 70, np.uint8)
        # Periodic ring gives identical nonzero variance at every even offset.
        base[::2, ::2] = 100
        base[30:34, 30:34] = 135
        frame = base.copy()
        frame[16:48, 16:48] = 200
        fixed = clean_patch.apply_clean_base_patch(frame, base, (.25, .25, .75, .75), 2, 4)
        np.testing.assert_array_equal(fixed, base)

    @staticmethod
    def frames(levels):
        return [np.full((6, 8, 3), level, np.uint8) for level in levels]

    def test_loop_finds_longest_exact_period_and_keeps_inputs(self):
        frames = self.frames([10, 20, 30, 40, 50, 60, 70, 80, 20, 90])
        loop, report = frame_qa.make_seamless_loop_frames(frames, 5)
        self.assertEqual((report["start_frame"], report["end_frame"]), (1, 8))
        self.assertTrue(report["loop_seamless"])
        self.assertEqual(len(loop), 8)
        self.assertEqual(report["crossfade_frames"], 0)
        continuous = self.frames(range(0, 200, 20))
        loop, report = frame_qa.make_seamless_loop_frames(continuous, 5, 2, 2)
        self.assertEqual(loop[-2][0, 0, 0], 80)
        self.assertEqual(continuous[-2][0, 0, 0], 160)
        self.assertTrue(report["loop_seamless"])
        self.assertEqual(report["seam_mse"], 0.)
        with self.assertRaises(ValueError):
            frame_qa.make_seamless_loop_frames(continuous, 10)

    def test_close_loop_directory_preserves_input(self):
        src, dest = self.root / "raw", self.root / "closed"
        src.mkdir()
        for i, frame in enumerate(self.frames(range(0, 180, 20))):
            Image.fromarray(frame).save(src / f"{i:05d}.png")
        with self.assertRaises(ValueError):
            frame_qa.close_loop_frame_directory(src, src, 6)
        report = self.cli("close-loop", "--frames-dir", src, "--out", dest, "--fps", 6)
        paths = sorted(dest.glob("*.png"))
        self.assertEqual(len(paths), report["frame_count"])
        self.assertEqual(len(paths), 9)
        with Image.open(paths[0]) as first, Image.open(paths[-1]) as last:
            np.testing.assert_array_equal(np.asarray(first), np.asarray(last))
        self.assertFalse(list(dest.glob(".fvd_tmp_*")))

    @staticmethod
    def tone_wav(path, rate, channels):
        mono = np.sin(np.arange(rate) * (2 * np.pi * 440 / rate)) * 24000
        with wave.open(str(path), "wb") as handle:
            handle.setparams((channels, 2, rate, 0, "NONE", ""))
            handle.writeframes(np.repeat(mono, channels).astype("<i2").tobytes())

    def test_cli_qa_audio_native_stereo_wav(self):
        path = self.root / "tone.WAV"
        self.tone_wav(path, 22050, 2)
        with patch.object(fast_assembler, "resolve_tool", side_effect=AssertionError):
            report = self.cli("qa-audio", "--media", path)
        self.assertTrue(report["has_audio"])
        self.assertEqual(report["sample_rate"], 22050)
        self.assertFalse(report["is_clean_asmr"])
        self.assertTrue(report["mute_original"])

    def test_video_decodes_to_temporary_mono_and_cleans_up(self):
        media = self.root / "video.mp4"
        media.touch()

        def decode(cmd, **kwargs):
            i = cmd.index("-i")
            self.assertEqual(cmd[i-4:i], ["-protocol_whitelist", "file", "-f", "mov"])
            self.assertEqual(cmd[cmd.index("-ac")+1], "1")
            self.assertEqual(cmd[cmd.index("-ar")+1], "16000")
            self.tone_wav(cmd[-1], 16000, 1)
            return subprocess.CompletedProcess(cmd, 0)

        with patch.object(fast_assembler, "resolve_tool", return_value="ffmpeg"), \
                patch.object(subprocess, "run", side_effect=decode) as run:
            result = audio_sync.audit_media_asmr_purity(media)
        self.assertTrue(result["mute_original"])
        self.assertFalse(Path(run.call_args.args[0][-1]).exists())

    def test_video_frames_pin_mp4_demuxer_and_protocol(self):
        media = self.root / "shot.MP4"
        media.touch()
        with patch.object(frame_qa, "resolve_tool", return_value="ffmpeg"), \
                patch.object(subprocess, "run") as run:
            frame_qa.extract_video_frames_ffmpeg(media)
        cmd = run.call_args.args[0]
        i = cmd.index("-i")
        self.assertEqual(cmd[i-4:i], ["-protocol_whitelist", "file", "-f", "mov"])

    def test_no_audio_is_distinct_from_video_decode_failure(self):
        media = self.root / "video.mp4"
        media.touch()
        missing = subprocess.CompletedProcess([], 1, stderr=b"Stream map '0:a:0' matches no streams.")
        broken = subprocess.CompletedProcess([], 1, stderr=b"Invalid data found when processing input")
        with patch.object(fast_assembler, "resolve_tool", return_value="ffmpeg"), \
                patch.object(subprocess, "run", side_effect=[missing, broken]):
            report = audio_sync.audit_media_asmr_purity(media)
            self.assertEqual(report, dict(has_audio=False, is_clean_asmr=True, mute_original=False))
            with self.assertRaisesRegex(ValueError, "Audio decode failed"):
                audio_sync.audit_media_asmr_purity(media)
