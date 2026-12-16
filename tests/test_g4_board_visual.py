"""Actual Flow G4 board acceptance on synthetic files and loopback only."""
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from PIL import Image

from support import ROOT, example
from scripts import fast_assembler, pack_renderer, quote_gate, studio_server


CLI = ROOT / "skills" / "flow-director" / "scripts" / "director_cli.py"
VIEWPORTS = ((1280, 800), (460, 840))
THEMES = ("dark", "light")
NORMAL_TEXT = (".monitor .eyebrow", ".anchor-readout", "[data-onion]",
               ".onion-tools output", ".cuts button", ".stamp", "#progress",
               ".inspector dt", ".inspector label")
CSSOM = r"""
(selectors) => {
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = 1;
  const ctx = canvas.getContext('2d', {willReadFrequently:true});
  const rgba = value => {
    ctx.clearRect(0,0,1,1); ctx.fillStyle='#010203'; ctx.fillStyle=value;
    ctx.fillRect(0,0,1,1);
    return Array.from(ctx.getImageData(0,0,1,1).data, x=>x/255);
  };
  const over = (fg,bg) => [...[0,1,2].map(i=>fg[i]*fg[3]+bg[i]*(1-fg[3])),1];
  const luma = rgb => rgb.slice(0,3).map(x=>x<=.04045?x/12.92:((x+.055)/1.055)**2.4)
      .reduce((s,x,i)=>s+x*[.2126,.7152,.0722][i],0);
  const ratio = node => {
    const lineage=[];
    for (let parent=node;parent;parent=parent.parentElement) lineage.unshift(parent);
    let bg=[1,1,1,1];
    for (const parent of lineage) {
      const css=getComputedStyle(parent);
      if (css.backgroundImage!=='none'||Number(css.opacity)!==1) return null;
      bg=over(rgba(css.backgroundColor),bg);
    }
    const fg=over(rgba(getComputedStyle(node).color),bg);
    const base=luma(bg), text=luma(fg);
    return (Math.max(base,text)+.05)/(Math.min(base,text)+.05);
  };
  const groups=selectors.map(q=>[...document.querySelectorAll(q)]
    .filter(n=>n.getClientRects().length&&!n.closest('[hidden]')&&getComputedStyle(n).visibility==='visible')
    .map(ratio));
  const values=groups.flat().filter(r=>r!==null);
  const main=document.querySelector('main'), modal=document.querySelector('dialog');
  const bounds=modal.getBoundingClientRect();
  return {theme:document.documentElement.dataset.theme, viewport:[innerWidth,innerHeight],
          min:values.length?Math.min(...values):null, measured:values.length,
          missing:groups.filter(group=>!group.length||group.includes(null)).length,
          widthFits:document.documentElement.scrollWidth<=innerWidth&&main.scrollWidth<=main.clientWidth+1,
          modalFits:!modal.open||(bounds.left>=0&&bounds.right<=innerWidth+1
                                  &&bounds.top>=0&&bounds.bottom<=innerHeight+1)};
}
"""


def js(cdp, expression):
    return pack_renderer.evaluate(cdp, expression)


def wait_for(cdp, expression, label):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        try:
            if result := js(cdp, expression):
                return result
        except OSError as exc:
            if "execution context" not in str(exc).lower():
                raise
        time.sleep(.05)
    raise AssertionError(f"Synthetic browser state was not shown: {label}")


def fixture(root, target=.500390625, *, high=False):
    plan = example("narrative_cut")
    plan["project_id"] = "g4_visual_synthetic"
    plan["title"] = "Synthetic Flow G4"
    plan["aspect_ratio"] = "16:9"
    plan["narrative_arc_lock"].update(target_anchor_norm=[target, .382], max_zoom=1.125)
    if high:
        extra = [deepcopy(shot) for shot in plan["shots"][1:]]
        for index, shot in enumerate(extra, 5):
            shot["shot_id"] = f"S{index:02}"
        plan["shots"].extend(extra)
        for shot in plan["shots"][1:]:
            shot["candidates_multiplier"] = 4
    for index, shot in enumerate(plan["shots"]):
        if not (high and index == 1):
            shot["arc_anchor_norm"] = [.52, .1]
        filename = f"ref_{index}.png"
        shot["start_ref_image"] = filename
        if index == 1:
            shot.update(clean_base_image=filename, watermark_box_norm=[.86, .88, .995, .995])
        Image.new("RGB", (160, 90), "#335588" if index % 2 else "#cc9944").save(root / filename)
    source = root / "video_project.json"
    studio_server.dump(source, plan)
    return plan, source


class QuietStudioHandler(studio_server.StudioHandler):
    def log_message(self, *_):
        pass

    def handle_request(self):
        self.server.synthetic_routes.append((self.command, urlsplit(self.path).path))
        return super().handle_request()


