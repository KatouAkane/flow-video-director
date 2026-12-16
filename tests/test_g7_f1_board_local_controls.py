"""Actual synthetic Chromium for both opt-in Board controls, no provider or user files."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile

from PIL import Image

import support  # Select the checkout's scripts tree.
from scripts import pack_renderer, studio_server
from scripts.f1_gate0_binding import Budget, PriceEvidence
from scripts.f1_studio_manual import AssetSlot, LocalManifest, LocalPricing, ShotChoice, TrustedSource
from test_g4_board_visual import js, wait_for
from test_g7_pv_pack_cli import setup_project
from test_g7_pv_studio import checked_review, confirm, request, wait_job


REPO = Path(__file__).resolve().parents[1]
DIST = REPO / "skills/flow-director/studio_web/dist/board.js"
NAMES = ("preview.mp4", "lyrics.srt", "preview.json")


def sha(data):
    return hashlib.sha256(data).hexdigest()


class QuietHandler(studio_server.StudioHandler):
    def handle_request(self):
        self.server.synthetic_routes.append((self.command, self.path.partition("?")[0]))
        super().handle_request()

    def log_message(self, *_args):
        return


def click(cdp, name):
    label = json.dumps(name)
    point = js(cdp, "(() => {const b=[...document.querySelectorAll('button[data-local-action]')]"
               ".find(x=>x.dataset.localAction===" + label + "); if(!b||b.disabled||b.hidden)return null;"
               "b.scrollIntoView({block:'center'});const r=b.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2};})()")
    if not point:
        raise AssertionError("Required explicit Board control was not enabled: " + name)
    args = {**point, "button": "left", "clickCount": 1}
    cdp.call("Input.dispatchMouseEvent", {**args, "type": "mousePressed"})
    cdp.call("Input.dispatchMouseEvent", {**args, "type": "mouseReleased"})


def state(cdp, lane, phase):
    return wait_for(cdp, "document.querySelector('[data-local-view=" + lane + "]')?.dataset.localState===" + json.dumps(phase),
                    "local Board " + phase)


class F1Pack04BoardLocalControlsTests(unittest.TestCase):
    def prepare(self):
        if sys.platform != "linux" or os.getuid() != os.geteuid() or os.geteuid() == 0:
            if os.environ.get("FLOW_G7_LOCAL_BOARD_REQUIRED") == "1":
                self.fail("The mandatory synthetic Board fixture requires unprivileged Linux")
            self.skipTest("Active Pack04 owner fixture requires unprivileged Linux")
        directory = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="flow_g7_local_board_"))) / "owner"
        pv = setup_project(directory)
        source = directory / "selected.json"
        shot = {"shot_id": "S01", "kind": "flow_narrative_video", "duration_sec": 6.25, "candidates_multiplier": 2,
                "native_download_res": "720p", "prompt_5block": {"framing_and_light": "Wide paper stage",
                "subject_and_texture": "A paper lamp", "single_continuous_action": "Cloth sways once",
                "hard_negatives": "No lettering", "audio_foley_suffix": "Gentle cloth rustle"}}
        plan = {"project_id": "synthetic_ink_pv", "mode": "narrative_cut", "provider": "flow_inbox", "aspect_ratio": "16:9",
                "fps": 60, "motion_pack": "pack_03_narrative_cinema", "shots": [shot]}
        studio_server.dump(source, plan)
        f1_dir = directory / "f1_inputs"
        f1_dir.mkdir()
        buf = io.BytesIO()
        with Image.new("RGB", (16, 9), (41, 59, 102)) as png:
            png.save(buf, "PNG")
        art = buf.getvalue()
        (f1_dir / "synthetic_art.png").write_bytes(art)
        asset = AssetSlot("synthetic_art", "ingredient_character", sha(art), sha(art), "owner_authored", "LicenseRef-Synthetic")
        selection = ShotChoice("S01", "tier3_commercial_hero", "veo_ingredients", (asset,), render_seconds=8,
                               audio_policy="mute_for_mv")
        account = "synthetic_flow_price_scope"
        manifest = LocalManifest(plan["project_id"], (selection,), account)

        def prices(_scope, work, as_of):
            entries = tuple(PriceEvidence(w.plan.shot.shot_id, w.sha256, "google_flow_manual", account, "flow_credits", 105,
                            "provider_published", "synthetic_price_evidence", sha(b"synthetic rate only"), as_of, as_of) for w in work)
            return LocalPricing(entries, Budget("synthetic_budget", as_of, as_of, 500, 0, None))

        return directory, pv, source, TrustedSource(lambda: manifest, prices), art

    def serve(self, root, source, **kwargs):
        server = self.enterContext(studio_server.create_server(source, root, 0, **kwargs))
        server.RequestHandlerClass = QuietHandler
        server.synthetic_routes = []
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        return server

    def test_real_board_explicit_f1_zip_and_pack04_names_hashes_only(self):
        required = os.environ.get("FLOW_G7_LOCAL_BOARD_REQUIRED") == "1"
        dist = DIST.read_text(encoding="utf-8")
        fresh = "function bindLocalExports(" in dist and "approved_for_local_pack" in dist
        if not fresh and not required:
            self.skipTest("Authored source staged; the canonical G7 Board bytes are not installed")
        self.assertTrue(fresh, "Mandatory G7 Chromium requires the new generated Board")
        browser = next((name for name in ("/usr/bin/google-chrome", "/usr/bin/google-chrome-stable",
                                          "/opt/google/chrome/google-chrome") if Path(name).is_file()), None)
        if not required and not browser:
            browser = pack_renderer.resolve_browser() or shutil.which("chromium")
        if not browser and not required:
            self.skipTest("Sandboxed Chromium unavailable")
        self.assertTrue(browser, "Mandatory G7 Board Chromium is unavailable")
        self.enterContext(patch.dict(os.environ, {"FLOW_BROWSER_BIN": browser}))
        root, pv, source, trusted, art = self.prepare()
        default = self.serve(root, source)
        opted = self.serve(root, source, f1_source=trusted, pv_board_plan_id="anime_book")
        base = f"http://127.0.0.1:{opted.server_port}"
        source_before = source.read_bytes()
        with pack_renderer.browser_transport(f"http://127.0.0.1:{default.server_port}/") as cdp:
            wait_for(cdp, "document.body.classList.contains('studio')", "default Board mounted")
            self.assertFalse(js(cdp, "!!document.querySelector('#flow-local-exports')"))
            self.assertFalse(any(path in ("/api/f1/manual", "/api/pv") for _, path in default.synthetic_routes))
            cdp.call("Page.navigate", {"url": base + "/director_board.html"})
            wait_for(cdp, "document.querySelector('#flow-local-exports')?.hidden===false", "opted Board mounted")
            self.assertTrue(js(cdp, "!!document.querySelector('[data-action=approve]')&&!!document.querySelector('[data-audit]')"))
            self.assertFalse(any(path in ("/api/f1/manual", "/api/pv") for _, path in opted.synthetic_routes))
            js(cdp, "(() => {const s=document.querySelector('[data-f1-selection]');s.options[0].selected=true;"
               "s.dispatchEvent(new Event('change',{bubbles:true}));"
               "document.querySelector('[data-local-action=f1-preview]').click();return true;})()")
            self.assertEqual(opted.synthetic_routes.count(("POST", "/api/f1/manual")), 0)
            click(cdp, "f1-preview")
            state(cdp, "f1", "quoted")
            self.assertEqual(opted.synthetic_routes.count(("POST", "/api/f1/manual")), 1)
            self.assertTrue(js(cdp, "document.querySelector('[data-local-action=f1-zip]').disabled"))
            click(cdp, "f1-confirm")
            state(cdp, "f1", "high")
            self.assertEqual(opted.synthetic_routes.count(("POST", "/api/f1/manual")), 2)
            click(cdp, "f1-high")
            state(cdp, "f1", "approved")
            self.assertEqual(opted.synthetic_routes.count(("POST", "/api/f1/manual")), 3)
            # The real Board CSP deliberately disallows fetch(blob:). Observe the exact download Blob
            # before its fixed-name anchor consumes the object URL, without changing production policy.
            js(cdp, "(() => {const nativeCreate=URL.createObjectURL.bind(URL);const blobs=new Map();"
               "URL.createObjectURL=blob=>{const u=nativeCreate(blob);blobs.set(u,blob);return u;};"
               "document.addEventListener('click',e=>{const a=e.target.closest('a[download]');"
               "if(!a||a.download!=='flow_ingredients.zip'||!a.href.startsWith('blob:'))return;e.preventDefault();"
               "const b=blobs.get(a.href);if(!(b instanceof Blob)||b.type!=='application/zip')return;"
               "b.arrayBuffer().then(v=>{window.syntheticZip=btoa(String.fromCharCode(...new Uint8Array(v)));});"
               "},true);return true;})()")
            click(cdp, "f1-zip")
            state(cdp, "f1", "downloaded")
            payload = base64.b64decode(wait_for(cdp, "window.syntheticZip", "local ZIP Blob only"), validate=True)
            self.assertEqual(opted.synthetic_routes.count(("POST", "/api/f1/manual")), 4)
            self.assertTrue(js(cdp, "document.querySelector('[data-local-action=f1-zip]').disabled"))
            with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                self.assertIsNone(archive.testzip())
                manifest = json.loads(archive.read("flow_ingredients/manifest.json"))
                self.assertEqual(manifest["flow_credits_upper_bound"], 210)
                self.assertEqual(archive.read("flow_ingredients/assets/001.png"), art)
            click(cdp, "pv-review")
            state(cdp, "pv", "reviewed")
            self.assertEqual(list((pv / "output").iterdir()), [])
            self.assertEqual(opted.synthetic_routes.count(("POST", "/api/pv")), 1)
            click(cdp, "pv-confirm")
            state(cdp, "pv", "published")
            self.assertEqual(opted.synthetic_routes.count(("POST", "/api/pv")), 2)
            out, = (pv / "output").iterdir()
            proof = js(cdp, "Array.from(document.querySelectorAll('[data-local-view=pv] ~ ul li'),li=>li.textContent)")
            self.assertEqual(proof, [name + " · " + sha((out / name).read_bytes()) for name in NAMES])
            self.assertFalse(js(cdp, "!!document.querySelector('#flow-local-exports a')"))
            panel = js(cdp, "document.querySelector('#flow-local-exports').outerHTML")
            for private in (str(root), opted.studio.token, "synthetic_price_evidence"):
                self.assertNotIn(private, panel)
            self.assertFalse(any(method == "POST" and path in ("/api/job", "/api/approve", "/api/colab")
                                 for method, path in opted.synthetic_routes))
        self.assertEqual(source.read_bytes(), source_before)
        self.assertFalse(list(root.rglob("*.zip")))
        print("FLOW_G7_BOARD chromium=true f1_posts=4 pv_posts=2 pv_hashes=3 offline=true", flush=True)

    def test_pack04_worker_never_discloses_unexpected_exception_text(self):
        root, _, source, _, _ = self.prepare()
        server = self.serve(root, source)
        current = checked_review(server)
        with patch.object(server.studio.pv_studio, "materialize", side_effect=RuntimeError("synthetic private diagnostic")):
            status, job = request(server, confirm(current))
            self.assertEqual(status, 202)
            outcome = wait_job(server, job["job_id"])
        self.assertEqual((outcome["status"], outcome["error"], outcome["result"]), ("failed", "pv_local_preview_failed", None))


if __name__ == "__main__":
    unittest.main()
