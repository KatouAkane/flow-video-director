import hashlib
import io
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
import wave
from contextlib import nullcontext, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw

from support import example
from scripts import director_cli, fast_assembler as fa, narrative_lock as lock
from scripts import pack_renderer, quote_gate as gate, studio_server as studio
from test_pack_renderer import CaptureTransport
import test_studio


class NarrativeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "film"
        self.inbox = self.root / "inbox"
        self.inbox.mkdir(parents=True)
        self.plan = example("narrative_cut")
        self.shots = self.plan["shots"]

    def test_narrative_quote_prompt_and_board(self):
        quote = gate.estimate_quote(self.plan)
        self.assertEqual(quote["errors"], [])
        self.assertEqual(quote["total_flow_credits"], 30)
        self.assertEqual(quote["estimated_colab_cu"], 0.)
        self.assertFalse(quote["can_proceed"])
        prompt = gate.compile_veo_prompt(self.shots[1], "narrative_cut")
        for text in ("no text, no subtitles, no watermarks", "(0.5, 0.382)", gate.FOLEY):
            self.assertIn(text, prompt)
        self.assertNotIn("ZERO bare skin", prompt)
        self.assertNotIn(self.shots[1]["subtitle_line"], prompt)
        self.plan["narrative_arc_lock"]["target_anchor_norm"] = [.42, .41]
        page = gate.render_director_board_html(self.plan, quote, self.root/"board.html")
        self.assertIn("(0.42, 0.41)", page.read_text(encoding="utf-8"))

    def test_colab_cu_candidates_and_rig(self):
        shot = self.shots[1]
        self.plan["shots"] = [shot]
        shot.update(kind="colab_3d_v2v_shot", image_model="nano_banana_3", candidates_multiplier=3)
        self.assertTrue(gate.validate_project_plan(self.plan))
        rig = dict(scene_source="glb_asset", preset="orbit", stylize_mode="cloud_image_model")
        shot["camera_rig_3d"] = rig
        self.assertTrue(gate.validate_project_plan(self.plan))
        rig["asset_path"] = "scene.glb"
        for tier, cu in [("colab_l4", .15), ("colab_a100", .45)]:
            self.plan["colab_workspace"] = dict(gpu_tier=tier)
            quote = gate.estimate_quote(self.plan)
            self.assertFalse(quote["errors"])
            self.assertEqual(quote["estimated_colab_cu"], cu)
            self.assertEqual(quote["total_flow_credits"], 42)
        self.plan["provider"] = "volcengine_seedance"
        quote = gate.estimate_quote(self.plan)
        self.assertEqual((quote["total_cny"], quote["total_flow_credits"]), (6., 12))
        rig["pitch_end_deg"] = 90
        self.assertTrue(gate.validate_project_plan(self.plan))

    def test_schema_boundaries_and_config_scan(self):
        for key, bad in [("arc_anchor_norm", [.4, .5, .01]), ("arc_anchor_norm", [True, .3]),
                         ("audio_lead_sec", -.31), ("relay_from_prev_tail", True), ("pack_config", [])]:
            with self.subTest(key=key):
                plan = example("narrative_cut")
                plan["shots"][0][key] = bad
                self.assertTrue(gate.validate_project_plan(plan))
        config = {"theme": [True, None, {"x": 2.5}]}
        self.shots[0]["pack_config"] = config
        self.assertEqual(gate.validate_project_plan(self.plan), [])
        config["theme"][2]["tool"] = "gflow-cli"
        self.assertIn(gate.RED, str(gate.validate_project_plan(self.plan)))

    def test_anchor_and_pixel_geometry(self):
        frame = Image.new("RGB", (400, 240))
        self.assertEqual(lock.detect_arc_anchor(np.array(frame)), lock.TARGET)
        ImageDraw.Draw(frame).ellipse((238, 62, 274, 98), outline="white", width=4)
        anchor = lock.detect_arc_anchor(np.array(frame))
        np.testing.assert_allclose(anchor, (.64, 1/3), atol=.01)
        for w, h in gate.NATIVE_720P_SIZES.values():
            for x, y in ((.45, .41), (.54, .35), lock.TARGET, (.01, .99)):
                t = lock.compute_arc_lock_transform([x, y], max_zoom=1.18, width=w, height=h)
                self.assertTrue(1 <= t["zoom"] <= 1.18)
                for axis, dim, s, dest in [("x", "w", x, .5), ("y", "h", y, .382)]:
                    size, full, crop = t["crop_"+dim], t["scaled_"+dim], t["crop_"+axis]
                    self.assertTrue(0 <= crop <= full-size)
                    if x != .01:
                        self.assertLessEqual(abs(round(s*full)-crop-round(dest*size)), 1)
                if x == .01:
                    self.assertGreater(t["residual_norm"], .4)

    def test_match_contour_energy_and_qa_bounds(self):
        a = np.zeros((60, 60, 3), np.uint8)
        a[:, 30:] = 200
        b = a.transpose(1, 0, 2)
        match = lock.score_match_cut_pair([a, a], [b, a, a])
        self.assertEqual((match["out_index"], match["in_index"]), (1, 1))
        self.assertAlmostEqual(match["score"], 1., places=5)
        self.assertLess(lock.score_match_cut_pair([a, a], [a, b], match_cut_weight=0)["score"], .1)
        clips = [dict(shot_id=sid, source_start_sec=.1, duration_sec=.5, start_sec=i*.5,
                      trim_start_sec=.1, trim_end_sec=.8) for i, sid in enumerate("ab")]
        lock.optimize_narrative_cut_points(clips, {"a": [a]*10, "b": [b, b]+[a]*8}, 10, .1)
        self.assertEqual(clips[1]["source_start_sec"], .2)
        self.assertLessEqual(abs(clips[1]["start_sec"]-.5), .1)
        for clip in clips:
            self.assertGreaterEqual(clip["source_start_sec"], .1)
            self.assertLessEqual(clip["source_end_sec"], .8)
        self.assertAlmostEqual(sum(c["duration_sec"] for c in clips), 1.)

    def test_clean_tail_uses_last_safe_frame(self):
        base = self.root/"base.png"
        Image.new("RGB", (160, 90), "#282828").save(base)
        frames = [np.full((90, 160, 3), v, np.uint8) for v in (25, 40, 90)]
        frames[1][70:80, 135:145] = 255
        path = lock.extract_clean_relay_tail(frames, self.root/"tail.png", fps=10,
            qa_frames_report=dict(trim_start_sec=.1, trim_end_sec=.2),
            clean_base_image=base, watermark_box_norm=(.8, .75, .98, .96))
        with Image.open(path) as image:
            self.assertEqual(image.format, "PNG")
            self.assertEqual(image.getpixel((140, 75)), (40, 40, 40))

    def test_processed_freshness_and_raw_required(self):
        shot = self.shots[1]
        raw = self.inbox/"S02.mp4"
        raw.touch()
        edited = self.root/"work/processed/S02.mp4"
        edited.parent.mkdir(parents=True)
        edited.touch()
        clip, _ = fa._resolve_clip(self.root, shot)
        self.assertTrue(clip["processed"])
        self.assertEqual(Path(clip["raw_inbox_path"]), raw)
        self.assertEqual(Path(clip["path"]), edited)
        os.utime(edited, (100000, 100000))
        self.assertEqual(Path(fa._resolve_clip(self.root, shot)[0]["path"]), raw)
        raw.unlink()
        with self.assertRaisesRegex(FileNotFoundError, "Missing media"):
            fa._resolve_clip(self.root, shot)

    def test_sandbox_external_files_and_denials(self):
        self.plan["shots"] = [self.shots[1]]
        (self.inbox/"S02.mp4").touch()
        music = self.root.parent/"outside.wav"
        with wave.open(str(music), "wb") as f:
            f.setparams((1, 2, 16000, 0, "NONE", "NONE"))
            f.writeframes(bytes(32000))
        Image.new("RGB", (16, 16)).save(self.root.parent/"art.png")
        self.shots[1]["start_ref_image"] = "../art.png"
        self.plan["ecosystem_links"] = dict(external_bgm_path=str(music))
        result = fa.compile_project_timeline(self.plan, self.root, sandbox=True)
        self.assertEqual(Path(result["audio_path"]), music)
        self.plan["ecosystem_links"] = {}
        with self.assertRaises(ValueError):
            fa.compile_project_timeline(self.plan, self.root, wav_path=music, sandbox=True)
        for path in ("//host/share/x", r"\\.\NUL", "CON.png", "x:stream", "a.mp4:stream", "../missing"):
            self.shots[1]["start_ref_image"] = path
            with self.subTest(path=path), self.assertRaises(ValueError):
                fa.compile_project_timeline(self.plan, self.root, sandbox=True)

    def test_character_override_and_relay(self):
        self.plan["shots"] = self.shots[1:3]
        self.plan["narrative_arc_lock"]["enabled"] = False
        self.plan["ecosystem_links"] = dict(bunko_visual_dna_json="../dna.json", bunko_character_id="other")
        studio.dump(self.root.parent/"dna.json", dict(characters={
            "lin": dict(locked_ref_image="lin.png", palette_hex={"coat": "#446688"})}))
        for sid in ("S02", "S03"):
            (self.inbox/(sid+".mp4")).touch()
        relay = self.root/"work/relays/S02_tail.png"
        relay.parent.mkdir(parents=True)
        Image.new("RGB", (16, 16)).save(relay)
        clips = fa.compile_project_timeline(self.plan, self.root, sandbox=True)["clips"]
        self.assertEqual(clips[0]["character_id"], "lin")
        self.assertEqual(clips[0]["palette_hex"]["coat"], "#446688")
        self.assertEqual(clips[1]["start_ref_image"], str(relay))
        self.assertNotIn("arc_transform", clips[1])

    def test_draft_clamps_both_audio_edges(self):
        self.plan["shots"] = self.shots[1:3]
        clips = [dict(shot_id=s["shot_id"], path="video.mp4", duration_sec=.5,
                      asmr_path="voice.wav", is_clean_asmr=True, source_start_sec=.125)
                 for s in self.plan["shots"]]
        draft = fa.export_jianying_draft_minimal(self.plan, clips, self.root/"draft")
        first, last = studio.load(draft/"draft_content.json")["tracks"][2]["segments"]
        self.assertEqual(first["target_timerange"], dict(start=0, duration=320000))
        self.assertEqual(first["source_timerange"], dict(start=305000, duration=320000))
        self.assertEqual(last["target_timerange"], dict(start=620000, duration=380000))

    def test_real_render_audio_srt_and_draft(self):
        self.plan["shots"] = self.shots[1:3]
        qa = self.root/"qa"
        qa.mkdir()
        for shot, lead in zip(self.plan["shots"], (.1, -.1)):
            shot.update(duration_sec=.5, audio_lead_sec=lead)
            sid = shot["shot_id"]
            video(self.inbox/(sid+".mp4"))
            studio.dump(qa/(sid+".audio.json"), dict(has_audio=True, is_clean_asmr=True))
            studio.dump(qa/(sid+".frames.json"), dict(trim_start_sec=.125, trim_end_sec=.625))
        timeline = fa.compile_project_timeline(self.plan, self.root, beat_times=[.5])
        clips = timeline["clips"]
        t = clips[0]["arc_transform"]
        self.assertGreater(t["zoom"], 1.)
        self.assertIn("crop=1280:720:", fa._arc_filter(t, 1280, 720))
        dest = fa.assemble_timeline(self.plan, timeline, self.root/"master.mp4", prefer_nvenc=False)
        self.assertTrue(fa._has_audio_stream(dest))
        probe = subprocess.run([fa.resolve_tool("ffmpeg"), "-hide_banner", "-i", str(dest),
                                "-f", "null", "-"], check=True, capture_output=True)
        self.assertIn(b"1280x720", probe.stderr)
        self.assertIn(b"Duration: 00:00:01.0", probe.stderr)
        pcm = subprocess.run([fa.resolve_tool("ffmpeg"), "-v", "error", "-i", str(dest),
                              "-map", "0:a:0", "-ar", "16000", "-ac", "1", "-f", "f32le", "-"],
                             check=True, capture_output=True)
        samples = np.frombuffer(pcm.stdout, dtype="<f4")
        self.assertLess(np.max(np.abs(samples[:800])), .001)
        self.assertGreater(np.std(samples[3200:6400]), .01)
        self.assertLess(np.max(np.abs(samples[15200:16000])), .001)
        draft = fa.export_jianying_draft_minimal(self.plan, clips, self.root/"draft")
        data = studio.load(draft/"draft_content.json")
        tracks = data["tracks"]
        self.assertEqual(tracks[0]["segments"][0]["clip"]["scale"]["x"], t["zoom"])
        self.assertEqual(tracks[0]["segments"][0]["clip"]["transform"]["y"], t["jianying_transform_xy"][1])
        self.assertEqual([s["target_timerange"]["start"] for s in tracks[2]["segments"]], [100000, 400000])
        self.assertEqual(tracks[-1]["type"], "text")
        self.assertEqual(len(data["materials"]["texts"]), 1)
        srt = dest.with_suffix(".srt").read_bytes()
        self.assertTrue(srt.startswith(b"1"))
        self.assertIn(b"00:00:00,000 --> 00:00:00,500", srt)
        self.assertEqual((draft/"subtitles.srt").read_bytes(), srt)
        self.assertIn(self.shots[1]["subtitle_line"].encode(), srt)
        multiline_plan = dict(self.plan, shots=[dict(self.plan["shots"][0], subtitle_line="第一行\n\n  第二行  ")])
        cue = fa.export_srt_subtitles(multiline_plan, [clips[0]], self.root/"multi.srt").read_text(encoding="utf-8")
        self.assertIn("第一行\n第二行\n\n", cue)
        self.assertNotIn("第一行\n\n", cue)

    def test_cli_arc_and_extract(self):
        path = self.inbox/"S02.mp4"
        video(path)
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(director_cli.main(["arc-lock", "--video", str(path)]), 0)
        self.assertIn("zoom", json.loads(out.getvalue()))
        tail = self.root/"tail.png"
        with redirect_stdout(io.StringIO()):
            self.assertEqual(director_cli.main(["extract-tail", "--video", str(path), "--out", str(tail)]), 0)
        self.assertTrue(tail.is_file())


