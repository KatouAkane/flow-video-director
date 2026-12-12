import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from support import example
from scripts import fast_assembler as fa


class TimelineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "studio"
        self.qa = self.root / "qa"
        self.qa.mkdir(parents=True)
        inbox = self.root / "inbox"
        inbox.mkdir()
        self.plan = example("tvc_trailer")
        self.plan["shots"][0]["shot_id"] = "01 片头's"
        self.media = []
        for shot, ext in zip(self.plan["shots"], (".png", ".mp4", ".mp4")):
            media = inbox / (shot["shot_id"] + ext)
            media.touch()
            self.media.append(media)

    def report(self, index, kind, **fields):
        path = self.qa / f"{self.media[index].stem}.{kind}.json"
        path.write_text(json.dumps(fields), encoding="utf-8")
        return path

    def test_manifest_trim_beats_audio_and_draft(self):
        self.report(1, "frames", trim_start_sec=.25, trim_end_sec=2.45)
        self.report(1, "audio", has_audio=True, is_clean_asmr=True, mute_original=False)
        self.report(2, "audio", has_audio=True, is_clean_asmr=False, mute_original=True)
        result = fa.compile_project_timeline(self.plan, self.root, beat_times=[2.10, 4.06])
        manifest = Path(result["manifest_path"])
        self.assertTrue(manifest.read_bytes().startswith(b"ffconcat version 1.0"))
        self.assertEqual(fa.validate_ffconcat_manifest(manifest), self.media)
        entries = manifest.read_text(encoding="utf-8")
        self.assertIn("inpoint 0.250000\noutpoint 2.210000\nduration 1.960000", entries)
        clips = json.loads(Path(result["clips_path"]).read_text(encoding="utf-8"))
        self.assertEqual(clips, result["clips"])
        self.assertEqual([c["start_sec"] for c in clips], [0, 2.1, 4.06])
        self.assertEqual([c["duration_sec"] for c in clips], [2.1, 1.96, 3.94])
        self.assertEqual(clips[1]["asmr_path"], clips[1]["path"])
        self.assertTrue(clips[2]["mute_original"])
        self.assertNotIn("asmr_path", clips[2])
        draft = fa.export_jianying_draft_minimal(self.plan, clips, self.root / "draft")
        data = json.loads((draft / "draft_content.json").read_text(encoding="utf-8"))
        self.assertEqual(data["duration"], 8_000_000)
        self.assertEqual(len(data["materials"]["audios"]), 1)
        self.assertEqual(data["tracks"][2]["segments"][0]["source_timerange"]["start"], 250_000)
        self.assertEqual(data["tracks"][1]["segments"][1]["volume"], 0)

    def test_qa_limit_beats_and_missing_audio(self):
        self.report(1, "frames", trim_start_sec=.1, trim_end_sec=1.)
        timeline = fa.compile_project_timeline(self.plan, self.root, beat_times=[1.9, 3.05])
        second = timeline["clips"][1]
        self.assertEqual(timeline["duration_sec"], 6.9)
        self.assertEqual(second["duration_sec"], .9)
        self.assertEqual(second["source_end_sec"], 1.)
        self.assertTrue(second["mute_original"])
        self.report(1, "frames", trim_start_sec=1, trim_end_sec=1)
        with self.assertRaisesRegex(ValueError, "Empty QA window"):
            fa.compile_project_timeline(self.plan, self.root)

    def test_stale_qa_and_missing_media_block_publication(self):
        path = self.report(1, "audio", has_audio=False, is_clean_asmr=True, mute_original=False)
        os.utime(path, (1000000, 1000000))
        with self.assertRaisesRegex(ValueError, "Stale QA"):
            fa.compile_project_timeline(self.plan, self.root)
        self.media[1].unlink()
        with self.assertRaises(FileNotFoundError):
            fa.compile_project_timeline(self.plan, self.root)
        self.assertFalse((self.root / "work").exists())

    def test_sandbox_rejects_external_music_and_output(self):
        with self.assertRaisesRegex(ValueError, "leaves project"):
            fa.compile_project_timeline(self.plan, self.root, self.root.parent, sandbox=True)
        self.plan["ecosystem_links"] = {"external_bgm_path": "../music.wav"}
        with self.assertRaisesRegex(ValueError, "leaves project"):
            fa.compile_project_timeline(self.plan, self.root, sandbox=True)

    def test_muse_grid_and_no_publish_on_invalid_manifest(self):
        project = self.root / "muse.json"
        project.write_text('{"bpm":90,"audio_path":"mix.wav"}', encoding="utf-8")
        self.plan["shots"][0]["duration_sec"] = 2.1
        timeline = fa.compile_project_timeline(self.plan, self.root, bgm_project=project, sandbox=True)
        self.assertEqual(timeline["clips"][1]["start_sec"], 2)
        self.assertEqual(timeline["audio_path"], str(self.root / "mix.wav"))
        path = Path(timeline["manifest_path"])
        original = path.read_bytes()
        with patch.object(fa, "validate_ffconcat_manifest", side_effect=ValueError("bad cuts")):
            with self.assertRaisesRegex(ValueError, "bad cuts"):
                fa.compile_project_timeline(self.plan, self.root)
        self.assertEqual(path.read_bytes(), original)
        self.assertFalse(list(path.parent.glob(".fvd_tmp_*")))

    @patch.object(fa, "resolve_tool", return_value="ffmpeg")
    def test_render_filters_exclude_dirty_audio_and_fail_atomically(self, _resolver):
        self.report(1, "audio", has_audio=True, is_clean_asmr=True, mute_original=False)
        self.report(2, "audio", has_audio=True, is_clean_asmr=False, mute_original=True)
        timeline = fa.compile_project_timeline(self.plan, self.root)
        dest = self.root / "master.mp4"
        dest.write_bytes(b"original")

        def fail(cmd, check):
            self.assertTrue(check)
            filters = cmd[cmd.index("-filter_complex") + 1]
            self.assertIn(scale, filters)
            self.assertIn("[1:a:0]", filters)
            self.assertNotIn("[2:a:0]", filters)
            self.assertIn("loudnorm=I=-14", filters)
            Path(cmd[-1]).write_bytes(b"partial")
            raise subprocess.CalledProcessError(1, cmd)

        self.assertEqual(self.plan["target_resolution"], "1080p")
        for resolution, scale in (("1080p", "scale=1080:1920"), ("4k", "scale=2160:3840"),
                                  ("720p", "scale=720:1280"), (None, "scale=2160:3840")):
            with self.subTest(resolution=resolution), patch.object(fa.subprocess, "run", side_effect=fail):
                plan = dict(self.plan, target_resolution=resolution)
                if resolution is None:
                    del plan["target_resolution"]
                with self.assertRaises(subprocess.CalledProcessError):
                    fa.assemble_timeline(plan, timeline, dest, prefer_nvenc=False)
                self.assertEqual(dest.read_bytes(), b"original")
                self.assertFalse(list(self.root.glob(".fvd_tmp_*")))

    @patch.object(fa, "resolve_tool", return_value="ffmpeg")
    def test_preview_caps_duration_and_resolution(self, _resolver):
        timeline = fa.compile_project_timeline(self.plan, self.root)

        def encode(cmd, check):
            self.assertIn("scale=720:1280", cmd[cmd.index("-filter_complex") + 1])
            self.assertEqual(cmd[-3:-1], ["-t", "2.000000"])
            Path(cmd[-1]).touch()

        with patch.object(fa.subprocess, "run", side_effect=encode):
            fa.assemble_timeline(self.plan, timeline, self.root / "preview.mp4", preview=True, prefer_nvenc=False)


