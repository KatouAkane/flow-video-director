"""Synthetic offline contracts. Dates/prices/keys below are illustrative only."""

import hashlib
import sys
import unittest
from dataclasses import FrozenInstanceError, replace
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "flow-director"))

from scripts.f1_gate0_binding import (  # noqa: E402
    AssetEvidence, BindingError, Budget, ConfirmationStep, LocalApprovalAuthority,
    LocalConfirmation, PriceEvidence, QuoteInput, QuoteScope, ShotInput, bind_workloads, build_quote,
)
from scripts.f1_provider_planner import PlanningError  # noqa: E402


OPEN = date(2026, 1, 1)
MID = date(2026, 1, 8)
END = date(2026, 1, 14)
FLOW_SCOPE = "synthetic_flow_profile"
ARK_SCOPE = "synthetic_ark_profile"


def sha(text):
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def shot(kind, candidates):
    art = {"token": "synthetic_art", "role": "first_frame", "declared_aspect_ratio": "16:9"}
    voice = {"token": "synthetic_dry", "role": "musewish_dry_vocal_segment"}
    rows = {
        "local": ("tier0_local_ae_60fps", "code_motion", [], {}),
        "wan5b": ("tier1_local_comfy_wan5b", "wan5b_start", [art], {"draft_height": 480}),
        "cloud": ("tier2_cloud_comfy_s2v", "wan14b_s2v", [art, voice], {}),
        "veo": ("tier3_commercial_hero", "veo_ingredients", [{**art, "role": "ingredient_character"}],
                 {"render_seconds": 8, "audio_policy": "mute_for_mv"}),
        "ark": ("tier3_commercial_hero", "ark_first", [art],
                 {"render_seconds": 9, "model": "doubao-seedance-2-5-260628"}),
    }
    tier, mode, refs, extras = rows[kind]
    return ShotInput({"shot_id": kind, "provider_tier": tier, "mode": mode, "references": refs,
                      "aspect_ratio": "16:9", "timeline_ms": 6_250, **extras}, candidates)


def scenario(kinds=("veo",), purpose="manual_ingredients", *, counts=None, amounts=None):
    counts = counts or {}
    amounts = {"veo": 11, "ark": 127} if amounts is None else amounts
    scope = QuoteScope("synthetic_project", "mount_a", "session_a", "intent_a", purpose,
                       sha("illustrative-plan"), 3, FLOW_SCOPE, ARK_SCOPE)
    shots = tuple(shot(k, counts.get(k, 1)) for k in kinds)
    tokens = {r["token"] for s in shots for r in s.spec["references"]}
    assets = tuple(AssetEvidence(t, "musewish_dry_vocal_segment" if t == "synthetic_dry" else "image", sha(t), 271)
                   for t in sorted(tokens))
    prices = []
    for item in bind_workloads(scope, shots, assets):
        sid = item.plan.shot.shot_id
        if sid in amounts:
            flow = sid == "veo"
            prices.append(PriceEvidence(sid, item.sha256, item.venue, FLOW_SCOPE if flow else ARK_SCOPE,
                                        "flow_credits" if flow else "cny_fen", amounts[sid], "provider_published",
                                        "synthetic_rate_card", sha(f"not-an-actual-rate-{sid}"), OPEN, END))
    budget = Budget("synthetic_budget_policy", OPEN, END, 1000, 1000, 0)
    return QuoteInput(scope, shots, assets, tuple(prices), budget, MID)


def event(quote, event_id="owner_primary_fixture", step=ConfirmationStep.PRIMARY, paired=None):
    return LocalConfirmation(quote.scope_sha256, quote.revision, event_id, step, paired)


