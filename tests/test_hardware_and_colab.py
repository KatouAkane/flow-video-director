import ast
import contextlib
import io
import json
import os
import runpy
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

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

            # ffconcat with spaces in Windows path works in preview & making-of; rejects remote/non-media/BOM/uppercase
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

            # making-of must also parse .ffconcat inputs through validated _ffmpeg_input_args while keeping still loop
            mk_concat = fa.build_making_of_command(png, manifest, Path(tmp)/"mk.mp4", "16:9")
            self.assertIn("-loop", mk_concat)
            self.assertIn("-f", mk_concat)
            self.assertIn("concat", mk_concat)
            self.assertIn("-safe", mk_concat)
            self.assertEqual(mk_concat[mk_concat.index("-safe")+1], "0")

            mk_before_concat = fa.build_making_of_command(manifest, "after.mp4", Path(tmp)/"mk2.mp4", "16:9")
            self.assertNotIn("-loop", mk_before_concat)
            self.assertIn("concat", mk_before_concat)

            bad_url = Path(tmp) / "bad_url.ffconcat"
            bad_url.write_text("ffconcat version 1.0\nfile 'https://evil.example/x.mp4'\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                fa.validate_ffconcat_manifest(bad_url)
            with self.assertRaises(ValueError):
                fa.build_making_of_command(png, bad_url, Path(tmp)/"mk_bad.mp4")

            txt_file = Path(tmp) / "secret.txt"
            txt_file.write_text("hi", encoding="utf-8")
            bad_ext = Path(tmp) / "bad_ext.ffconcat"
            bad_ext.write_text(f"ffconcat version 1.0\nfile '{txt_file.as_posix()}'\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                fa.validate_ffconcat_manifest(bad_ext)

            # UTF-8 BOM, uppercase directives, and unquoted spaces must be rejected to match FFmpeg concat demuxer
            bom_manifest = Path(tmp) / "bom.ffconcat"
            bom_manifest.write_bytes(b"\xef\xbb\xbf" + f"ffconcat version 1.0\nfile '{png.as_posix()}'\n".encode("utf-8"))
            with self.assertRaisesRegex(ValueError, "BOM"):
                fa.validate_ffconcat_manifest(bom_manifest)

            upper_manifest = Path(tmp) / "upper.ffconcat"
            upper_manifest.write_text(f"ffconcat version 1.0\nFILE '{png.as_posix()}'\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "disallowed directive"):
                fa.validate_ffconcat_manifest(upper_manifest)

            upper_dur = Path(tmp) / "upper_dur.ffconcat"
            upper_dur.write_text(f"ffconcat version 1.0\nfile '{png.as_posix()}'\nDURATION 1.0\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "disallowed directive"):
                fa.validate_ffconcat_manifest(upper_dur)

            unquoted_space = Path(tmp) / "unquoted.ffconcat"
            unquoted_space.write_text(f"ffconcat version 1.0\nfile {png.as_posix()}\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "whitespace"):
                fa.validate_ffconcat_manifest(unquoted_space)

            # Time directives before the first file must be rejected (matches FFmpeg 'duration without file')
            for directive, val in (("duration", "1"), ("inpoint", "0"), ("outpoint", "1")):
                before_file = Path(tmp) / f"{directive}_before_file.ffconcat"
                before_file.write_text(
                    f"ffconcat version 1.0\n{directive} {val}\nfile '{png.as_posix()}'\n",
                    encoding="utf-8",
                )
                with self.assertRaisesRegex(ValueError, f"{directive} without file"):
                    fa.validate_ffconcat_manifest(before_file)

            # Valid FFmpeg time duration syntaxes after file must be accepted
            valid_times = Path(tmp) / "valid_times.ffconcat"
            valid_times.write_text(
                f"ffconcat version 1.0\n"
                f"file '{png.as_posix()}'\nduration 00:00:01.500\n"
                f"file '{png.as_posix()}'\nduration 01:02.5\n"
                f"file '{png.as_posix()}'\nduration 1.\n"
                f"file '{png.as_posix()}'\nduration 1.s\n"
                f"file '{png.as_posix()}'\nduration 00:00:01.\n"
                f"file '{png.as_posix()}'\nduration 1.5s\n"
                f"file '{png.as_posix()}'\nduration 500ms\n"
                f"file '{png.as_posix()}'\nduration 500000us\n"
                f"file '{png.as_posix()}'\nduration 9223372036854.775807\n"
                f"file '{png.as_posix()}'\nduration 9223372036854775807us\n"
                f"file '{png.as_posix()}'\ninpoint 00:00:00.250\noutpoint 00:00:01.000\n",
                encoding="utf-8",
            )
            self.assertEqual(len(fa.validate_ffconcat_manifest(valid_times)), 11)

            # Invalid FFmpeg time syntaxes (including full-width digits and int64 microsecond overflow) must be rejected
            for bad_time in (
                "00:00:60", "00:60:00", ".5", "1.5m", "'00:00:01.500'", "0", "-1",
                "\uff11", "9223372036855", "9223372036854.775808", "9223372036854775808us", "00001:00:00",
            ):
                bad_tm = Path(tmp) / "bad_time.ffconcat"
                bad_tm.write_text(
                    f"ffconcat version 1.0\nfile '{png.as_posix()}'\nduration {bad_time}\n",
                    encoding="utf-8",
                )
                with self.assertRaises(ValueError, msg=f"should reject duration {bad_time}"):
                    fa.validate_ffconcat_manifest(bad_tm)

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

            # mix_original=True with source audio stream -> apad + aloop + amix + combined video filter_complex
            with patch.object(fa.subprocess, "run", return_value=Mock(returncode=0, stdout="0\n")):
                mixed = fa.build_ffmpeg_assemble_command(
                    "in.mp4", dest, "music.wav", prefer_nvenc=False, mix_original=True,
                    fps=50, aspect_ratio="9:16", target_resolution="1080p"
                )
                fc = mixed[mixed.index("-filter_complex")+1]
                self.assertIn("[0:a:0]apad[orig]", fc)
                self.assertIn("aloop=loop=-1:size=2e9[bgm]", fc)
                self.assertIn("[orig][bgm]amix=inputs=2:duration=first:normalize=0", fc)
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

    def test_real_ffmpeg_short_original_mix_and_spaced_making_of(self):
        try:
            ffmpeg = fa.resolve_tool("ffmpeg")
        except FileNotFoundError:
            self.skipTest("ffmpeg unavailable")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sr = 48000

            def write_tone(path: Path, freq: float, dur: float) -> None:
                t = np.arange(int(sr * dur)) / sr
                pcm = (np.sin(2 * np.pi * freq * t) * 12000).astype("<i2")
                with wave.open(str(path), "wb") as w:
                    w.setparams((1, 2, sr, 0, "NONE", "not compressed"))
                    w.writeframes(pcm.tobytes())

            orig_wav = root / "orig_short.wav"
            bgm_wav = root / "bgm_loop.wav"
            write_tone(orig_wav, 440.0, 0.6)
            write_tone(bgm_wav, 880.0, 1.0)

            src_mp4 = root / "src_5s_short_orig.mp4"
            subprocess.run([
                ffmpeg, "-y", "-v", "error",
                "-f", "lavfi", "-i", "color=c=navy:s=320x240:r=25:d=5",
                "-i", str(orig_wav),
                "-map", "0:v:0", "-map", "1:a:0",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                str(src_mp4),
            ], check=True)

            out_mp4 = root / "mixed_5s.mp4"
            cmd = fa.build_ffmpeg_assemble_command(
                src_mp4, out_mp4, bgm_wav, prefer_nvenc=False, mix_original=True
            )
            subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)

            # Decode output video frames to assert full 5.00s video (125 frames @ 25fps)
            vdec = subprocess.run(
                [ffmpeg, "-v", "info", "-i", str(out_mp4), "-map", "0:v:0", "-f", "null", "-"],
                capture_output=True, text=True, check=True,
            )
            frames_line = [ln for ln in vdec.stderr.splitlines() if "frame=" in ln][-1]
            frame_count = int(frames_line.split("frame=")[1].strip().split()[0])
            self.assertEqual(frame_count, 125)

            # Decode audio and verify 440+880 during 0.1-0.5s, and 880 continuing after orig ends (1.5-4.5s)
            dec_wav = root / "decoded.wav"
            subprocess.run(
                [ffmpeg, "-y", "-v", "error", "-i", str(out_mp4), "-ac", "1", "-ar", str(sr), str(dec_wav)],
                check=True,
            )
            with wave.open(str(dec_wav), "rb") as w:
                samples = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(float)
            self.assertGreaterEqual(len(samples) / sr, 4.9)

            def tone_mag(s0: float, s1: float, target_hz: float) -> float:
                seg = samples[int(s0 * sr):int(s1 * sr)]
                freqs = np.fft.rfftfreq(len(seg), 1 / sr)
                mag = np.abs(np.fft.rfft(seg)) / len(seg)
                return float(mag[np.argmin(np.abs(freqs - target_hz))])

            self.assertGreater(tone_mag(0.1, 0.5, 440.0), 1000.0)
            self.assertGreater(tone_mag(0.1, 0.5, 880.0), 1000.0)
            self.assertLess(tone_mag(1.5, 4.5, 440.0), 50.0)
            self.assertGreater(tone_mag(1.5, 4.5, 880.0), 1000.0)

            # Spaced .ffconcat manifest must succeed via assemble --making-of
            spaced = root / "my clip dir"
            spaced.mkdir()
            ref_png = spaced / "ref frame.png"
            clip_png = spaced / "clip 01.png"
            Image.new("RGB", (320, 180), (40, 80, 120)).save(ref_png)
            Image.new("RGB", (320, 180), (180, 120, 40)).save(clip_png)
            manifest = spaced / "shots list.ffconcat"
            manifest.write_text(
                f"ffconcat version 1.0\nfile '{clip_png.as_posix()}'\nduration 1.0\nfile '{clip_png.as_posix()}'\n",
                encoding="utf-8",
            )
            mk_out = root / "making_of_concat.mp4"
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = director_cli.main([
                    "assemble", "--input", str(manifest), "--making-of", str(ref_png),
                    "--aspect-ratio", "16:9", "--out", str(mk_out),
                ])
            self.assertEqual(rc, 0)
            self.assertTrue(mk_out.is_file() and mk_out.stat().st_size > 1000)

            # Cross-check .ffconcat time directives against real local FFmpeg
            dur_before = root / "dur_before.ffconcat"
            dur_before.write_text(
                f"ffconcat version 1.0\nduration 1\nfile '{clip_png.as_posix()}'\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "duration without file"):
                fa.validate_ffconcat_manifest(dur_before)
            ff_before = subprocess.run(
                [ffmpeg, "-v", "error", "-f", "concat", "-safe", "0", "-i", str(dur_before), "-f", "null", "-"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(ff_before.returncode, 0)
            self.assertIn("duration without file", ff_before.stderr.lower())

            hhmmss_manifest = root / "hhmmss.ffconcat"
            hhmmss_manifest.write_text(
                f"ffconcat version 1.0\nfile '{clip_png.as_posix()}'\nduration 00:00:01.500\nfile '{clip_png.as_posix()}'\n",
                encoding="utf-8",
            )
            self.assertEqual(len(fa.validate_ffconcat_manifest(hhmmss_manifest)), 2)
            ff_hhmmss = subprocess.run(
                [ffmpeg, "-v", "error", "-f", "concat", "-safe", "0", "-i", str(hhmmss_manifest), "-f", "null", "-"],
                capture_output=True, text=True,
            )
            self.assertEqual(ff_hhmmss.returncode, 0, ff_hhmmss.stderr)

            # Parity checks on the same valid PNG for trailing decimal, full-width digit, and int64 microsecond bounds
            parity_cases = [
                ("trailing_dot", "1.", True),
                ("int64_max_sec", "9223372036854.775807", True),
                ("fullwidth_one", "\uff11", False),
                ("int64_overflow", "9223372036855", False),
                ("int64_overflow_frac", "9223372036854.775808", False),
            ]
            for label, dur_val, expected_ok in parity_cases:
                p_manifest = root / f"parity_{label}.ffconcat"
                p_manifest.write_text(
                    f"ffconcat version 1.0\nfile '{clip_png.as_posix()}'\nduration {dur_val}\nfile '{clip_png.as_posix()}'\n",
                    encoding="utf-8",
                )
                ff_res = subprocess.run(
                    [ffmpeg, "-v", "error", "-f", "concat", "-safe", "0", "-i", str(p_manifest), "-f", "null", "-"],
                    capture_output=True, text=True, encoding="utf-8",
                )
                if expected_ok:
                    self.assertEqual(len(fa.validate_ffconcat_manifest(p_manifest)), 2, f"Python should accept {label}={dur_val!r}")
                    self.assertEqual(ff_res.returncode, 0, f"FFmpeg should accept {label}={dur_val!r}: {ff_res.stderr}")
                else:
                    with self.assertRaises(ValueError, msg=f"Python should reject {label}={dur_val!r}"):
                        fa.validate_ffconcat_manifest(p_manifest)
                    self.assertNotEqual(ff_res.returncode, 0, f"FFmpeg should reject {label}={dur_val!r}")
