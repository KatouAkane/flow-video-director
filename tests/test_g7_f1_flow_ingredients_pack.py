"""Synthetic physical ZIP verification: no provider, account, actual art or paths."""

import hashlib
import io
import json
import stat
import sys
import unittest
import zipfile
from dataclasses import FrozenInstanceError, replace
from datetime import date
from pathlib import Path
from unittest.mock import patch

from PIL import Image, PngImagePlugin

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "flow-director"))

from scripts import f1_flow_ingredients_pack as packer  # noqa: E402
from scripts.f1_flow_ingredients_pack import (  # noqa: E402
    ImageProvenance, ManualMaterial, ManualShot, PackError, PinnedBlob, PromptFive,
    build_manual_ingredients_pack, manual_material_sha256,
)
from scripts.f1_gate0_binding import (  # noqa: E402
    AssetEvidence, BindingError, Budget, ConfirmationStep, LocalApprovalAuthority, LocalConfirmation,
    PriceEvidence, QuoteInput, QuoteScope, ShotInput, bind_workloads, build_quote,
)


START = date(2026, 2, 1)
TODAY = date(2026, 2, 4)
END = date(2026, 2, 7)
FIGURE = "synthetic_private_figure_token"
PROP = "synthetic_private_props_token"
ACCOUNT = "synthetic_private_flow_profile"
PRICE_SOURCE = "synthetic_private_rate_note"
OWNER_EVENT = "synthetic_private_primary_event"
SECOND_EVENT = "synthetic_private_second_event"
PROMPT = PromptFive("Late afternoon light", "Hand-painted paper and fabric", "A scarf moves in the wind",
                    "No lettering or logos", "Soft fabric rustle")


def sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode("ascii")).hexdigest()


def png(*, width=7, height=5, transparent=True, color=(35, 89, 123, 255), metadata=False):
    out = io.BytesIO()
    info = None
    if metadata:
        info = PngImagePlugin.PngInfo()
        info.add_text("Comment", "Synthetic metadata outside the approved PNG subset")
    with Image.new("RGBA", (width, height), color) as img:
        if transparent:
            img.putpixel((0, 0), (color[0], color[1], color[2], 0))
        img.save(out, format="PNG", pnginfo=info)
    return out.getvalue()


def approval(authority, current):
    quote = build_quote(current)
    primary = LocalConfirmation(quote.scope_sha256, quote.revision, OWNER_EVENT, ConfirmationStep.PRIMARY)
    high = (LocalConfirmation(quote.scope_sha256, quote.revision, SECOND_EVENT, ConfirmationStep.HIGH_VALUE, OWNER_EVENT)
            if quote.requires_second_confirmation else None)
    return authority.issue(current, primary, high)


