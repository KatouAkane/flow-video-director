import json
import re
import tempfile
import unittest
from pathlib import Path

from support import example
from scripts import director_board, pack_renderer, quote_gate


class NarrativeUI(unittest.TestCase):
    def test_board_hud_and_postproduction_scope(self):
        plan = example("narrative_cut")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            page = director_board.board_page(plan, quote_gate.estimate_quote(plan), root/"plan.json", root)
            cards = re.findall(r"<article .*?</article>", page, re.S)
            self.assertEqual(len(cards), 4)
            self.assertNotRegex(page, r'https?://|<script src|type="module"')
            self.assertNotIn('class="onion-skin"', cards[0])
            self.assertNotIn('data-box=', cards[0])
            self.assertIn('data-job="render-pack"', cards[0])
            self.assertIn('pack_03_narrative_cinema', cards[0])
            for card in cards[1:]:
                for key in ('data-box=', 'data-arc-save', 'class="onion-skin"', 'max="75" value="38"',
                            'data-job="extract-tail"', 'data-variant="processed"', 'data-variant="raw"'):
                    self.assertIn(key, card)
                self.assertNotIn('data-job="render-pack"', card)
            self.assertIn("J-Cut -0.18s", cards[1])
            self.assertIn("L-Cut +0.12s", cards[2])
            self.assertIn("前镜尾帧接力", cards[2])
            self.assertIn("外挂字幕轨", cards[1])
            self.assertEqual(cards[1].count(plan["shots"][1]["subtitle_line"]), 1)
            loop = example("live_wallpaper")
            loop["shots"][0]["clean_base_image"] = "base.png"
            card = director_board.card(loop, loop["shots"][0], 1, root, True)
            self.assertIn('data-job="close-loop"', card)
            self.assertIn('data-job="clean-patch"', card)
            self.assertNotIn('data-arc-save', card)
            plan["shots"][0]["motion_pack"] = "fast_ffmpeg"
            self.assertNotIn('data-job="render-pack"', director_board.card(plan, plan["shots"][0], 1, root, True))

    def test_pack_config_precedence(self):
        config = pack_renderer.shot_config(dict(
            character_id="lin", subtitle_line="台词", palette_hex={"fabric": "#112233"},
            pack_config={"quoteLine": "摘录", "characterName": "林遥", "paletteHex": ["#345", "#654"]}))
        self.assertEqual(config, dict(quoteLine="摘录", characterName="林遥", paletteHex=["#345", "#654"]))

    def test_cinema_timeline_and_three_aspects(self):
        pack = pack_renderer.PACKS / "pack_03_narrative_cinema"
        meta = json.loads((pack / "pack.json").read_text(encoding="utf-8"))
        self.assertIn(meta["pack_id"], pack_renderer.PACK_IDS)
        self.assertEqual(meta["duration_sec"], 7.5)
        self.assertEqual([(s["id"], s["start_sec"], s["end_sec"]) for s in meta["scenes"]],
                         [("act_prelude", 0, 2.5), ("character_plate", 2.5, 5.2), ("credits_outro", 5.2, 7.5)])
        if not pack_renderer.resolve_browser():
            with self.assertRaises(FileNotFoundError):
                with pack_renderer.browser_transport((pack/"index.html").as_uri()):
                    self.fail("Expected a missing browser diagnostic")
            return
        with pack_renderer.browser_transport((pack/"index.html").as_uri()+"?render=1") as cdp:
            for ratio, width, height in (("16:9", 1280, 720), ("9:16", 720, 1280), ("1:1", 960, 960)):
                cdp.call("Emulation.setDeviceMetricsOverride", dict(
                    width=width, height=height, deviceScaleFactor=1, mobile=False))
                pack_renderer.evaluate(cdp, f'__configure({{aspectRatio:"{ratio}"}})')
                result = pack_renderer.evaluate(cdp, """(() => {
                  const stage=document.getElementById("stage");
                  const cfg=__configure({paletteHex:["#123","invalid","#234","#345","#456","#567"]});
                  const errors=[];
                  for(const fps of [50,60]) {
                    for(const t of [0,1,2.5,3,5.2,6,7.4]) {
                      const seek=__seekFrame(Math.round(t*fps),fps);
                      const el=document.getElementById(seek.sceneId);
                      if(seek.sceneId!==(t<2.5?'act_prelude':t<5.2?'character_plate':'credits_outro') ||
                         seek.fps!==fps || __getTimelineMeta().totalFrames!==fps*7.5) errors.push(seek);
                      for(const node of [stage,el,...el.querySelectorAll('*')]) {
                        if(node.scrollWidth>node.clientWidth || node.scrollHeight>node.clientHeight)
                          errors.push([t,node.tagName]);
                      }
                    }
                  }
                  return [stage.clientWidth,stage.clientHeight,cfg.paletteHex,errors];
                })()""")
                self.assertEqual(result, [width, height, ["#112233", "#223344", "#334455", "#445566"], []])
