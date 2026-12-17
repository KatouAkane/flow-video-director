"""Synthetic two-shot transactions and real Chromium read/edit/reopen checks."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import support
from scripts import director_board, pack_renderer, quote_gate, studio_server
from test_g4_board_visual import CSSOM, js, wait_for
from test_g7_f1_board_local_controls import QuietHandler
from test_g7_scene_draft_board import DRAFT, click, drag_curve, focus, key, type_number

ROUTE = "/api/scene-motion"
READY = "document.querySelector('[data-motion=save]')?.disabled===false"


class SceneMotionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="flow_motion_")))
        self.source = self.root / "synthetic.json"
        self.plan = dict(project_id="synthetic_motion", mode="narrative_cut", provider="flow_inbox",
                         aspect_ratio="16:9", fps=60, quote_budget=dict(approved_by_user=False),
                         shots=[dict(shot_id=sid, kind="code_motion_card", duration_sec=duration,
                                     typography=dict(headline="Synthetic")) for sid, duration in (("A", 3), ("B", 1.25))])
        studio_server.dump(self.source, self.plan)
        server = self.server = self.enterContext(studio_server.create_server(self.source, self.root, 0))
        server.RequestHandlerClass = QuietHandler
        server.synthetic_routes = []
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 2)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_port}"

    def call(self, data, method="POST", path=ROUTE, *, origin=True, token=True):
        headers = {"Content-Type": "application/json"}
        if origin:
            headers["Origin"] = self.base if origin is True else origin
        if token:
            headers["X-Flow-Token"] = self.server.studio.token
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            body = data if isinstance(data, bytes) else json.dumps(data).encode()
            conn.request(method, path, body, headers)
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def review(self, sid):
        status, value = self.call(dict(shot_id=sid))
        self.assertEqual(status, 200)
        self.assertIs(value.pop("saved"), False)
        return value

    def test_origin_token_schema_and_no_unrelated_patch(self):
        before = self.source.read_bytes()
        data = self.review("B")
        self.assertEqual(data["keys"][2]["ms"], 1250)
        for options in (dict(origin=False), dict(origin="null"), dict(token=False)):
            self.assertEqual(self.call(data, "PATCH", **options)[0], 403)
        self.assertEqual(self.call({}, "PATCH", "/api/approve")[0], 404)
        self.assertEqual(self.call(dict(shot_id="absent"))[0], 404)
        self.assertEqual(self.call(b'{"shot_id":"A","shot_id":"B"}')[0], 400)
        self.assertEqual(self.call(data)[0], 400)
        self.assertEqual(self.call(dict(data, shot_id="A"), "PATCH")[0], 409)
        with self.server.studio.lock:
            self.assertEqual(self.call(data, "PATCH")[0], 409)
        for extra in (dict(path="output"), dict(approved_by_user=True), dict(focal_mm=40), dict(preview_fps=True)):
            self.assertEqual(self.call(dict(data, **extra), "PATCH")[0], 400)
        for index, values in ((0, dict(ms=1)), (1, dict(ms=0)), (2, dict(ms=3000)),
                              (1, dict(pose=[1, 2, True])), (0, dict(ease=[1.1, 0, 1, 1])),
                              (1, dict(ease=[0, 0, 1, 3])), (1, dict(pose=[0, 0, 1]))):
            invalid = deepcopy(data)
            invalid["keys"][index].update(values)
            self.assertEqual(self.call(invalid, "PATCH")[0], 400)
        self.assertEqual(self.source.read_bytes(), before)
        self.assertEqual(self.server.studio.plan, self.plan)

    def test_two_editors_one_winner_stale_disk_and_project_schema(self):
        a = self.review("A")
        b = deepcopy(a)
        a["keys"][0]["pose"][0] = 8
        b["keys"][0]["pose"][0] = 17
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda body: self.call(body, "PATCH"), (a, b)))
        self.assertEqual(sorted(status for status, _ in results), [200, 409])
        winner = next(payload for status, payload in results if status == 200)
        self.assertTrue(winner.pop("saved"))
        self.assertEqual(self.review("A"), winner)
        self.assertEqual(self.call(a, "PATCH")[0], 409)
        project = studio_server.load(self.source)
        self.assertEqual(quote_gate.validate_project_plan(project), [])
        self.assertEqual(project["shots"][1], self.plan["shots"][1])
        self.assertEqual(project["quote_budget"], self.plan["quote_budget"])
        self.assertEqual(project["shots"][0]["comp_layers"][0]["tracks"]["position"][0]["value"],
                         winner["keys"][0]["pose"])
        project["title"] = "External edit"
        studio_server.dump(self.source, project)
        self.assertEqual(self.call(winner, "PATCH")[0], 409)
        self.assertEqual(studio_server.load(self.source), project)

    def test_real_studio_only_trusted_save_curve_and_reload(self):
        browser = (pack_renderer.resolve_browser() or shutil.which("google-chrome")
                   or shutil.which("google-chrome-stable") or shutil.which("chromium"))
        self.assertTrue(browser, "Camera persistence requires sandboxed Chromium")
        self.enterContext(patch.dict(os.environ, {"FLOW_BROWSER_BIN": browser}))
        offline = self.root / "board.html"
        offline.write_text(director_board.board_page(self.plan, quote_gate.estimate_quote(self.plan),
                                                     self.source, self.root), encoding="utf-8")
        before = self.source.read_bytes()
        with pack_renderer.browser_transport(offline.as_uri()) as cdp:
            self.assertIn("仅预览/不保存", js(cdp, "document.querySelector('#flow-scene-draft summary').textContent"))
            self.assertFalse(js(cdp, "!!document.querySelector('#flow-scene-draft [data-motion]')"))
            cdp.call("Page.navigate", {"url": self.base + "/"})
            wait_for(cdp, "!!document.querySelector('body.studio [data-motion=load]')", "Studio link")
            cdp.call("Page.bringToFront")
            click(cdp, DRAFT + " summary")
            js(cdp, "document.querySelector('[data-motion=load]').click()")
            self.assertFalse(any(path == ROUTE for _, path in self.server.synthetic_routes))
            focus(cdp, "[data-motion=shot]")
            key(cdp, "ArrowDown", code="ArrowDown", windowsVirtualKeyCode=40)
            self.assertEqual(js(cdp, "document.querySelector('[data-shot-card].selected').dataset.shotCard"), "B")
            click(cdp, "[data-motion=load]")
            wait_for(cdp, READY, "camera read")
            self.assertEqual(js(cdp, "document.querySelector('[data-control=time]').max"), "1250")
            selectors = [".motion-io button", ".motion-io output", ".motion-io select", ".motion-io legend"]
            for width, height in ((460, 840), (1280, 720)):
                cdp.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": height,
                         "deviceScaleFactor": 1, "mobile": width < 500})
                for theme in ("dark", "light"):
                    js(cdp, "window.__setTheme(" + json.dumps(theme) + ")")
                    js(cdp, "getComputedStyle(document.querySelector('.motion-io button')).color")
                    time.sleep(.2)
                    measured = js(cdp, "(" + CSSOM + ")(" + json.dumps(selectors) + ")")
                    self.assertEqual(measured["theme"], theme)
                    self.assertEqual(measured["missing"], 0)
                    self.assertTrue(measured["widthFits"])
                    self.assertGreaterEqual(measured["min"], 4.5)
                    self.assertTrue(js(cdp, "(() => {const m=document.querySelector('[data-role=curve]').getScreenCTM();"
                                            "return m.a>0 && Math.abs(m.a-m.d)<1e-5;})()"))
            type_number(cdp, "[data-control=x]", 11)
            drag_curve(cdp)
            x1 = js(cdp, "+document.querySelector('[data-control=x1]').value")
            self.assertAlmostEqual(x1, .71, delta=.03)
            js(cdp, "document.querySelector('[data-motion=save]').click()")
            self.assertEqual(self.source.read_bytes(), before)
            click(cdp, "[data-motion=save]")
            wait_for(cdp, "document.querySelector('[data-motion=status]').value.includes('写入成功')", "saved")
            self.assertEqual(self.server.synthetic_routes.count(("PATCH", ROUTE)), 1)
            project = studio_server.load(self.source)
            self.assertEqual(project["shots"][0], self.plan["shots"][0])
            layer, = project["shots"][1]["comp_layers"]
            self.assertEqual(layer["tracks"]["position"][0]["value"][0], 11)
            self.assertEqual(layer["tracks"]["position"][0]["easing"][0], x1)
            cdp.call("Page.reload", {"ignoreCache": True})
            wait_for(cdp, "document.querySelector('[data-motion=shot]')?.value==='A'", "fresh Studio page")
            click(cdp, DRAFT + " summary")
            focus(cdp, "[data-motion=shot]")
            key(cdp, "ArrowDown", code="ArrowDown", windowsVirtualKeyCode=40)
            click(cdp, "[data-motion=load]")
            wait_for(cdp, READY, "reloaded motion")
            self.assertEqual(js(cdp, "+document.querySelector('[data-control=x]').value"), 11)
            self.assertEqual(js(cdp, "+document.querySelector('[data-control=x1]').value"), x1)
            js(cdp, "document.querySelector('[data-jump]').click()")
            self.assertTrue(js(cdp, "document.querySelector('[data-motion=save]').disabled"))
        print("FLOW_G12_MOTION studio=true offline_unchanged=true reload=true themes=2 sizes=2", flush=True)
