"""Six actual Chromium view modes and a Studio CSP witness for the new panel."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.request import ProxyHandler, build_opener

from support import ROOT
from scripts import pack_renderer, studio_server
from scripts.universe_core import plan_universe
import test_g4_board_visual as g4
from test_g17_universe import synthetic_universe

CLI = ROOT / "skills" / "flow-director" / "scripts" / "director_cli.py"
PANEL = "#flow-universe"


class UniverseBoardTests(unittest.TestCase):
    def _write_project(self, folder, aspect="16:9"):
        project = folder / "project.json"
        data = {"project_id": "g17_synth", "mode": "narrative_cut", "provider": "flow_inbox",
                "aspect_ratio": aspect, "fps": 24,
                "shots": [{"shot_id": "S01", "kind": "code_motion_card", "duration_sec": 3,
                           "typography": {"headline": "Synthetic"}}]}
        project.write_text(json.dumps(data), encoding="utf-8")
        return project

    def test_director_cli_shows_280_cut_timeline_wcag_six_modes(self):
        browser = (os.environ.get("FLOW_BROWSER_BIN") or
                   next((p for p in ("/usr/bin/google-chrome", "/usr/bin/google-chrome-stable",
                                     "/opt/google/chrome/google-chrome") if Path(p).is_file()), None)
                   or pack_renderer.resolve_browser() or shutil.which("chromium"))
        self.assertTrue(browser, "G17 episode timeline acceptance requires real Chromium")
        self.enterContext(patch.dict(os.environ, {"FLOW_BROWSER_BIN": browser}))
        root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="flow_universe_g17_"))).resolve()
        doc = synthetic_universe()
        doc["cuts"][279]["cut_id"] = "cut_" + "W" * 59
        wire = root / "universe.json"
        wire.write_text(json.dumps(doc, allow_nan=False), encoding="utf-8")
        variants = {}
        for index, aspect in enumerate(("16:9", "9:16", "1:1")):
            source = self._write_project(root, aspect)
            board = root / f"director_{index}.html"
            subprocess.run([sys.executable, "-B", str(CLI), "board", "--plan", str(source),
                            "--out", str(board), "--universe", wire.name], cwd=root, check=True,
                           timeout=15, capture_output=True)
            variants[aspect] = board

        selectors = [f"{PANEL} summary", f"{PANEL} .universe-meta span",
                     f"{PANEL} .universe-time", f"{PANEL} .universe-warning"]
        with pack_renderer.browser_transport(variants["16:9"].as_uri()) as cdp:
            for aspect, size in (("16:9", (1280, 720)), ("9:16", (460, 840)), ("1:1", (768, 768))):
                width, height = size
                for theme in ("light", "dark"):
                    with self.subTest(aspect=aspect, theme=theme):
                        cdp.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": height,
                                 "deviceScaleFactor": 1, "mobile": width < 500})
                        cdp.call("Page.navigate", {"url": f"{variants[aspect].as_uri()}?theme={theme}"})
                        g4.wait_for(cdp, f"document.querySelector('{PANEL}') && "
                                        f"document.documentElement.dataset.theme === '{theme}'",
                                    "episode timeline and theme")
                        self.assertFalse(g4.js(cdp, f"document.querySelector('{PANEL}').open"))
                        g4.js(cdp, f"document.querySelector('{PANEL} summary').click()")
                        self.assertTrue(g4.js(cdp, f"document.querySelector('{PANEL}').open"))
                        self.assertEqual(g4.js(cdp, f"document.querySelectorAll('{PANEL} li').length"), 280)
                        self.assertEqual(g4.js(cdp,
                            f"document.querySelectorAll('{PANEL} .universe-warning').length"), 1)
                        self.assertEqual(g4.js(cdp,
                            f"document.querySelectorAll('{PANEL} [data-save],{PANEL} [data-action],"
                            f"{PANEL} [data-job],{PANEL} script,{PANEL} form').length"), 0)
                        measurement = g4.js(cdp, f"({g4.CSSOM})({json.dumps(selectors)})")
                        self.assertEqual(measurement["missing"], 0, measurement)
                        self.assertGreaterEqual(measurement["min"], 4.5, measurement)
                        self.assertTrue(g4.js(cdp, r"""(() => {
                          const box=document.getElementById('flow-universe');
                          const [root,list]=[document.documentElement,box.querySelector('ol')];
                          const panel=box.getBoundingClientRect();
                          return root.scrollWidth<=innerWidth && box.scrollWidth<=box.clientWidth+1
                            && Array.from(list.children).every(node=>{
                              const r=node.getBoundingClientRect();
                              return r.left>=panel.left-1 && r.right<=panel.right+1
                                && node.scrollWidth<=node.clientWidth+1;
                            });
                        })()"""))

    def test_studio_option_keeps_read_only_timeline_and_existing_csp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="flow_universe_studio_"))).resolve()
        source = self._write_project(root)
        episode = plan_universe(synthetic_universe(3))
        with studio_server.create_server(source, root, port=0, universe=episode) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                no_proxy = build_opener(ProxyHandler({}))
                with no_proxy.open(f"http://127.0.0.1:{server.server_port}/", timeout=5) as response:
                    self.assertIn("default-src 'none'", response.headers["Content-Security-Policy"])
                    self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
                    self.assertIn("form-action 'none'", response.headers["Content-Security-Policy"])
                    page = response.read().decode("utf-8")
                self.assertIn('id="flow-universe"', page)
                self.assertIn("W_AXIS_180_CROSSED", page)
                self.assertNotIn("'unsafe-eval'", page)
            finally:
                server.shutdown()
                thread.join(timeout=5)
