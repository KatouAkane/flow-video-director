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
    def test_upscale_commands(self, resolver):
        with tempfile.TemporaryDirectory() as tmp:
            cmd = fa.build_upscale_command("in", Path(tmp)/"out", mode="live_wallpaper")
            self.assertEqual(cmd[cmd.index("-t"):cmd.index("-t")+4], ["-t","256","-s","4"])
            self.assertIn("realesr-animevideov3", cmd)
            preview = fa.build_upscale_command("in", Path(tmp)/"preview.mp4", preview=True, aspect_ratio="9:16")
            self.assertIn("-y", preview)
            self.assertLess(preview.index("-y"), preview.index("-i"))
            self.assertIn("scale=2160:3840:flags=lanczos,cas=0.4", preview)
            self.assertEqual(preview[preview.index("-t")+1], "2")

    @patch.object(fa, "resolve_tool", return_value="ffmpeg")
    def test_assemble_and_making_of(self, resolver):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)/"out.mp4"
            for status, expected in ((0,"hevc_nvenc"), (1,"libx264")):
                with patch.object(fa.subprocess, "run", return_value=Mock(returncode=status)):
                    command = fa.build_ffmpeg_assemble_command("in", dest, "music.wav", hevc=True)
                    self.assertIn("-y", command)
                    self.assertLess(command.index("-y"), command.index("-i"))
                    self.assertIn(expected, command)
                    self.assertIn("loudnorm=I=-14:TP=-1.5:LRA=11", command)
            cmd = fa.build_making_of_command("frame.png", "after.mp4", dest, "9:16")
            self.assertIn("-y", cmd)
            self.assertLess(cmd.index("-y"), cmd.index("-i"))
            self.assertIn("vstack=shortest=1", cmd[cmd.index("-filter_complex")+1])
            self.assertEqual(cmd[cmd.index("-filter_complex")+1].count("fps=50"), 2)
            self.assertIn("-loop", cmd)

    def test_draft_timeline(self):
        p = example("tvc_trailer")
        p["ecosystem_links"] = {"external_bgm_path":"bgm.wav"}
        clips = [dict(shot_id=s["shot_id"], path="shot.png" if i != 1 else "shot.mp4",
                      is_clean_asmr=i == 1, asmr_path="foley.wav") for i, s in enumerate(p["shots"])]
        with tempfile.TemporaryDirectory() as tmp:
            dest = fa.export_jianying_draft_minimal(p, clips, tmp)
            draft, meta = [json.loads((dest/name).read_text(encoding="utf-8"))
                           for name in ("draft_content.json", "draft_meta_info.json")]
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