class FlowG4BoardVisual(unittest.TestCase):
    def setUp(self):
        self.required = os.environ.get("FLOW_G4_VISUAL_REQUIRED") == "1"
        required = self.required
        browser = (next((name for name in ("/usr/bin/google-chrome", "/usr/bin/google-chrome-stable",
                                           "/opt/google/chrome/google-chrome")
                         if Path(name).is_file()), None) if required else pack_renderer.resolve_browser())
        if not required and browser is None:
            browser = shutil.which("google-chrome") or shutil.which("chromium")
        if not browser:
            if required:
                self.fail("Packaged sandboxed Chromium is required for G4 visual acceptance")
            self.skipTest("Chromium not installed; G4 visual acceptance was not verified here")
        self.enterContext(patch.dict(os.environ, {"FLOW_BROWSER_BIN": browser}))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="flow_g4_visual_")))

    def export(self, target):
        _, source = fixture(self.root, target)
        out = self.root / "director_board.html"
        run = subprocess.run([sys.executable, "-B", str(CLI), "board", "--plan", str(source),
                              "--out", str(out)], cwd=self.root, timeout=15, capture_output=True)
        self.assertEqual(run.returncode, 0, "Actual offline board CLI failed")
        return out.as_uri()

    def viewport(self, cdp, width, height):
        cdp.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": height,
                 "deviceScaleFactor": 1, "mobile": width < 500})

    def measurement(self, cdp, mode, selectors, theme, width, height):
        # Flush the theme's new computed styles before waiting out its 140ms transitions.
        js(cdp, "getComputedStyle(document.querySelector('[data-onion]')).color")
        time.sleep(.18)
        report = js(cdp, "(" + CSSOM + ")(" + json.dumps(selectors) + ")")
        with self.subTest(mode=mode, theme=theme, viewport=(width,height)):
            self.assertEqual(report["theme"], theme)
            self.assertEqual(report["viewport"], [width,height])
            self.assertEqual(report["missing"], 0)
            self.assertTrue(report["widthFits"])
            self.assertTrue(report["modalFits"])
            self.assertIsNotNone(report["min"])
            self.assertGreaterEqual(report["min"], 4.5)
            print("FLOW_G4_VISUAL " + json.dumps({"mode":mode, **report}, sort_keys=True), flush=True)

    def measurements(self, cdp, mode, selectors, *, modal=False):
        for width, height in VIEWPORTS:
            self.viewport(cdp, width, height)
            for theme in THEMES:
                if modal:
                    js(cdp, "window.__setTheme(" + json.dumps(theme) + ")")
                else:
                    js(cdp, "if(document.documentElement.dataset.theme!==" + json.dumps(theme)
                       + ")document.querySelector('#theme-toggle').click()")
                self.measurement(cdp, mode, selectors, theme, width, height)

    def no_remote(self, cdp, *, studio):
        result = js(cdp, r"""(() => {
          const all = performance.getEntriesByType('resource').map(r=>new URL(r.name,location.href));
          const remote = all.filter(u=>['http:','https:','file:'].includes(u.protocol)
                              && (location.protocol==='file:'||u.origin!==location.origin)).length;
          const state=document.querySelector('script[type="application/json"]#flow-board-state');
          const token=document.querySelector('meta[name="flow-token"]').content;
          return {remote, localApi:all.filter(u=>u.origin===location.origin&&u.pathname.startsWith('/api/')).length,
                  scripts:document.querySelectorAll('script:not([type])').length,
                  externalTags:document.querySelectorAll('script[src],link[rel=stylesheet],iframe').length,
                  inlineStudio:state ? JSON.parse(state.textContent).studio : null,
                  hasMetaToken:!!token, leaksInlineToken:!!(state && token && state.textContent.includes(token)),
                  localImage:!!document.querySelector('.screen img[src^="data:image/jpeg;"]')};
        })()""")
        self.assertEqual(result["remote"], 0)
        self.assertEqual(result["scripts"], 1)
        self.assertEqual(result["externalTags"], 0)
        self.assertIs(result["inlineStudio"], studio)
        self.assertIs(result["hasMetaToken"], studio)
        self.assertFalse(result["leaksInlineToken"])
        self.assertTrue(result["localImage"])
        self.assertEqual(result["localApi"] > 0, studio)

    def drag_arc(self, cdp):
        self.viewport(cdp, *VIEWPORTS[0])
        start = js(cdp, r"""(() => {
          const svg=document.querySelector('#shot-2 .overlay'), pin=svg.querySelector('.pin');
          svg.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});
          const p=new DOMPoint(Number(pin.getAttribute('cx')),Number(pin.getAttribute('cy')))
            .matrixTransform(svg.getScreenCTM());
          return {x:p.x,y:p.y};
        })()""")
        def endpoint():
            # Reading layout after the prior event accounts for wrap/scroll in the live flex HUD.
            return js(cdp, r"""(() => {
              const svg=document.querySelector('#shot-2 .overlay');
              const p=new DOMPoint(512,252).matrixTransform(svg.getScreenCTM());
              return {x:p.x,y:p.y};
            })()""")
        cdp.call("Input.dispatchMouseEvent", {"type":"mousePressed", "button":"left",
                 "buttons":1, "clickCount":1, **start})
        for _ in range(3):
            cdp.call("Input.dispatchMouseEvent", {"type":"mouseMoved", "button":"left",
                     "buttons":1, **endpoint()})
        cdp.call("Input.dispatchMouseEvent", {"type":"mouseReleased", "button":"left",
                 "buttons":0, "clickCount":1, **endpoint()})
        pin = js(cdp, r"""['cx','cy'].map(axis=>Number(
          document.querySelector('#shot-2 .pin').getAttribute(axis)))""")
        self.assertAlmostEqual(pin[0], 512, delta=.01)
        self.assertAlmostEqual(pin[1], 252, delta=.01)

    def check_onion_and_patch(self, cdp):
        path = 'article[data-shot-card="S02"] '
        js(cdp, f"document.querySelector({json.dumps(path + '[data-onion]')}).click()")
        wait_for(cdp, "document.querySelector('#shot-2 .onion-skin').naturalWidth>0", "prior offline image")
        result = js(cdp, r"""(() => {
          const card=document.querySelector('#shot-2'), previous=document.querySelector('#shot-1 .screen img');
          const slider=card.querySelector('[data-opacity]'), onion=card.querySelector('.onion-skin');
          slider.value='63'; slider.dispatchEvent(new Event('input',{bubbles:true}));
          return !onion.hidden && onion.src===previous.src && onion.style.opacity==='0.63'
              && card.querySelector('.onion-tools output').textContent==='63%';
        })()""")
        self.assertTrue(result)
        js(cdp, "document.querySelector('#shot-2 [data-onion]').click()")
        self.assertTrue(js(cdp, "document.querySelector('#shot-2 .onion-skin').hidden"))
        cdp.call("Page.bringToFront")
        patch_button = "document.querySelector('#shot-2 [data-hud=patch]')"
        js(cdp, f"{patch_button}.focus()")
        self.assertTrue(js(cdp, f"document.activeElement==={patch_button}"))
        self.key(cdp, " ", 32, physical="Space")
        wait_for(cdp, "document.querySelector('#shot-2 .monitor').dataset.mode==='patch'", "Space enters patch mode")
        self.assertEqual(js(cdp, f"{patch_button}.getAttribute('aria-pressed')"), "true")
        self.assertTrue(js(cdp, "document.querySelector('#shot-2 .ring-count').textContent.endsWith('px²')"))
        self.measurements(cdp, "patch", ("#shot-2 .legend", "#shot-2 .ring-count", "#shot-2 .coordinates"))

    @staticmethod
    def key(cdp, key, code, *, physical=None):
        for phase in ("rawKeyDown", "keyUp"):
            cdp.call("Input.dispatchKeyEvent", {"type":phase, "key":key, "code":physical or key,
                     "windowsVirtualKeyCode":code, "nativeVirtualKeyCode":code})

    @staticmethod
    def dialog(cdp, accept):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                cdp.call("Page.handleJavaScriptDialog", {"accept": accept})
                return
            except OSError as exc:
                if "no dialog is showing" not in str(exc).lower():
                    raise
                time.sleep(.05)
        raise AssertionError("Expected a real Gate 0 browser confirmation dialog")

    def approval(self, cdp, source, server):
        approve = "document.querySelector('[data-action=approve]')"
        wait_for(cdp, "document.body.classList.contains('studio') && document.body.dataset.high==='1'", "Gate 0")
        original = source.read_bytes()
        cdp.call("Page.enable")
        js(cdp, f"setTimeout(()=>{approve}.click(),50)")
        self.dialog(cdp, True)
        self.dialog(cdp, False)
        self.assertTrue(js(cdp, f"!{approve}.disabled"))
        self.assertTrue(source.read_bytes() == original, "Dismissal changed the synthetic project")
        self.assertEqual(server.synthetic_routes.count(("POST", "/api/approve")), 0)
        js(cdp, f"setTimeout(()=>{approve}.click(),50)")
        self.dialog(cdp, True)
        self.dialog(cdp, True)
        wait_for(cdp, f"document.body.classList.contains('studio') && {approve}.disabled"
                 " && document.querySelector('.stamp').classList.contains('ok')", "saved Gate 0")
        self.assertTrue(studio_server.load(source)["quote_budget"]["approved_by_user"])
        self.assertTrue(studio_server.load(source)["quote_budget"]["double_confirmed"])
        self.assertEqual(server.synthetic_routes.count(("POST", "/api/approve")), 1)
        print("FLOW_G4_VISUAL_GATE0 dialogs=4 post=1 synthetic=true", flush=True)

    def test_actual_offline_export_geometry_and_both_themes(self):
        for index,(target,crop) in enumerate(((.500390625,96.8888888888889),(.501171875,95.1111111111111))):
            with pack_renderer.browser_transport(self.export(target)) as cdp:
                wait_for(cdp, "typeof window.__setTheme==='function'", "compiled offline board")
                x = js(cdp, "Number(document.querySelector('#shot-1 .crop').getAttribute('x'))")
                self.assertAlmostEqual(x, crop, places=8, msg=f"half-even case {index}")
                if index == 0:
                    self.measurements(cdp, "offline", NORMAL_TEXT)
                    self.drag_arc(cdp)
                    self.check_onion_and_patch(cdp)
                    self.no_remote(cdp, studio=False)
        print("FLOW_G4_VISUAL_HUD ties=2 real_drag=true onion=true", flush=True)

    def test_actual_tokened_loopback_approval_and_qa(self):
        plan,source = fixture(self.root, high=True)
        self.assertGreater(quote_gate.estimate_quote(plan)["total_flow_credits"], 200)
        self.assertEqual(plan["shots"][1]["arc_anchor_norm"], [.47, .39, .2])
        sid = plan["shots"][1]["shot_id"]
        inbox = self.root / "inbox"
        inbox.mkdir(exist_ok=True)
        ffmpeg = fast_assembler.resolve_tool("ffmpeg")
        if not (Path(ffmpeg).is_file() or shutil.which(ffmpeg)) and not self.required:
            self.skipTest("FFmpeg not installed; real Gate 2 was not verified here")
        run = subprocess.run([ffmpeg,"-hide_banner","-loglevel","error","-nostdin","-y","-f","lavfi",
                              "-i","color=c=blue:s=192x108:r=24:d=3","-an","-c:v","libx264",
                              "-pix_fmt","yuv420p",str(inbox / (sid + ".mp4"))],
                             timeout=20,capture_output=True)
        self.assertEqual(run.returncode, 0, "Synthetic FFmpeg fixture failed")
        server = studio_server.create_server(source, self.root, 0)
        server.RequestHandlerClass = QuietStudioHandler
        server.synthetic_routes = []
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        address = "http://127.0.0.1:" + str(server.server_port) + "/"
        with pack_renderer.browser_transport(address) as cdp:
            self.approval(cdp, source, server)
            wait_for(cdp, "document.querySelector('#shot-2').dataset.mediaKey", "media layout ready")
            self.drag_arc(cdp)
            save = "document.querySelector('#shot-2 [data-arc-save]')"
            js(cdp, f"{save}.click()")
            wait_for(cdp, f"!{save}.disabled && document.querySelector('#job-bar progress').value===100",
                     "radius-aware arc save")
            self.assertEqual(server.studio.job()["action"], "arc-lock")
            saved_anchor = studio_server.load(source)["shots"][1]["arc_anchor_norm"]
            self.assertEqual(len(saved_anchor), 3)
            self.assertAlmostEqual(saved_anchor[0], .4, places=5)
            self.assertAlmostEqual(saved_anchor[1], .35, places=5)
            self.assertEqual(saved_anchor[2], .2)
            audit = "document.querySelector('#shot-2 [data-audit]')"
            sheet = "document.querySelector('#shot-2 [data-sheet]')"
            wait_for(cdp, f"!{audit}.disabled && document.querySelector('#shot-2').dataset.mediaKey", "ready audit")
            js(cdp, f"{audit}.click()")
            wait_for(cdp, f"!{sheet}.hidden && document.querySelector('#job-bar progress').value===100", "real QA job")
            self.assertEqual(server.synthetic_routes.count(("POST", "/api/job")), 2)
            self.assertEqual(server.studio.job()["action"], "qa")
            self.assertEqual(server.studio.job()["status"], "succeeded")
            self.measurements(cdp, "studio", NORMAL_TEXT + ("#shot-2 .qa .readings", "#job-bar output"))
            js(cdp, f"{sheet}.click()")
            wait_for(cdp, "document.querySelector('#modal').open && document.querySelector('#modal img').naturalWidth>0",
                     "12-frame contact-sheet lightbox")
            self.assertTrue((self.root / "qa" / (sid + "_contact_sheet.jpg")).is_file())
            self.measurements(cdp, "sheet", ("#modal[open] #modal-title",), modal=True)
            self.no_remote(cdp, studio=True)
            self.key(cdp, "Escape", 27)
            wait_for(cdp, "!document.querySelector('#modal').open", "Escape closes modal")
        print("FLOW_G4_VISUAL_GATE2 real_job=true lightbox=true escape=true radius_retained=true", flush=True)
