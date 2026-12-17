import json
import re
import tempfile
import unittest
from pathlib import Path

from support import ROOT, example
from scripts.quote_gate import estimate_quote, render_director_board_html


class PacksAndBoardTests(unittest.TestCase):
    def test_motion_packs_clean_room_and_deterministic_api(self):
        packs_dir = ROOT / "skills/flow-director/packs"
        root_license = (ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("PolyForm Noncommercial License 1.0.0", root_license)
        self.assertIn("Copyright", root_license)
        expected = {
            "pack_01_tvc_macro": (50, "9:16"),
            "pack_02_product_launch": (60, "16:9"),
            "pack_03_narrative_cinema": (50, "16:9"),
        }
        for pack_id, (fps, aspect) in expected.items():
            pack_root = packs_dir / pack_id
            meta = json.loads((pack_root / "pack.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["pack_id"], pack_id)
            self.assertEqual(meta["license"], "MIT")
            self.assertEqual(meta["license_file"], "LICENSE")
            self.assertFalse(meta["external_network_dependencies"])
            self.assertEqual(meta["default_fps"], fps)
            self.assertEqual(meta["default_aspect_ratio"], aspect)
            self.assertGreaterEqual(len(meta["scenes"]), 3)

            lic_text = (pack_root / "LICENSE").read_text(encoding="utf-8")
            self.assertIn("MIT License", lic_text)
            self.assertIn("Copyright", lic_text)

            html_text = (pack_root / "index.html").read_text(encoding="utf-8")
            css_text = (pack_root / "styles.css").read_text(encoding="utf-8")
            js_text = (pack_root / "motion.js").read_text(encoding="utf-8")

            # Strictly offline: no external network URLs or module scripts that fail over file://
            for content in (html_text, css_text, js_text):
                self.assertNotRegex(content, r"https?://")
            self.assertNotIn('type="module"', html_text)
            # Solid accent colors must use background-color and strict hex validation
            self.assertNotRegex(css_text, r"\bbackground:\s*var\(--accent\)")
            self.assertIn("background-color: var(--accent);", css_text)
            # 16:9 preview uses flex-safe height + width:auto constrained by calc(92vw * 9 / 16)
            self.assertIn("calc(92vw * 9 / 16)", css_text)
            self.assertIn("width: auto;", css_text)
            for symbol in (
                "window.__seekFrame",
                "window.__configure",
                "window.__setRenderMode",
                "window.__getTimelineMeta",
                "sanitizeHexColor",
                "resolveFps",
            ):
                self.assertIn(symbol, js_text)
            if pack_id == "pack_01_tvc_macro":
                self.assertIn('id="btn-guide" aria-pressed="true"', html_text)
                self.assertIn('btnGuide.setAttribute("aria-pressed"', js_text)
            if pack_id == "pack_02_product_launch":
                self.assertIn('class="feature-editor"', html_text)
                self.assertIn('id="btn-reset"', html_text)
                self.assertIn('label: "GitHub Outro"', js_text)
                self.assertIn("features", meta["defaults"])
                self.assertIn("nextConfig.features", js_text)
                self.assertIn("normalizeFeatures", js_text)
                self.assertIn('card.hidden = true', js_text)
                self.assertIn('card.style.display = "none"', js_text)
                self.assertIn('[data-count="1"]', css_text)
                self.assertIn("@container (max-height: 440px)", css_text)
                self.assertIn("max(8.5cqh, 38px)", css_text)

    def test_sync_script_distributes_setup_and_validates_target(self):
        sync_text = (ROOT / "sync-plugin.ps1").read_text(encoding="utf-8")
        for marker in (
            "setup_tools.ps1",
            "LICENSE",
            "Test-PathOverlap",
            "Get-RealAncestorChain",
            "GetFileInformationByHandle",
            "GetFinalPathNameByHandleW",
            "StageDir",
            "BackupDir",
            "System.Threading.Mutex",
            "flow-video-director",
        ):
            self.assertIn(marker, sync_text)

    def test_skill_markdown_covers_dual_sop_and_ecosystem(self):
        skill_path = ROOT / "skills/flow-director/SKILL.md"
        text = skill_path.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\nname: flow-director\n"))
        for marker in (
            "tvc_trailer",
            "live_wallpaper",
            "https://flow.google.com/",
            "720p",
            "director_cli.py",
            "director_board.html",
            "max_retries = 1",
            "省略 `Model` 参数",
            "muse-wish-studio",
            "bunko-illustrator",
            "locked_ref_image",
            "pack_01_tvc_macro",
            "pack_02_product_launch",
            "window.__seekFrame",
            "runtime.unassign()",
            "-t 256",
        ):
            self.assertIn(marker, text)

    def test_watermark_controls_only_on_flow_or_explicit_patch(self):
        from scripts.director_board import monitor

        plan = example("tvc_trailer")
        brand, flow, outro = plan["shots"]
        with tempfile.TemporaryDirectory() as tmp:
            for shot in (brand, flow, outro, dict(outro, clean_base_image="base.png"),
                         dict(outro, watermark_box_norm=[.8, .8, .95, .95])):
                html = monitor(plan, shot, Path(tmp), False)
                self.assertIn('class="corners"', html)
                self.assertIn('class="reticle"', html)
                for marker in ("data-box=", 'class="ring"', 'class="fade"', 'class="box"',
                               'class="rail tools"', 'class="rail coords"', "data-save"):
                    self.assertEqual(marker in html, shot not in (brand, outro), marker)

    def test_polished_director_board_themes_and_offline_isolation(self):
        plan = example("tvc_trailer")
        plan["title"] = '<script>alert("x")</script> 首发宣传片'
        with tempfile.TemporaryDirectory() as tmp:
            board = render_director_board_html(plan, estimate_quote(plan), Path(tmp) / "director_board.html")
            html_text = board.read_text(encoding="utf-8")
        self.assertIn("&lt;script&gt;", html_text)
        self.assertNotIn('<script>alert("x")</script>', html_text)
        for token in (
            'data-theme="dark"',
            ':root[data-theme="light"]',
            'id="theme-toggle"',
            '--muted:#8E8E98',
            'id="modal-title"',
            '12 帧质检接触表',
            '2s 极速预览成片',
            'PowerShell 离线制片流水线',
            'master_1080p.mp4',
            '1080p NVENC 正式合片',
            "window.__setTheme",
            "clipboard.writeText",
            "inbox/S02_amber_flow.mp4",
            "720p",
            "10 Flow",
            "待用户确认报价",
            "if (ok)",
            "已选中，请按 Ctrl+C",
        ):
            self.assertIn(token, html_text)
        self.assertNotIn("<script src", html_text)
        self.assertNotRegex(html_text, r"https?://")
