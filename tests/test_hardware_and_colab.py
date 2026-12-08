import ast
import contextlib
import io
import json
import os
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, patch

from support import ROOT, director_cli, example
from scripts.colab_burst import decide_compute_route, generate_colab_job_bundle
from scripts import fast_assembler as fa


class HardwareTests(unittest.TestCase):
    def test_route_boundaries(self):
        for count, gb, expected in ((300,7.2,"local_5070"), (301,2,"colab_l4"), (240,7.3,"colab_l4"),
                                    (301,21,"colab_l4"), (50,21.1,"colab_a100"), (301,24,"colab_a100")):
            self.assertEqual(decide_compute_route(count, gb)["target"], expected)
        self.assertEqual(decide_compute_route(301, requested_target="local_5070")["target"], "local_5070")

    def test_runner_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"model"
            path.write_bytes(b"ab")
            spec = {"command":[sys.executable, "-c", "pass"], "models":[{"path":str(path),"expected_bytes":2}]}
            runner = Path(generate_colab_job_bundle(spec, tmp)["runner"])
            code = runner.read_text(encoding="utf-8")
            self.assertNotIn("sha256", code.lower())
            guard = next(n for n in ast.parse(code).body if isinstance(n, ast.Try))
            self.assertEqual(ast.unparse(guard.finalbody[-1]), "runtime.unassign()")
            colab = ModuleType("google.colab")
            colab.runtime = Mock()
            with patch.dict(sys.modules, {"google.colab":colab}):
                runpy.run_path(str(runner))
                path.write_bytes(b"bad")
                with self.assertRaisesRegex(ValueError, "size mismatch"):
                    runpy.run_path(str(runner))
            self.assertEqual(colab.runtime.unassign.call_count, 2)

    def test_runner_non_colab_diagnostic(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp)/"should_not_run.txt"
            spec = {"command": [sys.executable, "-c", f"from pathlib import Path; Path({str(marker)!r}).write_text('ran')"]}
            runner = Path(generate_colab_job_bundle(spec, tmp)["runner"])
            with patch.dict(sys.modules, {"google.colab": None}):
                with self.assertRaisesRegex(ImportError, r"google\.colab\.runtime.*runtime\.unassign\(\)"):
                    runpy.run_path(str(runner))
            self.assertFalse(marker.exists())

    def test_colab_pack_validates_command_and_models(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad_specs = (
                {"command": ["", "script.py"]},
                {"command": ["   "]},
                {"command": ["python", "a.py"], "models": "not-a-list"},
                {"command": ["python", "a.py"], "models": [{}]},
                {"command": ["python", "a.py"], "models": [{"path": "", "expected_bytes": 10}]},
                {"command": ["python", "a.py"], "models": [{"path": "/x.bin"}]},
                {"command": ["python", "a.py"], "models": [{"path": "/x.bin", "expected_bytes": -1}]},
                {"command": ["python", "a.py"], "models": [{"path": "/x.bin", "expected_bytes": True}]},
            )
            for spec in bad_specs:
                with self.assertRaises(ValueError):
                    generate_colab_job_bundle(spec, tmp)

    def test_resolver_precedence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"ffmpeg").mkdir()
            portable = root/"ffmpeg/ffmpeg.exe"
            portable.touch()
            override = root/"preferred.exe"
            override.touch()
            with patch.dict(os.environ, FLOW_FFMPEG_BIN=str(override)):
                self.assertEqual(fa.ToolResolver(root).resolve_tool("ffmpeg"), str(override))
                override.unlink()
                self.assertEqual(fa.ToolResolver(root).resolve_tool("ffmpeg"), str(portable))

    @patch.object(fa, "resolve_tool", side_effect=lambda name:name)
    def test_upscale_and_ffconcat_validation(self, resolver):
        with tempfile.TemporaryDirectory() as tmp:
            cmd = fa.build_upscale_command("in", Path(tmp)/"out", mode="live_wallpaper")
            self.assertEqual(cmd[cmd.index("-t"):cmd.index("-t")+4], ["-t","256","-s","4"])
            self.assertIn("realesr-animevideov3", cmd)
            preview = fa.build_upscale_command("in", Path(tmp)/"preview.mp4", preview=True, aspect_ratio="9:16")
            self.assertIn("-y", preview)
            self.assertLess(preview.index("-y"), preview.index("-i"))
            self.assertIn("scale=2160:3840:flags=lanczos,cas=0.4", preview)
            self.assertEqual(preview[preview.index("-t")+1], "2")

            # ffconcat with spaces in Windows path works in preview and rejects remote/non-media entries
            spaced = Path(tmp) / "my clip dir"
            spaced.mkdir()
            png = spaced / "frame 01.png"
            png.write_bytes(b"PNG")
            manifest = spaced / "list.ffconcat"
            manifest.write_text(f"ffconcat version 1.0\nfile '{png.as_posix()}'\nduration 1.0\n", encoding="utf-8")
            prev_concat = fa.build_upscale_command(manifest, Path(tmp)/"p.mp4", preview=True, aspect_ratio="16:9", fps=50)
            self.assertIn("-f", prev_concat)
            self.assertIn("concat", prev_concat)
            self.assertIn("-safe", prev_concat)
            self.assertEqual(prev_concat[prev_concat.index("-r")+1], "50")

            bad_url = Path(tmp) / "bad_url.ffconcat"
            bad_url.write_text("ffconcat version 1.0\nfile 'https://evil.example/x.mp4'\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                fa.validate_ffconcat_manifest(bad_url)

            txt_file = Path(tmp) / "secret.txt"
            txt_file.write_text("hi", encoding="utf-8")
            bad_ext = Path(tmp) / "bad_ext.ffconcat"
            bad_ext.write_text(f"ffconcat version 1.0\nfile '{txt_file.as_posix()}'\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                fa.validate_ffconcat_manifest(bad_ext)

    @patch.object(fa, "resolve_tool", side_effect=lambda name: name)
    def test_assemble_resolution_fps_mix_and_making_of(self, resolver):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)/"out.mp4"
            for status, expected in ((0,"hevc_nvenc"), (1,"libx264")):
                with patch.object(fa.subprocess, "run", return_value=Mock(returncode=status)):
                    command = fa.build_ffmpeg_assemble_command(
                        "in", dest, "music.wav", hevc=True, fps=60, aspect_ratio="16:9", target_resolution="4k"
                    )
                    self.assertIn("-y", command)
                    self.assertLess(command.index("-y"), command.index("-i"))
                    self.assertIn(expected, command)
                    self.assertIn("loudnorm=I=-14:TP=-1.5:LRA=11", command)
                    self.assertEqual(command[command.index("-r")+1], "60")
                    self.assertIn("scale=3840:2160:flags=lanczos", command[command.index("-vf")+1])

            # mix_original=True with source audio stream -> amix + combined video filter_complex
            with patch.object(fa.subprocess, "run", return_value=Mock(returncode=0, stdout="0\n")):
                mixed = fa.build_ffmpeg_assemble_command(
                    "in.mp4", dest, "music.wav", prefer_nvenc=False, mix_original=True,
                    fps=50, aspect_ratio="9:16", target_resolution="1080p"
                )
                fc = mixed[mixed.index("-filter_complex")+1]
                self.assertIn("amix=inputs=2:duration=first", fc)
                self.assertIn("scale=1080:1920:flags=lanczos", fc)
                self.assertEqual(mixed[mixed.index("-r")+1], "50")

            # mix_original=True with silent source -> safe fallback to BGM only
            with patch.object(fa.subprocess, "run", return_value=Mock(returncode=0, stdout="")):
                silent = fa.build_ffmpeg_assemble_command(
                    "silent.mp4", dest, "music.wav", prefer_nvenc=False, mix_original=True
                )
                self.assertNotIn("-filter_complex", silent)
                self.assertIn("1:a:0", silent)

            # _has_audio_stream falls back to ffmpeg when ffprobe is absent
            def no_ffprobe(name):
                if name == "ffprobe":
                    raise FileNotFoundError("no ffprobe")
                return name
            with patch.object(fa, "resolve_tool", side_effect=no_ffprobe):
                with patch.object(fa.subprocess, "run", return_value=Mock(returncode=0)):
                    self.assertTrue(fa._has_audio_stream("voiced.mp4"))
                with patch.object(fa.subprocess, "run", return_value=Mock(returncode=1)):
                    self.assertFalse(fa._has_audio_stream("silent.mp4"))

            cmd_916 = fa.build_making_of_command("frame.png", "after.mp4", dest, "9:16")
            self.assertIn("-y", cmd_916)
            self.assertLess(cmd_916.index("-y"), cmd_916.index("-i"))
            self.assertIn("vstack=shortest=1", cmd_916[cmd_916.index("-filter_complex")+1])
            self.assertEqual(cmd_916[cmd_916.index("-filter_complex")+1].count("fps=50"), 2)
            self.assertIn("-loop", cmd_916)

            # 1:1 square making-of uses 540x1080 side-by-side -> 1080x1080
            cmd_sq = fa.build_making_of_command("frame.png", "after.mp4", dest, "1:1")
            fc_sq = cmd_sq[cmd_sq.index("-filter_complex")+1]
            self.assertIn("scale=540:1080:", fc_sq)
            self.assertIn("hstack=shortest=1", fc_sq)

    def test_draft_timeline_and_duplicate_rejection(self):
        p = example("tvc_trailer")
        p["ecosystem_links"] = {"external_bgm_path":"bgm.wav"}
        clips = [dict(shot_id=s["shot_id"], path="shot.png" if i != 1 else "shot.mp4",
                      is_clean_asmr=i == 1, asmr_path="foley.wav") for i, s in enumerate(p["shots"])]
        with tempfile.TemporaryDirectory() as tmp:
            dest = fa.export_jianying_draft_minimal(p, clips, tmp)
            draft, meta = [json.loads((dest/name).read_text(encoding="utf-8"))
                           for name in ("draft_content.json", "draft_meta_info.json")]
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                fa.export_jianying_draft_minimal(p, clips + [clips[0]], tmp)
            with self.assertRaisesRegex(ValueError, "Unknown"):
                fa.export_jianying_draft_minimal(p, clips + [{"shot_id": "UNPLANNED", "path": "x.mp4"}], tmp)
        self.assertEqual(draft["duration"], 8000000)
        self.assertEqual(meta["draft_id"], draft["id"])
        tracks = draft["tracks"]
        self.assertEqual([len(track["segments"]) for track in tracks], [1,2,1,1])
        self.assertEqual(tracks[0]["segments"][0]["target_timerange"], {"start":2000000, "duration":2000000})
        self.assertEqual(tracks[1]["segments"][1]["target_timerange"]["start"], 4000000)

    def test_cli_commands(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            root = Path(tmp)
            plan = str(ROOT/"schemas/example_live_wallpaper.json")
            spec = root/"job.json"
            spec.write_text(json.dumps({"command":["python","render.py"]}), encoding="utf-8")
            clips = root/"clips.json"
            clips.write_text(json.dumps([{"shot_id":"W01_loop","path":"shot.mp4"}]), encoding="utf-8")
            for argv in (["validate","--plan",plan], ["quote","--plan",plan],
                         ["board","--plan",plan,"--out",str(root/"board.html")],
                         ["export-draft","--plan",plan,"--clips",str(clips),"--out",tmp],
                         ["audio-plan","--duration","1"],
                         ["colab-pack","--job-spec",str(spec),"--out",tmp]):
                self.assertEqual(director_cli.main(argv), 0)
            self.assertEqual(director_cli.main(["validate","--plan",str(spec)]), 2)

            # Verify assemble CLI forwards --resolution, --fps, --mix-original, --hevc
            with patch.object(fa, "build_ffmpeg_assemble_command", return_value=["ffmpeg"]) as mock_build, \
                 patch.object(director_cli.subprocess, "run") as mock_run:
                rc = director_cli.main([
                    "assemble", "--input", "in.mp4", "--out", str(root/"final.mp4"),
                    "--audio", "bgm.wav", "--aspect-ratio", "16:9",
                    "--resolution", "4k", "--fps", "60", "--mix-original", "--hevc", "--cpu"
                ])
                self.assertEqual(rc, 0)
                mock_build.assert_called_once_with(
                    "in.mp4", str(root/"final.mp4"), "bgm.wav",
                    prefer_nvenc=False, hevc=True, fps=60, mix_original=True,
                    aspect_ratio="16:9", target_resolution="4k",
                )
                mock_run.assert_called_once_with(["ffmpeg"], check=True)