def fixture(authority, *, raw_figure=None, purpose="manual_ingredients", per_candidate=13):
    first_image = {"token": FIGURE, "role": "ingredient_cutout"}
    prop = {"token": PROP, "role": "ingredient_prop"}
    is_ark = purpose == "ark_request_draft"
    if is_ark:
        first_image = {"token": FIGURE, "role": "first_frame", "declared_aspect_ratio": "16:9"}
        specs = (("synthetic_shot_a", "16:9", 1, [first_image]),)
    else:
        specs = (("synthetic_shot_a", "16:9", 2, [first_image, prop]),
                 ("synthetic_shot_b", "9:16", 1, [{**first_image, "role": "ingredient_character"}]))
    material = ManualMaterial(sha("original-fixture-plan"), tuple(ManualShot(s[0], PROMPT) for s in specs),
                              tuple(ImageProvenance(t, sha("original-" + t), "owner_authored", "LicenseRef-Owner")
                                    for t in ((FIGURE,) if is_ark else (FIGURE, PROP))))
    source = manual_material_sha256(material)
    scope = QuoteScope("synthetic_private_project", "synthetic_private_mount", "synthetic_private_session",
                       "synthetic_private_intent", purpose, source, 1, ACCOUNT, "synthetic_private_ark_profile")
    assets = {FIGURE: png() if raw_figure is None else raw_figure}
    if not is_ark:
        assets[PROP] = png(transparent=False, color=(61, 32, 6, 255))
    evidence = tuple(AssetEvidence(t, "image", sha(b), len(b)) for t, b in assets.items())
    shots = tuple(ShotInput({"shot_id": sid, "provider_tier": "tier3_commercial_hero", "mode": "ark_first" if is_ark else "veo_ingredients",
                            "aspect_ratio": ratio, "timeline_ms": 6250, "references": refs, "render_seconds": 8,
                            **({"model": "doubao-seedance-2-5-260628"} if is_ark else {"audio_policy": "keep_asmr_foley"})}, candidates)
                  for sid, ratio, candidates, refs in specs)
    rates = tuple(PriceEvidence(w.plan.shot.shot_id, w.sha256, w.venue,
                                scope.ark_account_scope if is_ark else ACCOUNT, "cny_fen" if is_ark else "flow_credits",
                                per_candidate, "provider_published", PRICE_SOURCE, sha("fictional-price-source"), START, END)
                  for w in bind_workloads(scope, shots, evidence))
    current = QuoteInput(scope, shots, evidence, rates, Budget("synthetic_private_budget", START, END, 1000, 1000, None), TODAY)
    quote = build_quote(current)
    blobs = tuple(PinnedBlob(quote.scope_sha256, token, data) for token, data in assets.items())
    return current, material, blobs, approval(authority, current)


def rebind(authority, current, material):
    scope = replace(current.scope, source_plan_sha256=manual_material_sha256(material))
    w = bind_workloads(scope, current.shots, current.assets)
    rates = tuple(replace(p, workload_sha256=row.sha256) for p, row in zip(current.prices, w))
    fresh = replace(current, scope=scope, prices=rates)
    return fresh, approval(authority, fresh)