def video(path):
    subprocess.run([fa.resolve_tool("ffmpeg"), "-nostdin", "-v", "error",
                    "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=24",
                    "-f", "lavfi", "-i", "anoisesrc=seed=14:sample_rate=48000",
                    "-t", "0.75", "-c:v", "libx264", "-c:a", "aac", str(path)], check=True)


class JobTests(unittest.TestCase):
    request = test_studio.StudioTests.request

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)/"studio"
        (self.root/"inbox").mkdir(parents=True)
        self.source = self.root/"plan.json"
        plan = example("narrative_cut")
        plan["shots"][0]["duration_sec"] = .5
        plan["shots"][1].update(clean_base_image="../clean.png", watermark_box_norm=[.8, .7, .95, .9])
        Image.new("RGB", (160, 90), "#404040").save(self.root.parent/"clean.png")
        studio.dump(self.source, plan)
        self.server = studio.create_server(self.source, self.root, port=0)
        self.token = self.server.studio.token
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, args=(.01,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def wait_job(self, receipt, expected="succeeded"):
        deadline = time.monotonic()+30
        while time.monotonic() < deadline:
            job = self.request("/api/job?job_id="+receipt["job_id"])
            if job["status"] != "running":
                self.assertEqual(job["status"], expected, job)
                return job["result"]
            time.sleep(.1)
        self.fail("Studio job timed out")

    def test_single_writer_and_http_guards(self):
        self.assertEqual(self.request("/api/job")["status"], "idle")
        body = dict(action="arc-lock", shot_id="S02", arc_anchor_norm=[.4, .4])
        self.request("/api/job", body, 403, Origin="null")
        self.request("/api/job", body, 403, **{"X-Flow-Token": ""})
        self.request("/api/job", b" "*8193, 400)
        with self.server.studio.lock:
            self.request("/api/job", body, 409)
        done = threading.Event()
        def hold(*args):
            self.assertTrue(done.wait(5))
            return {}
        with patch.object(self.server.studio, "update", side_effect=hold):
            receipt = self.request("/api/job", body, 202)
            try:
                self.assertEqual(self.request("/api/state")["active_job"]["status"], "running")
                self.request("/api/job", body, 409)
                self.request("/api/approve", {}, 409)
            finally:
                done.set()
            self.wait_job(receipt)
        self.wait_job(self.request("/api/job", dict(body, arc_anchor_norm=[-1, 2]), 202), "failed")
        self.assertTrue(self.request("/api/job")["error"])
        self.wait_job(self.request("/api/job", body, 202))
        self.assertEqual(studio.load(self.source)["shots"][1]["arc_anchor_norm"], [.4, .4])

    def test_post_actions_preserve_inbox(self):
        raw = self.root/"inbox/S02.mp4"
        video(raw)
        digest = hashlib.sha256(raw.read_bytes()).digest()
        for action in ("clean-patch", "close-loop", "extract-tail", "arc-lock", "making-of"):
            with self.subTest(action=action):
                receipt = self.request("/api/job", dict(action=action, shot_id="S02", bind_next_shot=True), 202)
                result = self.wait_job(receipt)
                if action == "arc-lock":
                    self.assertIn("arc_transform", result)
                else:
                    self.assertTrue(Path(result["path"]).stat().st_size)
                if action in ("close-loop", "clean-patch"):
                    self.assertTrue(fa._has_audio_stream(result["path"]))
                self.assertEqual(hashlib.sha256(raw.read_bytes()).digest(), digest)
        state = self.request("/api/state")
        self.assertTrue(state["shots"][1]["processed"])
        self.assertTrue(state["shots"][1]["relay_tail"])
        self.assertEqual(state["active_job"]["progress_pct"], 100)
        self.assertEqual(studio.load(self.source)["shots"][2]["start_ref_image"], "work/relays/S02_tail.png")

    def test_render_pack_mock_transport_real_mp4(self):
        # This transport emulates pack_02 independently of the current sample opener.
        self.server.studio.plan["shots"][0]["motion_pack"] = "pack_02_product_launch"
        studio.dump(self.source, self.server.studio.plan)
        capture = CaptureTransport()
        with patch.object(pack_renderer, "browser_transport", return_value=nullcontext(capture)):
            result = self.wait_job(self.request("/api/job", dict(action="render-pack", shot_id="S01"), 202))
        self.assertEqual(result["pack"], "pack_02_product_launch")
        self.assertTrue((self.root/"inbox/S01.mp4").stat().st_size)
        expression = capture.commands[1][1]["expression"]
        self.assertIn('"accentHex": "#FFC473"', expression)
        self.assertIn(json.dumps("渡口 · 05:12"), expression)
