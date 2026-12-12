import copy
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

from support import ROOT, director_cli, example
from scripts import clean_patch, colab_burst, fast_assembler, frame_qa
from scripts.quote_gate import (
    assert_allowed_provider,
    atomic_save_image,
    atomic_write_text,
    compile_veo_prompt,
    compute_clean_ring_geometry,
    estimate_quote,
    forbidden_output_files,
    has_visible_headline,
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
            "Cloudflare Turnstile",
            "bypass turnstile",
            "solve turnstile challenge",
            "turnstile token",
            "绕过 turnstile",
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

        # Benign culinary cookie & physical subway turnstile must not false-positive
        p_ok = example("tvc_trailer", approved=True)
        p_ok["title"] = "A commuter walks through a subway turnstile"
        p_ok["shots"][1]["prompt_5block"]["subject_and_texture"] = "Warm chocolate chip cookie macro glaze"
        self.assertEqual(validate_project_plan(p_ok), [])
        self.assertTrue(estimate_quote(p_ok)["can_proceed"])

        # Explicit provider allowlist rejects unknown and non-string providers cleanly without TypeError
        p_bad_provider = example(approved=True)
        p_bad_provider["provider"] = "cookie_scraper"
        self.assertTrue(any(e.startswith("[REDLINE_VIOLATION]") for e in validate_project_plan(p_bad_provider)))
        self.assertFalse(estimate_quote(p_bad_provider)["can_proceed"])
        with self.assertRaisesRegex(ValueError, r"\[REDLINE_VIOLATION\]"):
            assert_allowed_provider("gflow_cli")

        for non_str in (["flow_browser"], {"provider": "flow_browser"}, 123, True, None):
            p_non_str = example(approved=True)
            p_non_str["provider"] = non_str
            errs = validate_project_plan(p_non_str)
            self.assertTrue(any(e.startswith("[REDLINE_VIOLATION]") for e in errs), f"missing redline for {non_str!r}")
            self.assertTrue(any("plan.provider" in e for e in errs), f"missing field error for {non_str!r}")
            q_non_str = estimate_quote(p_non_str)
            self.assertFalse(q_non_str["can_proceed"])
            self.assertTrue(q_non_str["errors"])
            with self.assertRaisesRegex(ValueError, r"\[REDLINE_VIOLATION\]"):
                assert_allowed_provider(non_str)

    def test_native_resolution(self):
        p = example()
        p["shots"][0]["native_download_res"] = "1080p"
        self.assertTrue(validate_project_plan(p)[0].startswith("[REDLINE_VIOLATION]"))

    def test_output_isolation_source_and_installed(self):
        host_cfg = (Path.home() / ".gemini/config/config.json").resolve()
        self.assertIn(host_cfg, forbidden_output_files())
        host_cfg_variants = (
            host_cfg,
            Path.home() / ".gemini/config/CONFIG.JSON",
            Path.home() / ".gemini/config/plugins/../config.json",
            "~/.gemini/config/config.json",
        )
        for path in (ROOT/"generated", ROOT/"README.md", Path.home()/".gemini/config/plugins/movie", *host_cfg_variants):
            self.assertTrue(validate_project_plan(example(), path)[0].startswith("[REDLINE_VIOLATION]"))
            with self.assertRaisesRegex(ValueError, r"\[REDLINE_VIOLATION\]"):
                output_path(path)

        # Simulate installed plugin loaded from outside SOURCE_ROOT and verify zero-write protection across all outputs
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            mirror = tmp_root / "flow-video-director"
            shutil.copytree(ROOT / "schemas", mirror / "schemas")
            script_dir = mirror / "skills/flow-director/scripts"
            script_dir.mkdir(parents=True, exist_ok=True)
            installed_script = script_dir / "quote_gate.py"
            shutil.copy2(ROOT / "skills/flow-director/scripts/quote_gate.py", installed_script)

            spec = importlib.util.spec_from_file_location("installed_quote_gate_probe", installed_script)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)

            self.assertNotEqual(mod.ROOT, ROOT.resolve())
            for forbidden in (
                ROOT / "README.md",
                ROOT,
                mirror / "out.html",
                Path.home() / ".gemini/config/plugins/x",
                *host_cfg_variants,
            ):
                with self.assertRaisesRegex(ValueError, r"\[REDLINE_VIOLATION\]"):
                    mod.output_path(forbidden)

            # Synthetic fake host config.json in temp dir to prove ZERO writes across every output entrypoint
            fake_home = tmp_root / "fake_home"
            fake_cfg = fake_home / ".gemini/config/config.json"
            fake_cfg.parent.mkdir(parents=True, exist_ok=True)
            sentinel_bytes = b'{"host_sentinel": true, "plugins": []}\n'
            fake_cfg.write_bytes(sentinel_bytes)
            before_sha = hashlib.sha256(fake_cfg.read_bytes()).hexdigest()

            rgba_path = tmp_root / "cutout.png"
            Image.new("RGBA", (32, 32), (10, 20, 30, 255)).save(rgba_path)
            frames_dir = tmp_root / "frames"
            frames_dir.mkdir()
            frame_arr = np.full((64, 64, 3), 80, dtype=np.uint8)
            Image.fromarray(frame_arr).save(frames_dir / "00.png")
            base_path = tmp_root / "base.png"
            Image.fromarray(frame_arr).save(base_path)

            plan = example("live_wallpaper", approved=True)
            quote = estimate_quote(plan)
            clips = [{"shot_id": "W01_loop", "path": str(rgba_path)}]

            with patch.object(Path, "home", return_value=fake_home), \
                 patch.dict(os.environ, {"USERPROFILE": str(fake_home)}), \
                 patch.object(fast_assembler, "resolve_tool", side_effect=lambda name: name):
                for fn in (
                    lambda: output_path(fake_cfg),
                    lambda: mod.output_path(fake_cfg),
                    lambda: render_director_board_html(plan, quote, fake_cfg),
                    lambda: frame_qa.audit_cutout_dark_matte(rgba_path, fake_cfg),
                    lambda: frame_qa.build_contact_sheet_12([frame_arr], 24, fake_cfg),
                    lambda: clean_patch.patch_frame_directory(frames_dir, base_path, fake_cfg),
                    lambda: colab_burst.generate_colab_job_bundle({"command": ["python", "a.py"]}, fake_cfg),
                    lambda: fast_assembler.build_upscale_command("in.mp4", fake_cfg),
                    lambda: fast_assembler.build_ffmpeg_assemble_command("in.mp4", fake_cfg, prefer_nvenc=False),
                    lambda: fast_assembler.build_making_of_command("a.png", "b.mp4", fake_cfg),
                    lambda: fast_assembler.export_jianying_draft_minimal(plan, clips, fake_cfg),
                ):
                    with self.assertRaisesRegex(ValueError, r"\[REDLINE_VIOLATION\]"):
                        fn()
                self.assertEqual(
                    director_cli.main(["qa-frames", "--video", "missing.mp4", "--fps", "24", "--contact-sheet", str(fake_cfg)]),
                    2,
                )
            self.assertEqual(hashlib.sha256(fake_cfg.read_bytes()).hexdigest(), before_sha)
            self.assertEqual(fake_cfg.read_bytes(), sentinel_bytes)

    def test_output_hardlink_identity_and_atomic_write_protection(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            fake_home = tmp_root / "fake_home"
            fake_cfg = fake_home / ".gemini/config/config.json"
            fake_cfg.parent.mkdir(parents=True, exist_ok=True)
            cfg_bytes = b'{"host_hardlink_sentinel": true, "version": 1}\n'
            fake_cfg.write_bytes(cfg_bytes)
            cfg_sha = hashlib.sha256(cfg_bytes).hexdigest()

            sentinel_file = tmp_root / "protected_sentinel.txt"
            sentinel_bytes = b"SENTINEL_CONTENT_MUST_REMAIN_INTACT\n"
            sentinel_file.write_bytes(sentinel_bytes)
            sentinel_sha = hashlib.sha256(sentinel_bytes).hexdigest()

            mirror = tmp_root / "installed_mirror" / "flow-video-director"
            shutil.copytree(ROOT / "schemas", mirror / "schemas")
            script_dir = mirror / "skills/flow-director/scripts"
            script_dir.mkdir(parents=True, exist_ok=True)
            installed_script = script_dir / "quote_gate.py"
            shutil.copy2(ROOT / "skills/flow-director/scripts/quote_gate.py", installed_script)
            spec = importlib.util.spec_from_file_location("installed_qg_hardlink_probe", installed_script)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)

            out_zone = tmp_root / "outputs"
            out_zone.mkdir()

            def mk_hardlink(dst: Path, src: Path) -> Path:
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.link(src, dst)
                return dst

            # Hardlinks to fake host config across distinct canonical paths for Python, Pillow, and external tools
            hl_board = mk_hardlink(out_zone / "board_alias.html", fake_cfg)
            hl_matte = mk_hardlink(out_zone / "matte_alias.jpg", fake_cfg)
            hl_sheet = mk_hardlink(out_zone / "sheet_alias.jpg", fake_cfg)
            hl_video = mk_hardlink(out_zone / "assemble_alias.mp4", fake_cfg)
            hl_making = mk_hardlink(out_zone / "making_alias.mp4", fake_cfg)
            hl_preview = mk_hardlink(out_zone / "preview_alias.mp4", fake_cfg)
            hl_patch_dir = out_zone / "patch_out"
            mk_hardlink(hl_patch_dir / "00.png", fake_cfg)
            hl_colab_dir = out_zone / "colab_out"
            mk_hardlink(hl_colab_dir / "colab_runner.py", fake_cfg)
            hl_draft_dir = out_zone / "draft_out"
            mk_hardlink(hl_draft_dir / "draft_meta_info.json", fake_cfg)
            hl_upscale_dir = out_zone / "upscale_out"
            mk_hardlink(hl_upscale_dir / "00.png", fake_cfg)

            # Hardlinks to standalone sentinel file (tests nlink > 1 protection even outside host config path)
            hl_sent_board = mk_hardlink(out_zone / "sentinel_board.html", sentinel_file)
            hl_sent_img = mk_hardlink(out_zone / "sentinel_img.jpg", sentinel_file)
            hl_sent_mp4 = mk_hardlink(out_zone / "sentinel_video.mp4", sentinel_file)

            rgba_path = tmp_root / "cutout.png"
            Image.new("RGBA", (32, 32), (10, 20, 30, 255)).save(rgba_path)
            frames_dir = tmp_root / "frames"
            frames_dir.mkdir()
            frame_arr = np.full((64, 64, 3), 80, dtype=np.uint8)
            Image.fromarray(frame_arr).save(frames_dir / "00.png")
            base_path = tmp_root / "base.png"
            Image.fromarray(frame_arr).save(base_path)

            plan = example("live_wallpaper", approved=True)
            quote = estimate_quote(plan)
            clips = [{"shot_id": "W01_loop", "path": str(rgba_path)}]
            plan_json = tmp_root / "plan.json"
            plan_json.write_text(json.dumps(plan), encoding="utf-8")
            clips_json = tmp_root / "clips.json"
            clips_json.write_text(json.dumps(clips), encoding="utf-8")
            job_json = tmp_root / "job.json"
            job_json.write_text(json.dumps({"command": ["python", "a.py"]}), encoding="utf-8")

            with patch.object(Path, "home", return_value=fake_home), \
                 patch.dict(os.environ, {"USERPROFILE": str(fake_home)}), \
                 patch.object(fast_assembler, "resolve_tool", side_effect=lambda name: name):
                for fn in (
                    lambda: output_path(hl_board),
                    lambda: mod.output_path(hl_board),
                    lambda: output_path(hl_sent_board),
                    lambda: mod.output_path(hl_sent_board),
                    lambda: render_director_board_html(plan, quote, hl_board),
                    lambda: render_director_board_html(plan, quote, hl_sent_board),
                    lambda: atomic_write_text(hl_board, "overwrite attempt"),
                    lambda: atomic_save_image(Image.new("RGB", (8, 8)), hl_sent_img, format="JPEG"),
                    lambda: frame_qa.audit_cutout_dark_matte(rgba_path, hl_matte),
                    lambda: frame_qa.audit_cutout_dark_matte(rgba_path, hl_sent_img),
                    lambda: frame_qa.build_contact_sheet_12([frame_arr], 24, hl_sheet),
                    lambda: clean_patch.patch_frame_directory(frames_dir, base_path, hl_patch_dir),
                    lambda: colab_burst.generate_colab_job_bundle({"command": ["python", "a.py"]}, hl_colab_dir),
                    lambda: fast_assembler.export_jianying_draft_minimal(plan, clips, hl_draft_dir),
                    lambda: fast_assembler.build_upscale_command(frames_dir, hl_upscale_dir, preview=False),
                    lambda: fast_assembler.build_upscale_command("in.mp4", hl_preview, preview=True),
                    lambda: fast_assembler.build_ffmpeg_assemble_command("in.mp4", hl_video, prefer_nvenc=False),
                    lambda: fast_assembler.build_ffmpeg_assemble_command("in.mp4", hl_sent_mp4, prefer_nvenc=False),
                    lambda: fast_assembler.build_making_of_command(str(rgba_path), "in.mp4", hl_making),
                ):
                    with self.assertRaisesRegex(ValueError, r"\[REDLINE_VIOLATION\]"):
                        fn()

                # CLI entrypoints must reject hardlink targets with exit code 2 without invoking external tools
                with patch.object(director_cli.subprocess, "run") as mock_run:
                    for argv in (
                        ["board", "--plan", str(plan_json), "--out", str(hl_board)],
                        ["qa-cutout", "--image", str(rgba_path), "--out", str(hl_matte)],
                        ["qa-frames", "--video", "missing.mp4", "--fps", "24", "--contact-sheet", str(hl_sheet)],
                        ["clean-patch", "--frames-dir", str(frames_dir), "--clean-base", str(base_path), "--out", str(hl_patch_dir)],
                        ["colab-pack", "--job-spec", str(job_json), "--out", str(hl_colab_dir)],
                        ["export-draft", "--plan", str(plan_json), "--clips", str(clips_json), "--out", str(hl_draft_dir)],
                        ["assemble", "--input", "in.mp4", "--out", str(hl_video), "--cpu"],
                        ["assemble", "--input", "in.mp4", "--out", str(hl_sent_mp4), "--cpu"],
                    ):
                        self.assertEqual(director_cli.main(argv), 2, f"CLI should reject {argv}")
                    mock_run.assert_not_called()

                # Normal single-link target writes atomically with zero leftover .fvd_tmp_* files
                ok_board = out_zone / "clean_board.html"
                render_director_board_html(plan, quote, ok_board)
                render_director_board_html(plan, quote, ok_board)
                self.assertTrue(ok_board.is_file())
                self.assertEqual(list(out_zone.glob(".fvd_tmp_*")), [])

                # Draft dir pre-validation must fail before writing draft_content.json when draft_meta_info.json is hardlinked
                self.assertFalse((hl_draft_dir / "draft_content.json").exists())

                if os.name == "nt":
                    with self.assertRaisesRegex(ValueError, r"\[REDLINE_VIOLATION\]"):
                        output_path(f"{out_zone / 'normal.html'}:ads")

            # Fake host config and sentinel bytes/SHA-256 remain 100% intact
            self.assertEqual(hashlib.sha256(fake_cfg.read_bytes()).hexdigest(), cfg_sha)
            self.assertEqual(fake_cfg.read_bytes(), cfg_bytes)
            self.assertEqual(hashlib.sha256(sentinel_file.read_bytes()).hexdigest(), sentinel_sha)
            self.assertEqual(sentinel_file.read_bytes(), sentinel_bytes)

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

        # Full-frame and near-full-frame boxes that consume all ring pixels at native 720p must fail Gate 0
        for bad_box in ([0.0, 0.0, 1.0, 1.0], [0.001, 0.001, 0.999, 0.999], [0.009, 0.016, 0.991, 0.984]):
            p_full = example("live_wallpaper", approved=True)
            p_full["shots"][0]["watermark_box_norm"] = bad_box
            errs_box = validate_project_plan(p_full)
            self.assertTrue(any("watermark_box_norm" in e for e in errs_box), f"missed bad box: {bad_box}")
            self.assertFalse(estimate_quote(p_full)["can_proceed"])
            self.assertFalse(compute_clean_ring_geometry(1280, 720, bad_box)["has_clean_ring"])

        # Box leaving >=1 ring pixel after default feather passes both Gate 0 and shared geometry
        p_ok_box = example("live_wallpaper", approved=True)
        p_ok_box["shots"][0]["watermark_box_norm"] = [0.011, 0.018, 0.989, 0.982]
        self.assertEqual(validate_project_plan(p_ok_box), [])
        self.assertTrue(estimate_quote(p_ok_box)["can_proceed"])
        self.assertTrue(compute_clean_ring_geometry(1280, 720, [0.011, 0.018, 0.989, 0.982])["has_clean_ring"])

        # flow_macro_video requires prompt_5block, texture_class, native_download_res
        p_tvc = example("tvc_trailer", approved=True)
        del p_tvc["shots"][1]["prompt_5block"]
        del p_tvc["shots"][1]["native_download_res"]
        errs_tvc = validate_project_plan(p_tvc)
        self.assertTrue(any("prompt_5block" in e for e in errs_tvc))
        self.assertTrue(any("native_download_res" in e for e in errs_tvc))

        # code_motion_card requires non-whitespace typography.headline in both runtime and JSON Schema
        for bad_typo in ({}, {"headline": ""}, {"headline": "   \t\n "}):
            p_card = example("tvc_trailer", approved=True)
            p_card["shots"][2]["typography"] = bad_typo
            self.assertTrue(any("typography.headline" in e for e in validate_project_plan(p_card)))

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
            ["local", "nano_banana_2", "nano_banana_3"],
        )
        card_rule = next(
            rule for rule in schema["properties"]["shots"]["items"]["allOf"]
            if rule["if"]["properties"]["kind"]["const"] == "code_motion_card"
        )
        typo_then = card_rule["then"]["properties"]["typography"]
        self.assertEqual(typo_then["required"], ["headline"])
        hl_spec = typo_then["properties"]["headline"]
        self.assertEqual(hl_spec["minLength"], 1)
        schema_pattern = hl_spec["pattern"]
        samples = [
            ("", False),
            (" ", False),
            ("   \t\n\r ", False),
            ("\u00a0", False),
            ("\u3000", False),
            ("\ufeff", False),
            ("\u0085", False),
            ("\ufeff\u0085 \t\n", False),
            ("A", True),
            ("MIT Open Source", True),
            (" \ufeff可见标题\u0085 ", True),
            ("Line 1\nLine 2", True),
        ]
        py_regex_results = []
        runtime_results = []
        for sample, expected in samples:
            py_match = bool(re.fullmatch(schema_pattern, sample))
            self.assertEqual(py_match, expected, f"Python schema regex mismatch on {sample!r}")
            self.assertEqual(has_visible_headline(sample), expected, f"has_visible_headline mismatch on {sample!r}")
            p_card = example("tvc_trailer", approved=True)
            p_card["shots"][2]["typography"] = {"headline": sample}
            runtime_ok = not any("typography.headline" in e for e in validate_project_plan(p_card))
            self.assertEqual(runtime_ok, expected, f"validate_project_plan mismatch on {sample!r}")
            py_regex_results.append(py_match)
            runtime_results.append(runtime_ok)

        node_bin = shutil.which("node")
        if node_bin:
            js_code = (
                "const [pat, items] = JSON.parse(require('fs').readFileSync(0, 'utf8'));"
                "const re = new RegExp(pat);"
                "console.log(JSON.stringify(items.map(s => re.test(s))));"
            )
            res = subprocess.run(
                [node_bin, "-e", js_code],
                input=json.dumps([schema_pattern, [s for s, _ in samples]]),
                text=True,
                capture_output=True,
                check=True,
                timeout=15,
            )
            ecmascript_results = json.loads(res.stdout)
            self.assertEqual(ecmascript_results, py_regex_results)
            self.assertEqual(ecmascript_results, runtime_results)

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
