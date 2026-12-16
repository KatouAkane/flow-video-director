"""Actual loopback protocol with synthetic staged images and illustrative rates."""
from __future__ import annotations

import hashlib
import http.client
import io
import json
import os
import tempfile
import threading
import unittest
import zipfile
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

from PIL import Image

from support import example
from scripts import studio_server
from scripts.f1_gate0_binding import Budget, PriceEvidence
from scripts.f1_studio_manual import AssetSlot, LocalManifest, LocalPricing, ShotChoice, TrustedSource

F1 = "/api/f1/manual"
MANUAL = "MANUAL"
ARK = "ARK"
MIX = "MIX"
WAN = "WAN"
ART = "synthetic_first_art"
TAIL = "synthetic_tail_art"
FLOW = "synthetic_private_flow_account"
ARK_SCOPE = "synthetic_private_ark_account"


def sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()


def png(color):
    buf = io.BytesIO()
    with Image.new("RGB", (32, 18), color) as image:
        image.save(buf, "PNG")
    return buf.getvalue()


@unittest.skipUnless(os.open in os.supports_dir_fd and os.stat in os.supports_dir_fd,
                     "F1 descriptor-pinned file reads are not enabled on this platform")
class F1StudioManualTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="synthetic_f1_http_"))).resolve()
        self.plan_path = self.root / "video_project.json"
        plan = example("narrative_cut")
        plan.update(project_id="synthetic_f1_project", title="Synthetic F1 project", aspect_ratio="16:9")
        template = next(s for s in plan["shots"] if s["kind"] == "flow_narrative_video")
        blocks = {"framing_and_light": "Wide afternoon framing", "subject_and_texture": "Paper lantern",
                  "single_continuous_action": "Gentle cloth movement", "hard_negatives": "No signage",
                  "audio_foley_suffix": "A soft rustle"}
        plan["shots"] = []
        for sid in (MANUAL, ARK, MIX, WAN):
            shot = deepcopy(template)
            for key in ("start_ref_image", "end_ref_image", "clean_base_image", "relay_from_prev_tail",
                        "lock_same_first_last_frame", "watermark_box_norm"):
                shot.pop(key, None)
            shot.update(shot_id=sid, duration_sec=6.25, candidates_multiplier=2 if sid == MANUAL else 1,
                        prompt_5block=dict(blocks))
            plan["shots"].append(shot)
        studio_server.dump(self.plan_path, plan)
        inp = self.root / "f1_inputs"
        inp.mkdir()
        self.art_path = inp / (ART + ".png")
        self.art_bytes = png((78, 95, 111))
        self.art_path.write_bytes(self.art_bytes)
        tail_bytes = png((24, 180, 90))
        (inp / (TAIL + ".png")).write_bytes(tail_bytes)
        image = AssetSlot(ART, "ingredient_character", sha(self.art_bytes), sha("synthetic-origin-first"),
                          "owner_authored", "LicenseRef-Owner")
        first = replace(image, role="first_frame", declared_aspect_ratio="16:9")
        tail = AssetSlot(TAIL, "last_frame", sha(tail_bytes), sha("synthetic-origin-tail"),
                         "owner_authored", "LicenseRef-Owner", "16:9")
        omni = replace(tail, token="synthetic_unused_omni", role="reference_image", declared_aspect_ratio=None)
        self.manifest = LocalManifest(plan["project_id"], (
            ShotChoice(MANUAL, "tier3_commercial_hero", "veo_ingredients", (image,), render_seconds=8,
                       audio_policy="keep_asmr_foley"),
            ShotChoice(ARK, "tier3_commercial_hero", "ark_first", (first,), render_seconds=8, model="doubao-seedance-2-5-260628"),
            ShotChoice(MIX, "tier3_commercial_hero", "ark_first_last", (first, tail, omni), render_seconds=8,
                       model="doubao-seedance-2-0-260128"),
            ShotChoice(WAN, "tier1_local_comfy_wan5b", "wan5b_start", (first, tail), draft_height=480),
        ), FLOW, ARK_SCOPE)
        self.flow_rate, self.yuan_rate, self.flow_cap = 12, 257, 1000
        self.rate_reads = 0
        self.server = self.open(TrustedSource(lambda: self.manifest, self.pricing))

    def pricing(self, scope, workloads, as_of):
        self.rate_reads += 1
        if self.flow_rate is None:
            return None
        prices = []
        for w in workloads:
            if w.venue in ("google_flow_manual", "ark_cn_draft"):
                flow = w.venue == "google_flow_manual"
                prices.append(PriceEvidence(w.plan.shot.shot_id, w.sha256, w.venue, FLOW if flow else ARK_SCOPE,
                              "flow_credits" if flow else "cny_fen", self.flow_rate if flow else self.yuan_rate,
                              "provider_published", "synthetic_private_rate_id", sha("synthetic-price-source"), as_of, as_of))
        return LocalPricing(tuple(prices), Budget("synthetic_private_budget_id", as_of, as_of, self.flow_cap, 1000, None))

    def open(self, source):
        srv = self.enterContext(studio_server.create_server(self.plan_path, self.root, 0, f1_source=source))
        thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(srv.shutdown)
        return srv

    def request(self, body=None, *, route=F1, server=None, method="POST", omit=(), overrides=None):
        target = server or self.server
        host = f"127.0.0.1:{target.server_port}"
        headers = {"Origin": "http://" + host, "X-Flow-Token": target.studio.token, "Content-Type": "application/json"}
        for key in omit:
            headers.pop(key)
        headers.update(overrides or {})
        raw = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
        client = http.client.HTTPConnection("127.0.0.1", target.server_port, timeout=5)
        try:
            client.request(method, route, body=raw, headers=headers)
            r = client.getresponse()
            payload = r.read()
            return r.status, dict(r.getheaders()), json.loads(payload) if r.getheader("Content-Type", "").startswith("application/json") else payload
        finally:
            client.close()

    def preview(self, ids=(MANUAL,), purpose="manual_ingredients"):
        return self.request({"op": "preview", "purpose": purpose, "shot_ids": list(ids)})

    @staticmethod
    def req(op, view, **extras):
        return {"op": op, "intent": view["intent"], "revision": view["revision"], **extras}

    def approved(self):
        status, _, q = self.preview()
        self.assertEqual(status, 200, q)
        status, _, approved = self.request(self.req("confirm", q))
        self.assertEqual((status, approved.get("status")), (200, "approved_for_local_pack"), approved)
        return q

    def test_real_loopback_approval_zip_hash_png_and_one_shot_consumption(self):
        before = self.plan_path.read_bytes()
        q = self.approved()
        self.assertEqual((q["flow_credits"], q["cny_fen"], q["usd_cents"]), (24, 0, None))
        reported = json.dumps(q)
        for secret in (ART, FLOW, "synthetic_private_rate_id", "synthetic_private_budget_id", self.server.studio.token):
            self.assertNotIn(secret, reported)
        status, headers, data = self.request(self.req("export", q))
        self.assertEqual(status, 200, data if isinstance(data, dict) else "")
        self.assertEqual(headers["Content-Type"], "application/zip")
        self.assertEqual(headers["Content-Disposition"], 'attachment; filename="flow_ingredients.zip"')
        self.assertEqual((headers["Cache-Control"], headers["Cross-Origin-Resource-Policy"]), ("no-store", "same-origin"))
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            self.assertIsNone(z.testzip())
            m = json.loads(z.read("flow_ingredients/manifest.json"))
            raw = z.read("flow_ingredients/" + m["assets"][0]["file"])
            self.assertEqual((raw, m["assets"][0]["sha256"], m["flow_credits_upper_bound"], m["quote_revision"]),
                             (self.art_bytes, sha(raw), 24, q["revision"]))
            self.assertIn(b"Wide afternoon framing", z.read("flow_ingredients/shots/001/prompt.txt"))
        self.assertEqual(self.plan_path.read_bytes(), before)
        self.assertEqual(list(self.root.rglob("*.zip")), [])
        self.assertEqual(self.request(self.req("export", q))[2], {"error": "f1_intent_unavailable"})

    def test_mixed_local_preview_segregates_dated_credits_and_yuan_without_export(self):
        status, _, q = self.preview((ARK, MANUAL), "mixed_review")
        self.assertEqual(status, 200, q)
        self.assertEqual((q["flow_credits"], q["cny_fen"], q["usd_cents"]), (24, 257, None))
        self.assertEqual([(r["shot_id"], r["currency"]) for r in q["rows"]], [(MANUAL, "flow_credits"), (ARK, "cny_fen")])
        self.assertFalse(q["available_for_local_confirmation"])
        self.assertEqual(self.request(self.req("confirm", q))[2], {"error": "f1_quote_blocked"})
        self.assertEqual(self.preview((ARK, MANUAL))[2], {"error": "f1_manual_only"})

    def test_high_confirmation_requires_distinct_followup_and_does_not_accept_flags(self):
        self.flow_rate = 101
        status, _, q = self.preview()
        self.assertEqual(status, 200, q)
        self.assertEqual(q["flow_credits"], 202)
        self.assertTrue(q["requires_second_confirmation"])
        self.assertEqual(self.request(self.req("confirm", q, double_confirmed=True))[0], 400)
        status, _, primary = self.request(self.req("confirm", q))
        self.assertEqual((status, primary["status"]), (200, "high_confirmation_required"))
        self.assertEqual(self.request(self.req("confirm", q, challenge="incorrect_fixture"))[2],
                         {"error": "f1_high_confirmation_required"})
        status, _, high = self.request(self.req("confirm", q, challenge=primary["challenge"]))
        self.assertEqual((status, high["status"]), (200, "approved_for_local_pack"))
        self.assertEqual(self.request(self.req("export", q))[0], 200)

    def test_unpriced_does_not_inherit_legacy_approval_and_default_is_disabled(self):
        status, _, legacy = self.request({}, route="/api/approve")
        self.assertEqual(status, 200, legacy)
        self.assertTrue(studio_server.load(self.plan_path)["quote_budget"]["approved_by_user"])
        self.flow_rate = None
        status, _, q = self.preview()
        self.assertEqual(status, 200, q)
        self.assertIsNone(q["flow_credits"])
        self.assertIn("unpriced", q["blockers"])
        self.assertEqual(self.request(self.req("confirm", q))[2], {"error": "f1_quote_blocked"})
        old = self.open(None)
        code, _, result = self.request({"op": "preview", "purpose": "manual_ingredients", "shot_ids": [MANUAL]}, server=old)
        self.assertEqual((code, result), (503, {"error": "f1_source_unconfigured"}))

    def test_routes_require_same_origin_token_closed_requests_and_existing_lock(self):
        request = {"op": "preview", "purpose": "manual_ingredients", "shot_ids": [MANUAL]}
        for drop in ("Origin", "X-Flow-Token"):
            self.assertEqual(self.request(request, omit=(drop,))[0], 403)
        self.assertEqual(self.request(request, overrides={"Origin": "http://127.0.0.1:9"})[0], 403)
        self.assertEqual(self.request(method="GET")[0], 404)
        self.assertEqual(self.request({**request, "output_file": "unused_fixture_name"})[0], 400)
        self.assertEqual(self.request({**request, "rate": 0})[0], 400)
        self.assertEqual(self.request(b'{"op":"preview","op":"export"}')[0], 400)
        with self.server.studio.lock:
            self.assertEqual(self.request(request)[2], {"error": "f1_busy"})
        self.assertEqual(self.preview()[0], 200)

    def test_stale_on_disk_original_plan_blocks_approved_export(self):
        q = self.approved()
        changed = studio_server.load(self.plan_path)
        changed["title"] = "Synthetic changed plan"
        studio_server.dump(self.plan_path, changed)
        self.assertEqual(self.request(self.req("export", q))[2], {"error": "f1_snapshot_stale"})
        self.assertEqual(self.request(self.req("export", q))[2], {"error": "f1_intent_unavailable"})

    def test_fresh_asset_price_and_budget_each_invalidate_the_previous_intent(self):
        q = self.approved()
        self.art_path.write_bytes(png((4, 8, 19)))
        self.assertEqual(self.request(self.req("export", q))[2], {"error": "f1_asset_changed"})
        self.art_path.write_bytes(self.art_bytes)
        q = self.preview()[2]
        self.flow_rate += 1
        self.assertEqual(self.request(self.req("confirm", q))[2], {"error": "f1_snapshot_stale"})
        q = self.preview()[2]
        self.flow_cap -= 1
        self.assertEqual(self.request(self.req("confirm", q))[2], {"error": "f1_snapshot_stale"})
        self.assertGreaterEqual(self.rate_reads, 6)

    def test_injected_reader_errors_return_fixed_codes_and_clear_the_intent(self):
        runtime = self.server.studio.f1_manual
        trusted = runtime.source

        def failing_reader(*args):
            raise RuntimeError("synthetic private callback diagnostic")

        for field, code in (("read_manifest", "f1_source_unavailable"), ("read_pricing", "f1_pricing_unavailable")):
            with self.subTest(field=field):
                quote = self.approved()
                runtime.source = replace(trusted, **{field: failing_reader})
                try:
                    status, headers, payload = self.request(self.req("export", quote))
                    self.assertEqual((status, payload), (503, {"error": code}))
                    self.assertEqual(headers["Cache-Control"], "no-store")
                finally:
                    runtime.source = trusted
                self.assertEqual(self.request(self.req("export", quote))[2], {"error": "f1_intent_unavailable"})

    def test_tier_conflicts_are_refused_before_rate_or_media_fallback(self):
        before = self.rate_reads
        self.assertEqual(self.preview((MIX,), "mixed_review")[2], {"error": "reference_roles"})
        self.assertEqual(self.preview((WAN,), "mixed_review")[2], {"error": "unsupported_mode"})
        self.assertEqual(self.rate_reads, before)

    def test_only_selected_project_root_staged_asset_is_resolved(self):
        self.art_path.unlink()
        (self.root / self.art_path.name).write_bytes(self.art_bytes)
        status, _, error = self.preview()
        self.assertEqual((status, error), (409, {"error": "f1_snapshot_unavailable"}))
        self.assertNotIn(str(self.root), json.dumps(error))


if __name__ == "__main__":
    unittest.main()
