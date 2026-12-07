import copy
import json
import tempfile
import unittest
from pathlib import Path

from support import ROOT, example
from scripts.quote_gate import compile_veo_prompt, estimate_quote, render_director_board_html, validate_project_plan


class QuoteTests(unittest.TestCase):
    def test_examples(self):
        for mode in ("live_wallpaper", "tvc_trailer"):
            p = example(mode)
            self.assertEqual(validate_project_plan(p), [])
            self.assertEqual(estimate_quote(p)["total_flow_credits"], 10)

    def test_recursive_redlines(self):
        for token in ("gflow-cli", "ffroliva", "/Applications/Editroom.app", "headless reCAPTCHA"):
            p = example()
            p["shots"][0]["prompt_5block"]["hard_negatives"] = token
            self.assertTrue(any(e.startswith("[REDLINE_VIOLATION]") for e in validate_project_plan(p)))
            self.assertFalse(estimate_quote(p)["can_proceed"])

    def test_native_resolution(self):
        p = example()
        p["shots"][0]["native_download_res"] = "1080p"
        self.assertTrue(validate_project_plan(p)[0].startswith("[REDLINE_VIOLATION]"))

    def test_output_isolation(self):
        for path in (ROOT/"generated", Path.home()/".gemini/config/plugins/movie"):
            self.assertTrue(validate_project_plan(example(), path)[0].startswith("[REDLINE_VIOLATION]"))

    def test_confirmation_threshold(self):
        p = example()
        shot = p["shots"][0]
        p["shots"] = [dict(copy.deepcopy(shot), shot_id=f"S{i}", candidates_multiplier=4) for i in range(5)]
        self.assertTrue(estimate_quote(p)["can_proceed"])
        p["shots"].append(dict(shot, shot_id="extra"))
        self.assertTrue(estimate_quote(p)["requires_double_confirm"])
        self.assertFalse(estimate_quote(p)["can_proceed"])
        p["quote_budget"]["double_confirmed"] = True
        self.assertTrue(estimate_quote(p)["can_proceed"])
        p["quote_budget"]["approved_by_user"] = False
        self.assertFalse(estimate_quote(p)["can_proceed"])

    def test_provider_pricing(self):
        p = example()
        p["shots"][0].update(duration_sec=2, candidates_multiplier=3)
        for provider, key, expected in (("flow_inbox","total_flow_credits",30),
                                       ("volcengine_seedance","total_cny",6),
                                       ("gemini_veo_api","total_usd",2.1)):
            p["provider"] = provider
            self.assertEqual(estimate_quote(p)[key], expected)
        p["shots"][0].update(kind="static_4k_brand", image_model="nano_banana_2")
        p["provider"] = "flow_inbox"
        self.assertEqual(estimate_quote(p)["total_flow_credits"], 6)

    def test_schema_sync_optional_fields(self):
        schema = json.loads((ROOT / "schemas/project_plan.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(schema["properties"]["quote_budget"]["properties"]["double_confirmed"]["type"], "boolean")
        self.assertEqual(
            schema["properties"]["shots"]["items"]["properties"]["image_model"]["enum"],
            ["local", "nano_banana_2"],
        )
        p = example()
        p["quote_budget"]["double_confirmed"] = "yes"
        p["shots"][0]["image_model"] = "invalid_model"
        errors = validate_project_plan(p)
        self.assertTrue(any("double_confirmed" in e for e in errors))
        self.assertTrue(any("image_model" in e for e in errors))

    def test_invalid_enum_and_structure(self):
        p = example()
        p["fps"] = True
        del p["shots"][0]["duration_sec"]
        self.assertEqual(len(validate_project_plan(p)), 2)

    def test_texture_conflict(self):
        p = example("tvc_trailer")
        p["shots"][1].update(texture_class="solid_cream")
        p["shots"][1]["prompt_5block"]["single_continuous_action"] = "A splash"
        self.assertIn("solid_cream", validate_project_plan(p)[0])

    def test_prompts(self):
        p = example("tvc_trailer")
        prompt = compile_veo_prompt(p["shots"][1], p["mode"])
        self.assertEqual(len(prompt.splitlines()), 5)
        self.assertIn("ZERO", prompt)
        self.assertIn("Pure close-up dry ASMR foley ONLY, strictly NO background music, NO piano, NO voices", prompt)
        prompt = compile_veo_prompt({}, "live_wallpaper")
        self.assertIn("Strictly locked-off static camera, zero camera movement, zero pan, zero zoom", prompt)
        self.assertIn("returning naturally to the exact initial frame", prompt)

    def test_offline_board(self):
        p = example()
        p["title"] = "<b>Title</b>"
        with tempfile.TemporaryDirectory() as tmp:
            page = render_director_board_html(p, estimate_quote(p), Path(tmp)/"board.html").read_text(encoding="utf-8")
        for fragment in ("&lt;b&gt;", "lock_same_first_last_frame", "720p", "inbox/W01_loop.mp4", "clipboard.writeText", "10 Flow"):
            self.assertIn(fragment, page)
        self.assertNotIn("<script src", page)
