import base64
import io
import json
import os
import re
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
            Image.new("RGB", self.size, (self.frames[-1], 1, 2)).save(buf, "PNG")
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
