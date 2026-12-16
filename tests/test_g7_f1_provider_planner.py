"""Portable F1 fixtures: synthetic handles only, no provider, files, or media."""

import sys
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "flow-director"))

from scripts.f1_provider_planner import (  # noqa: E402
    ArkRequestDraft,
    MotionPlan,
    PlanningError,
    VeoIngredientsDraft,
    plan_shot,
)


T0 = "tier0_local_ae_60fps"
T1 = "tier1_local_comfy_wan5b"
T2 = "tier2_cloud_comfy_s2v"
T3 = "tier3_commercial_hero"
ARK20 = "doubao-seedance-2-0-260128"
ARK25 = "doubao-seedance-2-5-260628"


def ref(token, role, ratio=None):
    entry = {"token": token, "role": role}
    if ratio is not None:
        entry["declared_aspect_ratio"] = ratio
    return entry


def spec(tier, mode, refs=(), **values):
    return {
        "shot_id": "synthetic_shot_01", "provider_tier": tier, "mode": mode,
        "timeline_ms": 6250, "aspect_ratio": "16:9", "references": list(refs), **values,
    }


def ark(model, mode, refs, **values):
    return spec(T3, mode, refs, **{"model": model, "render_seconds": 8, **values})


FIRST = ref("synthetic_first", "first_frame", "16:9")
LAST = ref("synthetic_last", "last_frame", "16:9")
VOCAL = ref("synthetic_vocal_clip", "musewish_dry_vocal_segment")
PROP = ref("synthetic_prop", "ingredient_prop")
OMNI = ref("synthetic_view", "reference_image")