class F1Gate0BindingTests(unittest.TestCase):
    def setUp(self):
        self.authority = LocalApprovalAuthority(bytes(range(32)))  # deliberately public test bytes

    def rejects(self, code, fn, *args):
        with self.assertRaises(BindingError) as ctx:
            fn(*args)
        self.assertEqual(ctx.exception.code, code)
        self.assertEqual(str(ctx.exception), code)

    def receipt(self, data):
        quote = build_quote(data)
        return self.authority.issue(data, event(quote))

    def test_mixed_rows_do_not_sum_currencies_or_assume_remote_compute_is_free(self):
        value = scenario(("local", "wan5b", "cloud", "veo", "ark"), "mixed_review", counts={"veo": 3, "ark": 2})
        quote = build_quote(value)
        self.assertEqual(tuple(line.state for line in quote.lines),
                         ("local_zero", "local_zero", "compute_unpriced", "priced", "priced"))
        self.assertEqual((quote.flow_credits, quote.cny_fen, quote.usd_cents, quote.compute_millicu), (33, 254, None, None))
        self.assertEqual(quote.blockers, ("compute_unpriced",))
        self.assertFalse(quote.eligible_for_local_confirmation)
        self.rejects("quote_not_eligible", self.authority.issue, value, event(quote))
        known = build_quote(scenario(("local", "veo", "ark"), "mixed_review"))
        self.assertEqual(known.blockers, ())
        self.assertEqual(known.compute_millicu, 0)
        self.assertFalse(known.eligible_for_local_confirmation)

    def test_missing_expired_future_or_mismatched_prices_are_not_zero(self):
        value = scenario()
        p = value.prices[0]
        changes = [
            ((), "unpriced"),
            ((replace(p, valid_through=OPEN),), "price_stale"),
            ((replace(p, observed_on=END),), "price_stale"),
            ((replace(p, account_scope="other_profile"),), "price_mismatch"),
            ((replace(p, venue="ark_cn_draft"),), "price_mismatch"),
            ((replace(p, currency="cny_fen"),), "price_mismatch"),
            ((replace(p, workload_sha256=sha("different_work")),), "price_mismatch"),
        ]
        for prices, state in changes:
            with self.subTest(state=state, count=len(prices)):
                blocked = replace(value, prices=prices)
                quote = build_quote(blocked)
                self.assertEqual(quote.lines[0].state, state)
                self.assertIn(state, quote.blockers)
                self.assertIsNone(quote.flow_credits)
                self.rejects("quote_not_eligible", self.authority.issue, blocked, event(quote))
        zero = build_quote(scenario(amounts={"veo": 0}))
        self.assertEqual(zero.flow_credits, 0)
        self.assertTrue(zero.eligible_for_local_confirmation)  # explicit evidence, still requires an owner event

    def test_exact_caps_and_expiry_do_not_use_another_currency(self):
        value = scenario(("ark",), "ark_request_draft", counts={"ark": 2})
        cap = replace(value.budget, max_cny_fen=254, max_flow_credits=0, max_usd_cents=0)
        allowed = replace(value, budget=cap)
        self.assertEqual(self.authority.verify(self.receipt(allowed), allowed).cny_fen, 254)
        for budget, blocker in [
            (replace(cap, max_cny_fen=253, max_flow_credits=1_000_000), "over_cny_fen_cap"),
            (replace(cap, max_cny_fen=None, max_usd_cents=1_000_000), "missing_cny_fen_cap"),
            (replace(cap, valid_through=OPEN), "budget_stale"),
        ]:
            self.assertIn(blocker, build_quote(replace(value, budget=budget)).blockers)
        flow = scenario()
        self.assertIn("over_flow_credits_cap", build_quote(replace(flow, budget=replace(flow.budget, max_flow_credits=10))).blockers)

    def test_flow_threshold_is_strict_and_never_exceeds_200(self):
        for amount, configured, effective, second in [(200, 200, 200, False), (201, 200, 200, True),
                                                      (201, 900, 200, True), (50, 50, 50, False), (51, 50, 50, True)]:
            with self.subTest(amount=amount, configured=configured):
                value = scenario(amounts={"veo": amount})
                q = build_quote(replace(value, budget=replace(value.budget, flow_confirm_threshold=configured)))
                self.assertEqual((q.flow_confirm_threshold, q.requires_second_confirmation), (effective, second))

    def test_high_value_event_must_be_separate_current_and_linked_to_primary(self):
        value = scenario(amounts={"veo": 201})
        quote = build_quote(value)
        primary = event(quote)
        valid_high = event(quote, "owner_second_fixture", ConfirmationStep.HIGH_VALUE, primary.event_id)
        self.rejects("second_confirmation_required", self.authority.issue, value, primary)
        for bad in (replace(valid_high, event_id=primary.event_id), replace(valid_high, primary_event_id="old_primary"), primary):
            self.rejects("invalid_confirmation", self.authority.issue, value, primary, bad)
        self.rejects("stale_revision", self.authority.issue, value, primary, replace(valid_high, revision=sha("old")))
        receipt = self.authority.issue(value, primary, valid_high)
        self.assertEqual(receipt.high_event_id, valid_high.event_id)
        self.assertEqual(self.authority.verify(receipt, value), quote)

    def test_old_flags_public_hash_and_other_session_key_do_not_grant_authority(self):
        value = scenario()
        quote = build_quote(value)
        proof = self.receipt(value)
        self.rejects("invalid_confirmation", self.authority.issue, value, True)
        self.rejects("invalid_approval", self.authority.verify, quote.revision, value)
        self.rejects("invalid_approval", self.authority.verify, {"approved_by_user": True, "double_confirmed": True}, value)
        self.rejects("invalid_approval", self.authority.verify, replace(proof, primary_event_id="another_event"), value)
        other = LocalApprovalAuthority(bytes(reversed(range(32))))
        self.rejects("invalid_approval", other.verify, proof, value)
        self.assertNotIn("seal=", repr(proof))
        with self.assertRaises(PlanningError):
            build_quote(replace(value, shots=(ShotInput({**value.shots[0].spec, "approved_by_user": True}, 1),)))

    def test_receipt_cannot_move_between_project_mount_session_intent_or_purpose(self):
        value = scenario()
        proof = self.receipt(value)
        for field, new in [("project_id", "other_project"), ("mount_id", "mount_b"),
                           ("session_id", "session_b"), ("intent_id", "intent_b"),
                           ("purpose", "ark_request_draft"), ("flow_account_scope", "other_profile")]:
            with self.subTest(field=field):
                self.rejects("approval_scope_changed", self.authority.verify, proof,
                             replace(value, scope=replace(value.scope, **{field: new})))
        wrong_purpose = replace(value, scope=replace(value.scope, purpose="ark_request_draft"))
        self.assertIn("purpose_mismatch", build_quote(wrong_purpose).blockers)

    def test_current_quote_rehashes_content_generation_assets_rate_and_budget(self):
        value = scenario()
        proof = self.receipt(value)
        asset, rate, item = value.assets[0], value.prices[0], value.shots[0]
        for change in [
            replace(value, scope=replace(value.scope, source_plan_sha256=sha("edited-input"))),
            replace(value, scope=replace(value.scope, edit_generation=value.scope.edit_generation + 1)),
            replace(value, assets=(replace(asset, bytes=asset.bytes + 1),)),
            replace(value, assets=(replace(asset, sha256=sha("changed-bytes")),)),
            replace(value, prices=(replace(rate, upper_bound_per_candidate=12),)),
            replace(value, prices=(replace(rate, source_sha256=sha("new-price-source")),)),
            replace(value, budget=replace(value.budget, max_flow_credits=1200)),
            replace(value, as_of=END),
            replace(value, shots=(replace(item, candidates=2),)),
            replace(value, shots=(replace(item, spec={**item.spec, "timeline_ms": 7_000}),)),
            replace(value, shots=(replace(item, spec={**item.spec, "audio_policy": "keep_asmr_foley"}),)),
        ]:
            self.rejects("stale_revision", self.authority.verify, proof, change)

    def test_quote_is_canonical_for_same_input_but_keeps_shot_and_role_order(self):
        value = scenario(("local", "veo", "ark"), "mixed_review")
        quote = build_quote(value)
        self.assertEqual(build_quote(replace(value, prices=value.prices[::-1], assets=value.assets[::-1])), quote)
        self.assertNotEqual(build_quote(replace(value, shots=value.shots[::-1])).revision, quote.revision)
        self.assertIsInstance(quote.lines, tuple)
        with self.assertRaises(FrozenInstanceError):
            quote.revision = sha("different")
        base = scenario()
        bound = build_quote(base)
        ref = base.shots[0].spec["references"][0]
        ref["role"] = "ingredient_prop"
        self.assertEqual(bound.lines[0].work.assets[0].role, "ingredient_character")
        self.assertEqual(build_quote(base).lines[0].state, "price_mismatch")

    def test_asset_coverage_and_data_types_fail_closed(self):
        value = scenario(("cloud",), "mixed_review")
        self.rejects("asset_coverage", build_quote, replace(value, assets=()))
        self.rejects("invalid_asset_evidence", build_quote, replace(value, assets=value.assets + value.assets))
        self.rejects("asset_coverage", build_quote,
                     replace(value, assets=tuple(replace(a, kind="image") for a in value.assets)))
        self.rejects("asset_coverage", build_quote, replace(value, assets=value.assets + (
            AssetEvidence("unused_synthetic", "image", sha("unused"), 128),)))
        shot0 = value.shots[0]
        self.rejects("invalid_workloads", build_quote, replace(value, shots=(replace(shot0, candidates=True),)))
        self.rejects("duplicate_shot", build_quote, replace(value, shots=(shot0, shot0)))
        priced = scenario()
        self.rejects("invalid_price_evidence", build_quote,
                     replace(priced, prices=(replace(priced.prices[0], upper_bound_per_candidate=11.0),)))
        self.rejects("invalid_quote_input", build_quote, replace(priced, as_of=datetime(2026, 1, 8)))
        self.rejects("invalid_budget", build_quote, replace(priced, budget=replace(priced.budget, max_cny_fen=True)))


if __name__ == "__main__":
    unittest.main()
