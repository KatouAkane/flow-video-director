"""Real offline Board keyboard/pointer proof for the synthetic scene draft."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from support import ROOT
from scripts import pack_renderer
import test_g4_board_visual as g4_visual
from test_g4_board_visual import js, wait_for

WEB = ROOT / "skills/flow-director/studio_web"
CLI = ROOT / "skills/flow-director/scripts/director_cli.py"
DRAFT = "#flow-scene-draft"


def key(cdp, name, **extras):
    cdp.call("Input.dispatchKeyEvent", {"type": "rawKeyDown", "key": name, **extras})
    cdp.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": name, **extras})


def click(cdp, query):
    point = js(cdp, "(() => {const n=document.querySelector(" + json.dumps(query) + ");"
               "n.scrollIntoView({block:'center'});const r=n.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2};})()")
    cdp.call("Input.dispatchMouseEvent", {**point, "type": "mousePressed", "button": "left", "buttons": 1, "clickCount": 1})
    cdp.call("Input.dispatchMouseEvent", {**point, "type": "mouseReleased", "button": "left", "buttons": 0, "clickCount": 1})


def focus(cdp, query):
    js(cdp, "document.querySelector(" + json.dumps(query) + ").focus()")


def type_number(cdp, query, value):
    focus(cdp, query)
    key(cdp, "a", code="KeyA", modifiers=2, windowsVirtualKeyCode=65)
    cdp.call("Input.insertText", {"text": str(value)})
    key(cdp, "Tab", code="Tab", windowsVirtualKeyCode=9)


def drag_curve(cdp):
    points = js(cdp, r"""(() => {
      const g=document.querySelector('#flow-scene-draft [data-role=curve]');
      g.scrollIntoView({block:'center'});const c=g.querySelector('[data-handle="0"]'),mat=g.getScreenCTM();
      const start=new DOMPoint(+c.getAttribute('cx'),+c.getAttribute('cy')).matrixTransform(mat);
      const end=new DOMPoint(224,73).matrixTransform(mat);
      return [{x:start.x,y:start.y},{x:end.x,y:end.y}];
    })()""")
    start, end = points
    cdp.call("Input.dispatchMouseEvent", {**start, "type": "mousePressed", "button": "left", "buttons": 1, "clickCount": 1})
    cdp.call("Input.dispatchMouseEvent", {**end, "type": "mouseMoved", "button": "left", "buttons": 1})
    cdp.call("Input.dispatchMouseEvent", {**end, "type": "mouseReleased", "button": "left", "buttons": 0, "clickCount": 1})


class SceneDraftBoardTests(unittest.TestCase):
    def test_real_offline_camera_graph_cubic_pointer_keyboard_and_no_persistence(self):
        required = os.environ.get("FLOW_G7_SCENE_DRAFT_REQUIRED") == "1"
        shipped = (WEB / "dist/board.js").read_text(encoding="utf-8")
        if "flow-scene-draft" not in shipped and not required:
            self.skipTest("Graph draft source staged without its canonical Board bytes")
        self.assertIn("flow-scene-draft", shipped)
        browser = next((p for p in ("/usr/bin/google-chrome", "/usr/bin/google-chrome-stable",
                                    "/opt/google/chrome/google-chrome") if Path(p).is_file()), None)
        if not browser and not required:
            browser = pack_renderer.resolve_browser() or shutil.which("chromium")
        if not browser and not required:
            self.skipTest("Packaged Chromium unavailable")
        self.assertTrue(browser, "The scene draft witness requires sandboxed Chromium")
        self.enterContext(patch.dict(os.environ, {"FLOW_BROWSER_BIN": browser}))
        owner = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="flow_scene_draft_fixture_")))
        source, board = owner / "synthetic_project.json", owner / "board.html"
        plan = dict(project_id="synthetic_graph_board", mode="narrative_cut", provider="flow_inbox", aspect_ratio="16:9", fps=60,
                    shots=[dict(shot_id="S01", kind="code_motion_card", duration_sec=3, typography={"headline": "Synthetic"})])
        source.write_text(json.dumps(plan), encoding="utf-8")
        before_source = source.read_bytes()
        rendered = subprocess.run([sys.executable, "-B", str(CLI), "board", "--plan", str(source), "--out", str(board)],
                                  cwd=owner, capture_output=True, timeout=15)
        self.assertEqual(rendered.returncode, 0, rendered.stderr.decode("utf-8"))
        before_board = board.read_bytes()
        checks = "(() => {let keys=null;try{keys=Object.keys(localStorage).sort();}catch{}" \
                 "return [keys,performance.getEntriesByType('resource').filter(x=>/^https?:/.test(x.name)).length];})()"
        fully_verified = 0
        with pack_renderer.browser_transport(board.as_uri()) as cdp:
            for width, height, theme in ((1280, 800, "dark"), (460, 840, "light")):
                with self.subTest(width=width, theme=theme):
                    cdp.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": height,
                             "deviceScaleFactor": 1, "mobile": width < 500})
                    cdp.call("Page.navigate", {"url": board.as_uri() + "?theme=" + theme})
                    wait_for(cdp, f"document.querySelector('{DRAFT}') && document.documentElement.dataset.theme === '{theme}'", "scene draft mounted")
                    self.assertEqual(js(cdp, f"document.querySelectorAll('{DRAFT}').length"), 1)
                    self.assertIn("仅预览/不保存", js(cdp, f"document.querySelector('{DRAFT} summary').textContent"))
                    self.assertFalse(js(cdp, f"document.querySelector('{DRAFT}').open"))
                    before_activity = js(cdp, checks)
                    cdp.call("Page.bringToFront")
                    summary = f"document.querySelector('{DRAFT} summary')"
                    focus(cdp, DRAFT + " summary")
                    self.assertTrue(js(cdp, f"document.hasFocus() && document.activeElement==={summary}"))
                    g4_visual.FlowG4BoardVisual.key(cdp, " ", 32, physical="Space")
                    wait_for(cdp, f"document.querySelector('{DRAFT}').open", "keyboard open")
                    type_number(cdp, '[data-control="frame"]', 126)
                    out = lambda key: js(cdp, f"document.querySelector('{DRAFT} [data-role=frame-readout]').dataset.{key}")
                    self.assertEqual((out("frame"), out("x"), out("eased")), ("126", "1.0000000", "0.125000000"))
                    self.assertEqual(js(cdp, "[...document.querySelectorAll('#flow-scene-draft [data-plane]')].map(p=>p.dataset.plane)"), ["0", "1", "2"])
                    rect = "Number(document.querySelector('#flow-scene-draft [data-plane=\"0\"]').getAttribute('width'))"
                    lens35 = js(cdp, rect)
                    focus(cdp, '[data-control="lens"]')
                    key(cdp, "ArrowDown", code="ArrowDown", windowsVirtualKeyCode=40)
                    self.assertAlmostEqual(js(cdp, rect) / lens35, 50 / 35, places=8)
                    focus(cdp, '[data-control="rate"]')
                    key(cdp, "ArrowDown", code="ArrowDown", windowsVirtualKeyCode=40)
                    self.assertEqual((out("frame"), out("x")), ("105", "1.0000000"))
                    drag_curve(cdp)
                    self.assertNotEqual(out("eased"), "0.125000000")
                    self.assertAlmostEqual(js(cdp, "+document.querySelector('[data-control=x1]').value"), .71, delta=.03)
                    focus(cdp, '[data-control="key"]')
                    key(cdp, "ArrowDown", code="ArrowDown", windowsVirtualKeyCode=40)
                    type_number(cdp, '[data-control="time"]', 2450)
                    self.assertEqual(js(cdp, "+document.querySelector('[data-control=time]').value"), 2450)
                    type_number(cdp, '[data-control="time"]', 0)  # cannot duplicate the preceding key
                    self.assertEqual(js(cdp, "+document.querySelector('[data-control=time]').value"), 2450)
                    type_number(cdp, '[data-control="frame"]', 149)
                    self.assertEqual(out("frame"), "149")
                    self.assertEqual(js(cdp, "document.querySelector('#flow-scene-draft [data-role=planes]').dataset.clipped"), "2")
                    self.assertTrue(js(cdp, f"document.documentElement.scrollWidth<=innerWidth+1 && !document.querySelector('{DRAFT} [data-job],{DRAFT} [data-save],{DRAFT} [data-action]')"))
                    self.assertEqual(js(cdp, checks), before_activity)
                    click(cdp, '[data-control="reset"]')
                    self.assertEqual((out("frame"), out("x")), ("0", "0.0000000"))
                    cdp.call("Page.reload", {"ignoreCache": True})
                    wait_for(cdp, f"!!document.querySelector('{DRAFT}')", "fresh panel")
                    self.assertFalse(js(cdp, f"document.querySelector('{DRAFT}').open"))
                    self.assertEqual(out("frame"), "0")
                    fully_verified += 1
        self.assertEqual(source.read_bytes(), before_source)
        self.assertEqual(board.read_bytes(), before_board)
        if fully_verified == 2:
            print("FLOW_G7_SCENE_DRAFT chromium=true keyboard=true pointer=true invert_x=true exact_frames=true offline=true no_save=true", flush=True)


if __name__ == "__main__":
    unittest.main()