class F1ProviderPlannerTests(unittest.TestCase):
    def rejects(self, value, code):
        with self.assertRaises(PlanningError) as ctx:
            plan_shot(value)
        self.assertEqual(ctx.exception.code, code)
        self.assertEqual(str(ctx.exception), code)

    def test_tier0_is_a_60fps_local_plan_without_provider_options(self):
        local = plan_shot(spec(T0, "code_motion", aspect_ratio="1:1"))
        self.assertIsInstance(local, MotionPlan)
        self.assertEqual((local.kind, local.fps, local.references), ("motion_plan", 60, ()))
        self.assertEqual(local.shot.timeline_ms, 6250)
        self.rejects(spec(T0, "code_motion", [FIRST]), "reference_roles")
        self.rejects(spec(T0, "code_motion", model=ARK20), "invalid_option")
        self.rejects(spec(T0, "ark_first", [FIRST]), "unsupported_mode")

    def test_tier1_wan5b_start_only_never_drops_a_tail(self):
        for height in (480, 540):
            with self.subTest(height=height):
                draft = plan_shot(spec(T1, "wan5b_start", [FIRST], draft_height=height))
                self.assertEqual(draft.draft_height, height)
                self.assertEqual([r.role for r in draft.references], ["first_frame"])
                self.assertIsNone(draft.fps)
        self.rejects(spec(T1, "wan5b_start", [FIRST, LAST], draft_height=480), "unsupported_mode")
        self.rejects(spec(T1, "wan5b_start", [LAST], draft_height=540), "unsupported_mode")
        self.rejects(spec(T1, "wan14b_flf2v", [FIRST, LAST]), "unsupported_mode")
        self.rejects(spec(T1, "wan5b_start", [FIRST], draft_height=480.0), "invalid_option")
        self.rejects(spec(T1, "wan5b_start", [], draft_height=480), "reference_roles")

    def test_tier2_keeps_dry_speech_and_two_image_flf2v_distinct(self):
        voice = plan_shot(spec(T2, "wan14b_s2v", [FIRST, VOCAL]))
        self.assertEqual(tuple(r.role for r in voice.references), ("first_frame", "musewish_dry_vocal_segment"))
        tail = plan_shot(spec(T2, "wan14b_flf2v", [FIRST, LAST]))
        self.assertEqual(tuple(r.role for r in tail.references), ("first_frame", "last_frame"))
        self.rejects(spec(T2, "wan14b_s2v", [FIRST, LAST]), "reference_roles")
        self.rejects(spec(T2, "wan14b_s2v", [FIRST]), "reference_roles")
        self.rejects(spec(T2, "wan14b_s2v", [FIRST, ref("synth_mix", "wet_mix")]), "reference_roles")
        self.rejects(spec(T2, "wan14b_flf2v", [FIRST, LAST, VOCAL]), "reference_roles")
        self.rejects(spec(T2, "wan14b_s2v", [FIRST, {**VOCAL, "declared_aspect_ratio": "16:9"}]), "invalid_reference")

    def test_veo_ingredients_manual_only_8_seconds_720p_two_ratios(self):
        refs = [ref("synthetic_char", "ingredient_character"), PROP, ref("synthetic_set", "ingredient_scene")]
        for ratio in ("16:9", "9:16"):
            for policy in ("keep_veo_dialogue", "keep_asmr_foley", "mute_for_mv"):
                with self.subTest(ratio=ratio, policy=policy):
                    draft = plan_shot(spec(T3, "veo_ingredients", refs, aspect_ratio=ratio,
                                           render_seconds=8, audio_policy=policy))
                    self.assertIsInstance(draft, VeoIngredientsDraft)
                    self.assertEqual((draft.model, draft.kind), ("Veo 3.1 Lite", "manual_ingredients_draft"))
                    self.assertTrue(draft.manual_only)
                    self.assertEqual((draft.shot.timeline_ms, draft.shot.aspect_ratio), (6250, ratio))
                    self.assertEqual((draft.render_seconds, draft.resolution, draft.audio_policy), (8, "720p", policy))
                    self.assertEqual([r.token for r in draft.ingredients], [r["token"] for r in refs])

    def test_veo_rejects_square_non_eight_seconds_and_non_ingredients(self):
        def veo(refs, **values):
            return spec(T3, "veo_ingredients", refs, **{"render_seconds": 8, "audio_policy": "mute_for_mv", **values})

        self.rejects(veo([PROP], aspect_ratio="1:1"), "unsupported_aspect")
        for seconds in (4, 6, 8.0, 9, True):
            self.rejects(veo([PROP], render_seconds=seconds), "invalid_duration")
        self.rejects(veo([FIRST, PROP]), "reference_roles")
        self.rejects(veo([]), "reference_roles")
        self.rejects(veo([ref(f"synth_{n}", "ingredient_cutout") for n in range(4)]), "reference_roles")
        self.rejects(veo([PROP], audio_policy="upload_and_keep"), "invalid_option")
        self.rejects(veo([PROP], model=ARK25), "invalid_option")

    def test_seedance_model_and_mode_matrix_produces_distinct_offline_drafts(self):
        for model in (ARK20, ARK25):
            for mode, refs in [("ark_first", [FIRST]), ("ark_first_last", [FIRST, LAST]), ("ark_omni_images", [OMNI])]:
                with self.subTest(model=model, mode=mode):
                    draft = plan_shot(ark(model, mode, refs))
                    self.assertIsInstance(draft, ArkRequestDraft)
                    self.assertEqual((draft.kind, draft.model, draft.mode), ("ark_request_draft", model, mode))
                    self.assertEqual((draft.shot.timeline_ms, draft.duration, draft.resolution), (6250, 8, "720p"))
                    omni = mode == "ark_omni_images"
                    self.assertEqual(draft.ratio, "adaptive" if model == ARK25 and not omni else "16:9")
                    self.assertEqual(draft.omni_reference_task_type, "reference" if model == ARK25 and omni else None)
                    self.assertEqual([(s.role, s.type, s.slot_token) for s in draft.image_slots],
                                     [(r["role"], "image_url", r["token"]) for r in refs])
                    self.assertTrue(all(not hasattr(s, "url") for s in draft.image_slots))
                    self.assertFalse(hasattr(draft, "endpoint"))

    def test_seedance_exclusive_roles_fail_without_fallback(self):
        for model in (ARK20, ARK25):
            for mode, refs in [
                ("ark_first", [LAST]), ("ark_first", [FIRST, OMNI]),
                ("ark_first_last", [LAST, FIRST]), ("ark_first_last", [FIRST, LAST, OMNI]),
                ("ark_first_last", [FIRST, LAST, VOCAL]), ("ark_omni_images", [FIRST, OMNI]),
                ("ark_omni_images", [OMNI, OMNI]), ("ark_omni_images", []),
            ]:
                with self.subTest(model=model, mode=mode, roles=[r["role"] for r in refs]):
                    self.rejects(ark(model, mode, refs), "invalid_reference" if refs == [OMNI, OMNI] else "reference_roles")
        locked_loop = plan_shot(ark(ARK25, "ark_first_last", [FIRST, {**FIRST, "role": "last_frame"}]))
        self.assertEqual(locked_loop.image_slots[0].slot_token, locked_loop.image_slots[1].slot_token)

    def test_seedance_duration_and_reference_count_bounds_are_model_specific(self):
        for model, maximum, limit in ((ARK20, 15, 9), (ARK25, 30, 30)):
            refs = [ref(f"synth_image_{n}", "reference_image") for n in range(limit)]
            for seconds in (4, maximum):
                self.assertEqual(plan_shot(ark(model, "ark_omni_images", refs, render_seconds=seconds)).duration, seconds)
            for seconds in (-1, 3, maximum + 1, 4.0, True):
                self.rejects(ark(model, "ark_omni_images", refs, render_seconds=seconds), "invalid_duration")
            self.rejects(ark(model, "ark_omni_images", [*refs, OMNI]),
                         "reference_roles" if model == ARK20 else "invalid_reference")
        self.rejects(ark("unverified_variant", "ark_first", [FIRST]), "unsupported_model")

    def test_seedance_25_adaptive_validates_declared_frame_ratios(self):
        portrait = ref("synth_portrait", "first_frame", "9:16")
        self.assertEqual(plan_shot(ark(ARK25, "ark_first", [portrait], aspect_ratio="9:16")).ratio, "adaptive")
        self.rejects(ark(ARK25, "ark_first", [portrait]), "unsupported_aspect")
        self.rejects(ark(ARK25, "ark_first_last", [FIRST, ref("synth_unbound", "last_frame")]), "unsupported_aspect")
        self.assertEqual(plan_shot(ark(ARK20, "ark_first", [ref("synth_square", "first_frame")],
                                       aspect_ratio="1:1")).ratio, "1:1")

    def test_closed_inputs_reject_approve_path_and_noncanonical_values(self):
        valid = spec(T0, "code_motion")
        self.rejects([], "invalid_shape")
        self.rejects({**valid, "approved_by_user": True}, "invalid_shape")
        self.rejects({**valid, "provider_tier": "fallback"}, "unsupported_tier")
        self.rejects({**valid, "timeline_ms": 6250.0}, "invalid_duration")
        self.rejects({**valid, "timeline_ms": 499}, "invalid_duration")
        self.rejects({**valid, "timeline_ms": 30_001}, "invalid_duration")
        self.rejects({**valid, "shot_id": "synthetic/file"}, "invalid_reference")
        self.rejects(ark(ARK20, "ark_first", [{**FIRST, "path": "synthetic_frame.png"}]), "invalid_shape")
        self.rejects(ark(ARK20, "ark_first", [{**FIRST, "token": "synthetic_frame.png"}]), "invalid_reference")
        self.rejects(ark(ARK20, "ark_first", [{**FIRST, "token": "x" * 49}]), "invalid_reference")

    def test_returns_frozen_copies_without_changing_the_input(self):
        raw = ark(ARK25, "ark_first_last", [dict(FIRST), dict(LAST)])
        items = raw["references"]
        draft = plan_shot(raw)
        self.assertEqual(items, [FIRST, LAST])
        items[0]["token"] = "edited_handle"
        items.clear()
        self.assertEqual(tuple(s.slot_token for s in draft.image_slots), ("synthetic_first", "synthetic_last"))
        with self.assertRaises(FrozenInstanceError):
            draft.duration = 4
        with self.assertRaises(FrozenInstanceError):
            draft.image_slots[0].slot_token = "replacement"


if __name__ == "__main__":
    unittest.main()