class UpscaleTests(unittest.TestCase):
    def test_route_blocks_301_and_tiling_is_locked(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, dest = Path(tmp) / "frames", Path(tmp) / "4k"
            src.mkdir()
            for i in range(301):
                (src / f"{i:05}.png").touch()
            with patch.object(fa, "resolve_tool", return_value="realesrgan") as resolve:
                with self.assertRaisesRegex(ValueError, "colab-pack"):
                    fa.upscale_frame_directory(src, dest)
                resolve.assert_not_called()
                with patch.object(fa.subprocess, "run") as run:
                    with self.assertRaisesRegex(ValueError, "Incomplete upscale"):
                        fa.upscale_frame_directory(src, dest, allow_over_300=True)
                    self.assertFalse(dest.exists())
                    cmd = run.call_args.args[0]
                    self.assertEqual(cmd[cmd.index("-t"):cmd.index("-n")], ["-t", "256", "-s", "4"])

    def test_publishes_complete_local_batch(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, dest = Path(tmp) / "frames", Path(tmp) / "4k"
            src.mkdir()
            (src / "0001.png").touch()

            def render(cmd, check):
                self.assertIn("realesr-animevideov3", cmd)
                self.assertTrue(check)
                (Path(cmd[cmd.index("-o") + 1]) / "0001.png").write_bytes(b"frame")

            with patch.object(fa, "resolve_tool", return_value="realesrgan"), \
                    patch.object(fa.subprocess, "run", side_effect=render):
                result = fa.upscale_frame_directory(src, dest, mode="live_wallpaper")
            self.assertEqual(result["target"], "local_5070")
            self.assertEqual((dest / "0001.png").read_bytes(), b"frame")
