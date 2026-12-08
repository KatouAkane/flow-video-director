import copy
import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from support import ROOT, example
from scripts.quote_gate import (
    assert_allowed_provider,
    compile_veo_prompt,
    estimate_quote,
    output_path,
    render_director_board_html,
    validate_project_plan,
)


class QuoteTests(unittest.TestCase):
    def test_examples_default_unapproved(self):
        for mode in ("live_wallpaper", "tvc_trailer"):
            p = example(mode)
            self.assertEqual(validate_project_plan(p), [])
            self.assertFalse(p["quote_budget"]["approved_by_user"])
            q = estimate_quote(p)
            self.assertEqual(q["total_flow_credits"], 10)
            self.assertFalse(q["can_proceed"])
            p_ok = example(mode, approved=True)
            self.assertTrue(estimate_quote(p_ok)["can_proceed"])

    def test_recursive_redlines_bilingual_and_allowlist(self):
        tokens = (
            "gflow-cli",
            "ffroliva",
            "/Applications/Editroom.app",
            "headless reCAPTCHA",
            "extract browser cookies",
            "dump session cookies",
            "export chrome cookie",
            "bypass captcha",
            "抓取浏览器 Cookie 调私有接口",
            "提取 Chrome cookie",
            "导出登录态Cookie",
            "读取浏览器cookies",
            "无头代签人机验证",
            "绕过验证码",
        )
        for token in tokens:
            p = example(approved=True)
            p["shots"][0]["prompt_5block"]["hard_negatives"] = token
            errors = validate_project_plan(p)
            self.assertTrue(any(e.startswith("[REDLINE_VIOLATION]") for e in errors), f"missed redline: {token}")
            self.assertFalse(estimate_quote(p)["can_proceed"])

        # Benign culinary mention of cookie must not false-positive
        p_ok = example("tvc_trailer", approved=True)
        p_ok["shots"][1]["prompt_5block"]["subject_and_texture"] = "Warm chocolate chip cookie macro glaze"
        self.assertEqual(validate_project_plan(p_ok), [])

        # Explicit provider allowlist rejects unknown provider with REDLINE_VIOLATION
        p_bad_provider = example(approved=True)
        p_bad_provider["provider"] = "cookie_scraper"
        self.assertTrue(any(e.startswith("[REDLINE_VIOLATION]") for e in validate_project_plan(p_bad_provider)))
        self.assertFalse(estimate_quote(p_bad_provider)["can_proceed"])
        with self.assertRaisesRegex(ValueError, r"\[REDLINE_VIOLATION\]"):
            assert_allowed_provider("gflow_cli")

    def test_native_resolution(self):
        p = example()
        p["shots"][0]["native_download_res"] = "1080p"
        self.assertTrue(validate_project_plan(p)[0].startswith("[REDLINE_VIOLATION]"))

    def test_output_isolation_source_and_installed(self):
        for path in (ROOT/"generated", ROOT/"README.md", Path.home()/".gemini/config/plugins/movie"):
            self.assertTrue(validate_project_plan(example(), path)[0].startswith("[REDLINE_VIOLATION]"))
            with self.assertRaisesRegex(ValueError, r"\[REDLINE_VIOLATION\]"):
                output_path(path)

        # Simulate installed plugin loaded from outside SOURCE_ROOT
        with tempfile.TemporaryDirectory() as tmp:
            mirror = Path(tmp) / "flow-video-director"
            shutil.copytree(ROOT / "schemas", mirror / "schemas")
            script_dir = mirror / "skills/flow-director/scripts"
            script_dir.mkdir(parents=True, exist_ok=True)
            installed_script = script_dir / "quote_gate.py"
            shutil.copy2(ROOT / "skills/flow-director/scripts/quote_gate.py", installed_script)

            spec = importlib.util.spec_from_file_location("installed_quote_gate_probe", installed_script)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)

            self.assertNotEqual(mod.ROOT, ROOT.resolve())
            for forbidden in (ROOT / "README.md", ROOT, mirror / "out.html", Path.home() / ".gemini/config/plugins/x"):
                with self.assertRaisesRegex(ValueError, r"\[REDLINE_VIOLATION\]"):
                    mod.output_path(forbidden)

    def test_confirmation_threshold_and_200_cap(self):
        p = example(approved=True)
        shot = p["shots"][0]
        p["shots"] = [dict(copy.deepcopy(shot), shot_id=f"S{i}", candidates_multiplier=4) for i in range(5)]
        self.assertTrue(estimate_quote(p)["can_proceed"])
        p["shots"].append(dict(copy.deepcopy(shot), shot_id="extra"))
        q_210 = estimate_quote(p)
        self.assertEqual(q_210["total_flow_credits"], 210)
        self.assertTrue(q_210["requires_double_confirm"])
        self.assertFalse(q_210["can_proceed"])

        # Attempting to raise threshold above 200 must NOT disable double confirm
        p_bypass = copy.deepcopy(p)
        p_bypass["quote_budget"]["single_run_confirm_threshold"] = 300
        self.assertTrue(validate_project_plan(p_bypass))
        q_bypass = estimate_quote(p_bypass)
        self.assertEqual(q_bypass["effective_confirm_threshold"], 200)
        self.assertTrue(q_bypass["requires_double_confirm"])
        self.assertFalse(q_bypass["can_proceed"])

        # Stricter threshold (<=200) is honored
        p_strict = example(approved=True)
        p_strict["quote_budget"]["single_run_confirm_threshold"] = 5
        self.assertEqual(validate_project_plan(p_strict), [])
        self.assertTrue(estimate_quote(p_strict)["requires_double_confirm"])
        self.assertFalse(estimate_quote(p_strict)["can_proceed"])

        p["quote_budget"]["double_confirmed"] = True
        self.assertTrue(estimate_quote(p)["can_proceed"])
        p["quote_budget"]["approved_by_user"] = False
        self.assertFalse(estimate_quote(p)["can_proceed"])

    def test_downstream_shot_requirements_and_watermark_box(self):
        # Wallpaper missing lock, prompt_5block, and inverted watermark_box_norm
        p = example("live_wallpaper", approved=True)
        p["shots"][0]["lock_same_first_last_frame"] = False
        del p["shots"][0]["prompt_5block"]
        p["shots"][0]["watermark_box_norm"] = [0.99, 0.99, 0.5, 0.5]
        errs = validate_project_plan(p)
        self.assertTrue(any("lock_same_first_last_frame" in e for e in errs))
        self.assertTrue(any("prompt_5block" in e for e in errs))
        self.assertTrue(any("watermark_box_norm" in e for e in errs))
        self.assertFalse(estimate_quote(p)["can_proceed"])

        # Full-frame box leaves no reference ring
        p_full = example("live_wallpaper", approved=True)
        p_full["shots"][0]["watermark_box_norm"] = [0.0, 0.0, 1.0, 1.0]
        self.assertTrue(any("watermark_box_norm" in e for e in validate_project_plan(p_full)))

        # flow_macro_video requires prompt_5block, texture_class, native_download_res
        p_tvc = example("tvc_trailer", approved=True)
        del p_tvc["shots"][1]["prompt_5block"]
        del p_tvc["shots"][1]["native_download_res"]
        errs_tvc = validate_project_plan(p_tvc)
        self.assertTrue(any("prompt_5block" in e for e in errs_tvc))
        self.assertTrue(any("native_download_res" in e for e in errs_tvc))

        # Invalid typography accent_hex rejected
        p_bad_hex = example("tvc_trailer", approved=True)
        p_bad_hex["shots"][0]["typography"]["accent_hex"] = "url(https://evil.example/a.png)"
        self.assertTrue(any("accent_hex" in e for e in validate_project_plan(p_bad_hex)))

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
            p_ok = example(approved=True)
            page_ok = render_director_board_html(p_ok, estimate_quote(p_ok), Path(tmp)/"board_ok.html").read_text(encoding="utf-8")
        for fragment in ("&lt;b&gt;", "lock_same_first_last_frame", "720p", "inbox/W01_loop.mp4", "clipboard.writeText", "10 Flow", "待用户确认报价"):
            self.assertIn(fragment, page)
        self.assertNotIn("已审批 · 可开拍", page)
        self.assertIn("已审批 · 可开拍", page_ok)
        self.assertNotIn("<script src", page)
