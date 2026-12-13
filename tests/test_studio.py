import json
import os
from contextlib import closing
import re
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

from support import example
from scripts import director_cli, quote_gate, studio_server


class StudioTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "plan.json"
        self.plan = example("live_wallpaper")
        self.plan["quote_budget"].update(approved_by_user=False, single_run_confirm_threshold=5)
        self.plan["shots"][0]["clean_base_image"] = "base.png"
        Image.new("RGB", (160, 90), "#ff8c22").save(self.root / "base.png")
        studio_server.dump(self.source, self.plan)
        self.server = studio_server.create_server(self.source, self.root, 0)
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, args=(.01,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.token = self.server.studio.token

    def request(self, path, data=None, status=200, **headers):
        with closing(HTTPConnection(*self.server.server_address, timeout=5)) as conn:
            options = {"X-Flow-Token": self.token, "Content-Type": "application/json", **headers}
            body = data if data is None or isinstance(data, bytes) else json.dumps(data)
            conn.request("GET" if data is None else "POST", path, body, headers=options)
            response = conn.getresponse()
            raw = response.read()
            self.assertEqual(response.status, status, raw[:500])
            self.assertEqual(response.getheader("Connection"), "close")
            self.assertEqual(len(raw), int(response.getheader("Content-Length")))
            if response.getheader("Content-Type").startswith("application/json"):
                return json.loads(raw)
            return raw

    def test_studio_token_origin_and_media_scope(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        page = self.request("/").decode()
        self.assertIn(self.token, page)
        self.assertIn("data:image/jpeg;base64,", page)
        self.assertNotRegex(page, "https?://")
        self.request("/api/state", status=403, **{"X-Flow-Token": ""})
        self.request("/api/approve", {}, 403, Origin="null")
        self.request("/api/approve", {}, 403, Host="invalid")
        self.request("/api/media?shot_id=..%2Fplan", status=400)
        self.request("/api/sheet?shot_id=unknown", status=400)
        self.request("/plan.json", status=404)
        self.request("/api/assemble", {}, 404)
        self.assertFalse(self.request("/api/state")["quote"]["can_proceed"])
        with self.assertRaises(ValueError):
            self.server.studio.path("..", "unrelated")
        with self.assertRaises(ValueError):
            studio_server.Studio(self.source, self.root / "subdir")

    def test_start_artwork_uses_studio_path_guards(self):
        plan = example("narrative_cut")
        plan["shots"][1]["start_ref_image"] = "base.png"
        studio_server.dump(self.source, plan)
        studio = studio_server.Studio(self.source, self.root)
        self.assertIn("data:image/jpeg;base64,", studio.page())
        for invalid in ("//invalid/share/frame.png", "frame.png:stream", "CON"):
            studio.plan["shots"][1]["start_ref_image"] = invalid
            with self.assertRaisesRegex(ValueError, "Invalid local input"):
                studio.page()

    def test_readonly_media_variants_and_freshness(self):
        url = "/api/media?shot_id=W01_loop"
        raw = self.root / "inbox/W01_loop.mp4"
        processed = self.root / "work/processed/W01_loop.mp4"
        for path in (raw, processed):
            path.parent.mkdir(parents=True)
        raw.write_bytes(b"raw")
        self.request(url + "&variant=processed", status=404)
        self.request(url + "&variant=unknown", status=400)
        processed.write_bytes(b"processed")
        stamp = raw.stat().st_mtime_ns
        for delta in (-1000000, 0, 1000000):
            os.utime(processed, ns=(stamp, stamp + delta))
            expected = b"processed" if delta >= 0 else b"raw"
            self.assertEqual(self.request(url), expected)
            self.assertEqual(self.request(url + "&variant=auto"), expected)
            self.assertEqual(self.request(url + "&variant=raw"), b"raw")
            self.assertEqual(self.request("/api/state")["shots"][0]["processed"], delta >= 0)
            if delta >= 0:
                self.assertEqual(self.request(url + "&variant=processed"), expected)
            else:
                self.request(url + "&variant=processed", status=404)
        raw.unlink()
        self.request(url, status=404)
        self.request(url + "&variant=processed", status=404)

    def test_relay_and_making_of_are_scoped(self):
        self.request("/api/relay?shot_id=..%2Fplan", status=400)
        for url, name, mime in (("/api/relay?shot_id=W01_loop", "work/relays/W01_loop_tail.png", "image/png"),
                                ("/api/making-of", "output/making_of.mp4", "video/mp4")):
            self.request(url, status=404)
            path = self.root / name
            path.parent.mkdir(parents=True)
            path.write_bytes(name.encode())
            self.request(url, status=403, **{"X-Flow-Token": ""})
            with closing(HTTPConnection(*self.server.server_address, timeout=5)) as conn:
                conn.request("GET", url, headers={"X-Flow-Token": self.token})
                response = conn.getresponse()
                self.assertEqual(response.getheader("Content-Type"), mime)
                self.assertEqual(response.read(), name.encode())

    def test_state_and_render_share_declared_character_palette(self):
        plan = example("narrative_cut")
        plan["ecosystem_links"] = {"bunko_visual_dna_json": "dna.json", "bunko_character_id": "default"}
        plan["shots"][0].update(character_id="lin", subtitle_line="北岸")
        studio_server.dump(self.source, plan)
        self.server.studio = studio_server.Studio(self.source, self.root)
        self.token = self.server.studio.token
        dna = self.root / "dna.json"
        self.assertEqual(self.request("/api/state")["shots"][0]["palette_hex"], {})
        dna.write_text("{", encoding="utf-8")
        self.assertEqual(self.request("/api/state")["shots"][0]["palette_hex"], {})
        studio_server.dump(dna, {"characters": {"lin": {"locked_ref_image": "base.png",
            "palette_hex": {"coat": "#336699", "invalid": "url(bad)"}}}})
        self.assertEqual(self.request("/api/state")["shots"][0]["palette_hex"], {"coat": "#336699"})
        with patch.object(studio_server.pack_renderer, "render_pack", return_value={"output": "S01.mp4"}) as render:
            self.server.studio.update("render-pack", {"shot_id": "S01"})
        self.assertEqual(render.call_args.args[0], "pack_03_narrative_cinema")
        cfg = render.call_args.kwargs["config"]
        self.assertEqual(cfg["paletteHex"], {"coat": "#336699"})
        self.assertEqual(cfg["quoteLine"], "北岸")
        self.assertEqual(cfg["characterName"], "lin")
        self.assertEqual(cfg["subline"], "渡口 · 05:12")

    def test_repeated_rejected_posts_deliver_complete_json(self):
        cases = [
            ({}, 403, {"Origin": "null"}),
            ({}, 403, {"Host": "invalid"}),
            ({}, 403, {"X-Flow-Token": ""}),
            ({}, 403, {"X-Flow-Token": "wrong"}),
            ({}, 400, {"Content-Type": "text/plain"}),
            ([], 400, {}),
            (b"{", 400, {}),
            (b"", 400, {"Content-Length": "invalid"}),
            (b"", 400, {"Content-Length": "65537"}),
            (b"{}" + b" " * 65534, 400, {}),
            ({}, 404, {}),
        ]
        for attempt in range(5):
            for index, (body, status, headers) in enumerate(cases):
                with self.subTest(attempt=attempt, case=index):
                    path = "/api/missing" if status == 404 else "/api/approve"
                    result = self.request(path, body, status, **headers)
                    self.assertTrue(result["error"])
        self.assertEqual(studio_server.load(self.source), self.plan)

    def test_assemble_1080p_output(self):
        plan = example("tvc_trailer")
        studio_server.dump(self.source, plan)
        self.server.studio = studio_server.Studio(self.source, self.root)
        self.token = self.server.studio.token
        inbox = self.root / "inbox"
        inbox.mkdir()
        for shot in plan["shots"]:
            (inbox / (shot["shot_id"] + ".mp4")).touch()
        with patch.object(studio_server.fast_assembler, "assemble_timeline",
                          side_effect=lambda plan, timeline, dest, **kw: dest):
            result = self.request("/api/assemble", {})
        self.assertEqual(Path(result["path"]), self.root / "output/master_1080p.mp4")

    def test_double_confirm_and_validated_atomic_watermark(self):
        original = self.source.read_bytes()
        self.request("/api/approve", {}, 400)
        self.request("/api/approve", {"double_confirmed": 1}, 400)
        data = {"shot_id": "W01_loop", "watermark_box_norm": [0, 0, 1, 1]}
        self.request("/api/watermark", data, 400)
        self.assertEqual(original, self.source.read_bytes())
        self.assertTrue(self.request("/api/approve", {"double_confirmed": True})["quote"]["can_proceed"])
        data["watermark_box_norm"] = [.8, .8, .94, .97]
        self.request("/api/watermark", data)
        updated = studio_server.load(self.source)
        self.assertEqual(updated["shots"][0]["watermark_box_norm"], data["watermark_box_norm"])
        self.assertTrue(updated["quote_budget"]["approved_by_user"])
        self.assertTrue(updated["quote_budget"]["double_confirmed"])
        self.assertFalse(list(self.root.glob(".fvd_tmp_*")))
        updated["shots"][0]["duration_sec"] += 1
        studio_server.dump(self.source, updated)
        self.request("/api/approve", {"double_confirmed": True}, 400)
        self.assertEqual(studio_server.load(self.source), updated)

    def test_qa_reports_feed_preview_master_and_draft(self):
        (self.root / "inbox").mkdir()
        media = self.root / "inbox/W01_loop.mp4"
        media.write_bytes(b"media")
        self.assertEqual(self.request("/api/media?shot_id=W01_loop"), b"media")
        images = [np.full((36, 64, 3), v, dtype=np.uint8) for v in range(12)]
        audio = dict(has_audio=True, is_clean_asmr=False, mute_original=True, tonal_contamination_score=1.)
        with patch.object(studio_server.frame_qa, "extract_video_frames_ffmpeg", return_value=images), \
                patch.object(studio_server.audio_sync, "audit_media_asmr_purity", return_value=audio):
            qa = self.request("/api/qa", {"shot_id": "W01_loop"})
        self.assertEqual(qa["audio"], audio)
        self.assertEqual(len(qa["frames"]["frame_displacements"]), 11)
        self.assertTrue(self.request("/api/sheet?shot_id=W01_loop").startswith(b"\xff\xd8"))
        self.assertEqual(self.request("/api/state")["shots"][0]["qa"], qa)
        with patch.object(studio_server.fast_assembler, "assemble_timeline",
                          side_effect=lambda plan, timeline, dest, **kw: dest) as encode:
            for action, name in (("preview", "preview.mp4"), ("assemble", "master_4k.mp4")):
                result = self.request("/api/" + action, {"out": "../ignored"})
                self.assertEqual(Path(result["path"]), self.root / "output" / name)
                self.assertEqual(encode.call_args.kwargs["preview"], action == "preview")
                clip = encode.call_args.args[1]["clips"][0]
                self.assertTrue(clip["mute_original"])
                self.assertEqual(clip["duration_sec"], .2)
        dest = Path(self.request("/api/export-draft", {})["path"])
        draft = studio_server.load(dest / "draft_content.json")
        self.assertEqual(draft["duration"], 200000)
        self.assertEqual(draft["tracks"][0]["segments"][0]["volume"], 0)

    def test_offline_board_is_self_contained_and_escaped(self):
        self.plan["title"] = 'A</script><img src="https://invalid.example/x">'
        text = quote_gate.render_director_board_html(
            self.plan, quote_gate.estimate_quote(self.plan), self.root / "board.html").read_text(encoding="utf-8")
        self.assertNotRegex(text, r"https?://|<script src")
        self.assertNotIn(self.token, text)
        self.assertEqual(text.count("<script>"), 1)
        self.assertEqual(text.count("<dt>"), 5)
        for marker in ("<table>", "localStorage", "data-jump=", "data-done-check", "X-Flow-Token",
                       "setPointerCapture", "watermark_box_norm", "build-timeline", "export-draft",
                       "qa-frames", "qa-audio", "W01_loop.frames.json", "W01_loop.audio.json"):
            self.assertIn(marker, text)
        prompt = quote_gate.compile_veo_prompt(self.plan["shots"][0], self.plan["mode"])
        self.assertEqual(re.search(r'<pre hidden class="prompt-code">(.*?)</pre>', text, re.S)[1], prompt)

    def test_bunko_and_cli_registration(self):
        dna = self.root / "visual_dna.json"
        palette = {"accent": "#33CC77"}
        studio_server.dump(dna, {"characters": [
            {"id": "hero", "locked_ref_image": "base.png", "palette_hex": palette},
            {"id": "draft", "locked_ref_image": None}]})
        resolved = quote_gate.resolve_bunko_visual_dna(dna, "hero")
        self.assertEqual(resolved["locked_ref_image"], str(self.root / "base.png"))
        self.assertEqual(resolved["palette_hex"], palette)
        for key in ("draft", "unknown"):
            with self.assertRaises(ValueError):
                quote_gate.resolve_bunko_visual_dna(dna, key)
        cli = director_cli.parser()
        self.assertEqual(cli.parse_args(["clean-patch", "--frames-dir", "src", "--clean-base", "ref",
                                         "--out", "out"]).max_shift, 4)
        self.assertEqual(cli.parse_args(["serve", "--plan", "p", "--project-dir", "dir"]).port, 8788)
