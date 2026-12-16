import base64
import io
import json
import os
import re
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from support import ROOT
from scripts import director_cli, pack_renderer as renderer


class CaptureTransport:
    """Respond to the CDP operations used by render_pack without starting a browser."""
    def __init__(self):
        self.commands = []
        self.frames = []
        self.fail_on = None
        self.paint = lambda frame: (frame, 1, 2)

    def call(self, method, params):
        self.commands.append((method, params))
        if method == "Emulation.setDeviceMetricsOverride":
            self.size = params["width"], params["height"]
            return {}
        if method == "Runtime.evaluate":
            expression = params["expression"]
            if "__configure" in expression:
                value = dict(packId="pack_02_product_launch", aspectRatio="16:9")
            else:
                match = re.fullmatch(r"window.__seekFrame\((\d+), (\d+)\)", expression)
                frame, fps = map(int, match.groups())
                self.frames.append(frame)
                value = dict(frame=frame, fps=fps)
            return {"result": {"value": value}}
        if method == "Page.captureScreenshot":
            if self.frames[-1] == self.fail_on:
                raise OSError("capture failed")
            buf = io.BytesIO()
            Image.new("RGB", self.size, self.paint(self.frames[-1])).save(buf, "PNG")
            return {"data": base64.b64encode(buf.getvalue()).decode()}
        raise AssertionError(method)


class PackRendererTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.out = Path(work.name) / "render"
        self.cdp = CaptureTransport()

    def render(self, **kw):
        return renderer.render_pack("pack_02_product_launch", self.out, width=160, height=90,
                                    start_frame=7, frames=3, transport=self.cdp, **kw)

    def test_frame_seek_capture_and_typography(self):
        result = self.render(config={"headline": '"\\\n片名'}, fps=50)
        self.assertEqual(result["frames"], 3)
        self.assertEqual(result["fps"], 50)
        self.assertEqual(self.cdp.frames, [7, 8, 9])
        self.assertEqual([name for name, _ in self.cdp.commands],
                         ["Emulation.setDeviceMetricsOverride", "Runtime.evaluate"] +
                         ["Runtime.evaluate", "Page.captureScreenshot"] * 3)
        expression = self.cdp.commands[1][1]["expression"]
        self.assertIn("__setRenderMode(true)", expression)
        self.assertIn(json.dumps('"\\\n片名'), expression)
        for i in self.cdp.frames:
            with Image.open(self.out / f"{i:05}.png") as image:
                self.assertEqual(image.size, (160, 90))
                self.assertEqual(image.getpixel((0, 0)), (i, 1, 2))

    def test_failed_capture_preserves_existing_output(self):
        self.out.mkdir()
        existing = self.out / "00007.png"
        existing.write_bytes(b"original")
        self.cdp.fail_on = 8
        with self.assertRaisesRegex(OSError, "capture failed"):
            self.render()
        self.assertEqual(list(self.out.iterdir()), [existing])
        self.assertEqual(existing.read_bytes(), b"original")

    def test_reject_bad_parameters_before_capture(self):
        with self.assertRaises(ValueError):
            self.render(fps=24)
        with self.assertRaises(ValueError):
            self.render(aspect_ratio="1:1")
        with self.assertRaises(ValueError):
            renderer.render_pack("../other", self.out)
        with self.assertRaisesRegex(ValueError, "REDLINE_VIOLATION"):
            renderer.render_pack("pack_01_tvc_macro", ROOT / "forbidden.mp4")
        with patch.dict(os.environ, FLOW_BROWSER_BIN=str(self.out / "absent.exe")):
            with self.assertRaisesRegex(FileNotFoundError, "FLOW_BROWSER_BIN"):
                renderer.resolve_browser()
        self.assertEqual(self.cdp.commands, [])

    def test_local_browser_render_or_missing_browser_diagnostic(self):
        if not renderer.resolve_browser():
            with self.assertRaisesRegex(FileNotFoundError, "FLOW_BROWSER_BIN"):
                renderer.render_pack("pack_01_tvc_macro", self.out, frames=2)
            return
        with redirect_stdout(io.StringIO()) as output:
            code = director_cli.main(["render-pack", "--pack", "pack_01_tvc_macro", "--out", str(self.out),
                                      "--width", "270", "--height", "480", "--start-frame", "48", "--frames", "2"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())["frames"], 2)
        frames = sorted(self.out.glob("*.png"))
        self.assertEqual([p.name for p in frames], ["00048.png", "00049.png"])
        for path in frames:
            with Image.open(path) as image:
                self.assertEqual(image.size, (270, 480))
                self.assertGreater(len(image.convert("RGB").getcolors(270 * 480)), 64)
        self.assertNotEqual(frames[0].read_bytes(), frames[1].read_bytes())

    def render_movie(self):
        return renderer.render_pack("pack_02_product_launch", self.out.with_suffix(".mp4"),
                                    width=160, height=90, start_frame=7, frames=3, transport=self.cdp)

    def test_nvenc_probe_uses_h264_and_only_recovers_encoder_unavailability(self):
        unavailable = b"[h264_nvenc @ 0x123] Cannot load libcuda.so.1\n"
        with patch.object(renderer, "_run_ffmpeg", return_value=(1, unavailable, None)) as run:
            self.assertEqual(renderer._probe_encoder("ffmpeg", 60, 160, 90), "libx264")
        args = run.call_args.args[0]
        self.assertEqual(args[args.index("-c:v") + 1], "h264_nvenc")
        self.assertEqual(args[args.index("-frames:v") + 1], "1")
        self.assertIn("color=size=160x90:rate=60", args)
        self.assertNotIn("hevc_nvenc", args)
        with patch.object(renderer, "_run_ffmpeg", return_value=(1, b"invalid input option", None)):
            with self.assertRaises(subprocess.CalledProcessError):
                renderer._probe_encoder("ffmpeg", 60, 160, 90)
        self.assertTrue(renderer._nvenc_unavailable(b"Unknown encoder 'h264_nvenc'"))
        self.assertTrue(renderer._nvenc_unavailable(b"Encoder 'h264_nvenc' not found"))
        self.assertTrue(renderer._nvenc_unavailable(b"[vost#0:0/h264_nvenc @ 0x123] CUDA_ERROR_NO_DEVICE"))
        self.assertTrue(renderer._nvenc_unavailable(b"[h264_nvenc @ 00002F11] Cannot load nvcuda.dll"))
        self.assertFalse(renderer._nvenc_unavailable(b"Unknown encoder 'libx264'"))
        self.assertTrue(renderer._nvenc_unavailable(b"[vost#0:0 @ 0x123] Unknown encoder 'h264_nvenc'"))
        self.assertFalse(renderer._nvenc_unavailable(b"Cannot open output file /tmp/Unknown encoder 'h264_nvenc'"))
        self.assertFalse(renderer._nvenc_unavailable(unavailable + b"write: No space left on device\n"))

    def test_runtime_nvenc_unavailability_replays_original_interval_once(self):
        codecs = []

        def run(cmd, images=None, **_):
            if images is None:
                return 0, b"", None  # NVENC passed its real-probe boundary in this fault injection.
            codec = cmd[max(i for i, arg in enumerate(cmd) if arg == "-c:v") + 1]
            codecs.append(codec)
            if codec == "h264_nvenc":
                next(images)
                Path(cmd[-1]).write_bytes(b"unpublished partial video")
                return 1, b"[h264_nvenc @ 0x123] No capable devices found\n", BrokenPipeError()
            frame_bytes = list(images)
            self.assertEqual(len(frame_bytes), 3)
            Path(cmd[-1]).write_bytes(b"simulated complete software output")
            return 0, b"", None

        movie = self.out.with_suffix(".mp4")
        movie.write_bytes(b"existing output")
        with patch.object(renderer.fast_assembler, "resolve_tool", return_value="ffmpeg"), \
             patch.object(renderer, "_run_ffmpeg", side_effect=run):
            result = self.render_movie()
        self.assertEqual(codecs, ["h264_nvenc", "libx264"])
        self.assertEqual(self.cdp.frames, [7, 7, 8, 9])
        self.assertEqual(result["codec"], "libx264")
        self.assertEqual(movie.read_bytes(), b"simulated complete software output")
        self.assertEqual(list(movie.parent.iterdir()), [movie])

    def test_unrelated_encoder_and_capture_errors_never_retry_or_publish(self):
        movie = self.out.with_suffix(".mp4")
        movie.write_bytes(b"existing output")
        failure = b"[h264_nvenc @ 0x123] No capable devices found\nwrite: No space left on device\n"
        with patch.object(renderer.fast_assembler, "resolve_tool", return_value="ffmpeg"), \
             patch.object(renderer, "_run_ffmpeg", side_effect=[(0, b"", None), (1, failure, BrokenPipeError())]) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                self.render_movie()
        self.assertEqual(run.call_count, 2)  # probe + one hardware attempt, no software retry
        self.assertEqual(movie.read_bytes(), b"existing output")
        self.assertEqual(list(movie.parent.iterdir()), [movie])

        def broken_capture():
            yield b"first frame"
            raise BrokenPipeError("CDP capture connection closed")

        with self.assertRaisesRegex(BrokenPipeError, "CDP capture connection closed"):
            renderer._feed_pngs(io.BytesIO(), broken_capture())

    def test_real_libx264_stream_has_exact_frames_and_keeps_existing_on_capture_error(self):
        try:
            ffmpeg = renderer.fast_assembler.resolve_tool("ffmpeg")
            ffprobe = renderer.fast_assembler.resolve_tool("ffprobe")
        except FileNotFoundError:
            self.skipTest("Real libx264/ffprobe regression needs locally installed FFmpeg")
        actual_probe = renderer._probe_encoder(ffmpeg, 60, 160, 90)
        self.assertIn(actual_probe, ("h264_nvenc", "libx264"))
        self.cdp.paint = lambda frame: ((32 + (frame - 7) * 80),) * 3
        movie = self.out.with_suffix(".mp4")
        with patch.object(renderer, "_probe_encoder", return_value="libx264"), \
             patch.object(Path, "write_bytes", side_effect=AssertionError("MP4 must stream PNGs, not persist them")):
            result = self.render_movie()
        self.assertEqual(result["codec"], "libx264")
        self.assertEqual(self.cdp.frames, [7, 8, 9])
        info = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-count_frames",
                               "-show_entries", "stream=codec_name,width,height,r_frame_rate,nb_read_frames",
                               "-of", "json", str(movie)], check=True, capture_output=True, timeout=20)
        stream, = json.loads(info.stdout)["streams"]
        self.assertEqual((stream["codec_name"], stream["width"], stream["height"], stream["r_frame_rate"],
                          int(stream["nb_read_frames"])), ("h264", 160, 90, "60/1", 3))
        decoded = subprocess.run([ffmpeg, "-v", "error", "-nostdin", "-i", str(movie), "-map", "0:v:0",
                                  "-pix_fmt", "gray", "-f", "rawvideo", "pipe:1"],
                                 check=True, capture_output=True, timeout=20).stdout
        frame_bytes = 160 * 90
        self.assertEqual(len(decoded), frame_bytes * 3)
        self.assertLess(decoded[frame_bytes // 2] + 40, decoded[frame_bytes + frame_bytes // 2])
        self.assertLess(decoded[frame_bytes + frame_bytes // 2] + 40, decoded[2 * frame_bytes + frame_bytes // 2])
        original = movie.read_bytes()
        self.cdp.fail_on = 8
        with patch.object(renderer, "_probe_encoder", return_value="libx264"):
            with self.assertRaisesRegex(OSError, "capture failed"):
                self.render_movie()
        self.assertEqual(movie.read_bytes(), original)
        self.assertEqual(list(movie.parent.iterdir()), [movie])
        print("FLOW_G4_REAL_LIBX264 " + json.dumps({"codec": stream["codec_name"], "frames": 3,
              "fps": 60, "width": 160, "height": 90, "ordered_gray_decode": True,
              "existing_output_preserved": True, "actual_h264_probe_selection": actual_probe}))