class F1ManualIngredientsPackTests(unittest.TestCase):
    def setUp(self):
        self.authority = LocalApprovalAuthority(bytes(range(32)))  # synthetic non-secret test key
        self.current, self.material, self.blobs, self.receipt = fixture(self.authority)

    def make(self):
        return build_manual_ingredients_pack(self.authority, self.receipt, self.current, self.material, self.blobs)

    def rejects(self, error, code, receipt=None, current=None, material=None, blobs=None):
        with self.assertRaises(error) as ctx:
            build_manual_ingredients_pack(self.authority, self.receipt if receipt is None else receipt,
                                          self.current if current is None else current,
                                          self.material if material is None else material,
                                          self.blobs if blobs is None else blobs)
        self.assertEqual((ctx.exception.code, str(ctx.exception)), (code, code))

    def test_real_zip_contains_the_exact_approved_images_prompt_blocks_and_credits(self):
        bundle = self.make()
        self.assertEqual(bundle.name, "flow_ingredients.zip")
        self.assertEqual(bundle.sha256, sha(bundle.contents))
        with zipfile.ZipFile(io.BytesIO(bundle.contents)) as z:
            self.assertIsNone(z.testzip())
            names = z.namelist()
            self.assertEqual(names, ["flow_ingredients/manifest.json", "flow_ingredients/README.txt",
                                     "flow_ingredients/shots/001/prompt.txt", "flow_ingredients/shots/002/prompt.txt",
                                     "flow_ingredients/assets/001.png", "flow_ingredients/assets/002.png"])
            self.assertTrue(all(i.compress_type == zipfile.ZIP_STORED and i.date_time == (1980, 1, 1, 0, 0, 0)
                                and stat.S_ISREG(i.external_attr >> 16) for i in z.infolist()))
            manifest = json.loads(z.read(names[0]))
            self.assertEqual((manifest["model"], manifest["resolution"], manifest["manual_only"]), ("Veo 3.1 Lite", "720p", True))
            self.assertEqual(manifest["source_plan_sha256"], self.material.original_plan_sha256)
            self.assertEqual(manifest["material_sha256"], self.current.scope.source_plan_sha256)
            self.assertEqual(manifest["quote_revision"], self.receipt.revision)
            self.assertEqual((manifest["flow_credits_upper_bound"], manifest["pricing_as_of"]), (39, TODAY.isoformat()))
            rows = manifest["shots"]
            self.assertEqual([(r["aspect_ratio"], r["render_seconds"], r["timeline_ms"], r["credits_upper_bound"]) for r in rows],
                             [("16:9", 8, 6250, 26), ("9:16", 8, 6250, 13)])
            self.assertEqual(rows[0]["editorial_audio_policy"], "keep_asmr_foley")
            self.assertEqual(rows[0]["ingredients"], [{"role": "ingredient_cutout", "file": "assets/001.png"},
                                                      {"role": "ingredient_prop", "file": "assets/002.png"}])
            self.assertEqual(rows[1]["ingredients"], [{"role": "ingredient_character", "file": "assets/001.png"}])
            self.assertEqual(z.read(names[2]).decode().splitlines(), ["Framing And Light: Late afternoon light",
                             "Subject And Texture: Hand-painted paper and fabric", "Single Continuous Action: A scarf moves in the wind",
                             "Hard Negatives: No lettering or logos", "Audio Foley Suffix: Soft fabric rustle"])
            for entry, pinned, source in zip(manifest["assets"], self.blobs, self.material.provenance):
                raw = z.read("flow_ingredients/" + entry["file"])
                self.assertEqual((raw, entry["sha256"], entry["bytes"]), (pinned.contents, sha(raw), len(raw)))
                self.assertEqual(entry["original_sha256"], source.original_sha256)
                self.assertEqual(entry["declared_rights"], "owner_authored")
                with Image.open(io.BytesIO(raw)) as decoded:
                    decoded.load()
                    self.assertEqual(decoded.size, (entry["width"], entry["height"]))
            public_text = b"\n".join(z.read(n) for n in names if not n.endswith(".png"))
            for hidden in (FIGURE, PROP, ACCOUNT, PRICE_SOURCE, OWNER_EVENT, self.current.scope.project_id,
                           self.current.scope.session_id, self.current.scope.mount_id, self.current.scope.intent_id,
                           self.current.budget.policy_id, self.receipt.scope_sha256, self.receipt.seal.hex()):
                self.assertNotIn(hidden.encode(), public_text)
            self.assertNotIn(self.receipt.seal, bundle.contents)

    def test_bundle_is_byte_stable_and_immutable_across_equivalent_evidence_order(self):
        first = self.make()
        current = replace(self.current, assets=self.current.assets[::-1], prices=self.current.prices[::-1])
        material = replace(self.material, provenance=self.material.provenance[::-1])
        repeated = build_manual_ingredients_pack(self.authority, self.receipt, current, material, self.blobs[::-1])
        self.assertEqual(repeated, first)
        self.assertNotIn("contents=", repr(first))
        with self.assertRaises(FrozenInstanceError):
            first.sha256 = sha("not-owner-authority")

    def test_large_valid_png_crosses_decode_windows_without_reencoding(self):
        raw = png(width=181, height=179)
        current, material, blobs, receipt = fixture(self.authority, raw_figure=raw)
        bundle = build_manual_ingredients_pack(self.authority, receipt, current, material, blobs)
        with zipfile.ZipFile(io.BytesIO(bundle.contents)) as z:
            decoded = z.read("flow_ingredients/assets/001.png")
            self.assertEqual(decoded, raw)
            with Image.open(io.BytesIO(decoded)) as img:
                img.load()
                self.assertEqual(img.size, (181, 179))
                self.assertEqual(img.getpixel((0, 0))[-1], 0)

    def test_stale_receipt_scope_price_and_public_digest_cannot_publish(self):
        self.rejects(BindingError, "stale_revision", current=replace(self.current, prices=()))
        self.rejects(BindingError, "stale_revision", current=replace(self.current, as_of=date(2026, 2, 9)))
        self.rejects(BindingError, "stale_revision", current=replace(self.current, scope=replace(self.current.scope, edit_generation=2)))
        self.rejects(BindingError, "approval_scope_changed",
                     current=replace(self.current, scope=replace(self.current.scope, session_id="another_session")))
        self.rejects(BindingError, "invalid_approval", receipt=self.receipt.revision)
        unpriced = replace(self.current, prices=())
        self.assertFalse(build_quote(unpriced).eligible_for_local_confirmation)
        with self.assertRaisesRegex(BindingError, "quote_not_eligible"):
            approval(self.authority, unpriced)

    def test_packaging_checks_the_real_high_credit_receipt(self):
        current, material, blobs, receipt = fixture(self.authority, per_candidate=81)
        self.assertTrue(build_quote(current).requires_second_confirmation)
        self.rejects(BindingError, "invalid_approval", receipt=replace(receipt, high_event_id=None),
                     current=current, material=material, blobs=blobs)
        self.assertTrue(build_manual_ingredients_pack(self.authority, receipt, current, material, blobs).contents)

    def test_edited_prompt_source_or_rights_needs_a_fresh_approval(self):
        edited = replace(self.material.shots[0], prompt=replace(PROMPT, framing_and_light="Early morning light"))
        for changed in [replace(self.material, shots=(edited, self.material.shots[1])),
                        replace(self.material, original_plan_sha256=sha("another-fixture-plan")),
                        replace(self.material, provenance=(replace(self.material.provenance[0], rights="owner_licensed"),
                                                           self.material.provenance[1]))]:
            self.rejects(PackError, "stale_manual_material", material=changed)
        bad = replace(edited, prompt=replace(PROMPT, hard_negatives="Do not include synthetic/path references"))
        self.rejects(PackError, "invalid_prompt", material=replace(self.material, shots=(bad, self.material.shots[1])))

    def test_even_signed_material_must_cover_only_exact_quote_shots_and_references(self):
        for material, code in [(replace(self.material, shots=self.material.shots[:1]), "shot_coverage"),
                               (replace(self.material, provenance=self.material.provenance[:1]), "provenance_coverage")]:
            current, receipt = rebind(self.authority, self.current, material)
            self.rejects(PackError, code, receipt=receipt, current=current, material=material)

    def test_blob_scope_count_and_physical_bytes_are_rechecked(self):
        one, two = self.blobs
        self.rejects(PackError, "asset_coverage", blobs=(one,))
        self.rejects(PackError, "asset_coverage", blobs=(one, one))
        self.rejects(PackError, "asset_scope_changed", blobs=(replace(one, scope_sha256=sha("other_scope")), two))
        edited = png(color=(79, 41, 6, 255))
        self.rejects(PackError, "stale_asset_bytes", blobs=(replace(one, contents=edited), two))
        with patch.object(packer, "_MAX_IMAGE_BYTES", len(one.contents) - 1):
            self.rejects(PackError, "pack_size_limit")

    def test_matching_sha_is_not_enough_for_invalid_metadata_or_opaque_cutout(self):
        for image, code in [(b"Illustrative bytes, not a PNG", "invalid_png"),
                            (png(metadata=True), "invalid_png"), (png()[:-1], "invalid_png"),
                            (png(transparent=False), "cutout_alpha_required")]:
            with self.subTest(code=code, size=len(image)):
                current, material, blobs, receipt = fixture(self.authority, raw_figure=image)
                self.rejects(PackError, code, receipt=receipt, current=current, material=material, blobs=blobs)

    def test_separately_approved_ark_draft_cannot_generate_a_google_pack(self):
        current, material, blobs, receipt = fixture(self.authority, purpose="ark_request_draft")
        self.assertEqual(build_quote(current).lines[0].work.venue, "ark_cn_draft")
        self.rejects(PackError, "manual_scope_only", receipt=receipt, current=current, material=material, blobs=blobs)


if __name__ == "__main__":
    unittest.main()
