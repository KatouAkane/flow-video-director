"""Synthetic compatibility checks for the versioned, inert director board state."""

import copy
import html
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import tempfile
import unittest

from PIL import Image

from support import example
from scripts import director_board, director_board_state, quote_gate


class _BoardMarkup(HTMLParser):
    def __init__(self):
        super().__init__()
        self.state_chunks = []
        self.token_values = []
        self.executable_scripts = 0
        self.in_state = False

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "meta" and fields.get("name") == "flow-token":
            self.token_values.append(fields["content"])
        if tag == "script":
            if fields.get("type") == "application/json" and fields.get("id") == "flow-board-state":
                self.in_state = True
            else:
                self.executable_scripts += 1

    def handle_data(self, data):
        if self.in_state:
            self.state_chunks.append(data)

    def handle_endtag(self, tag):
        if tag == "script":
            self.in_state = False

    def decode(self, page):
        self.feed(page)
        self.close()
        return json.loads("".join(self.state_chunks))


class DirectorBoardStateTests(unittest.TestCase):
    def test_inert_round_trip_preserves_text_and_output_is_allowlisted(self):
        plan = example("narrative_cut")
        plan["title"] = "镜头说明 </script> A & B HTTPS://example.invalid/cue"
        cue = quote_gate.estimate_quote(plan)
        original = copy.deepcopy(plan)
        state = director_board_state.build_board_state(plan, cue, studio=True,
                                                       offline_commands="synthetic-offline-only")
        bootstrap = director_board_state.serialize_board_state(state)
        self.assertNotRegex(bootstrap, r"[<>&]|(?i:https?://)")
        self.assertEqual(json.loads(bootstrap), state)
        self.assertEqual(state["project"]["title"], plan["title"])
        self.assertEqual(state["schemaVersion"], 1)
        self.assertTrue(state["studio"])
        self.assertEqual(state["offlineCommands"], "")
        self.assertEqual(plan, original)
        self.assertEqual(set(state), {"schemaVersion", "studio", "project", "quote", "colab",
                                      "offlineCommands", "shots"})
        self.assertEqual(set(state["colab"]), {"localBridgePort"})
        self.assertEqual(state["quote"]["canProceed"], cue["can_proceed"])
        self.assertEqual(state["quote"]["requiresDoubleConfirm"], cue["requires_double_confirm"])
        self.assertEqual([s["index"] for s in state["shots"]], list(range(len(plan["shots"]))))
        self.assertFalse(state["shots"][0]["monitor"]["hasPrevious"])
        self.assertTrue(state["shots"][1]["monitor"]["hasPrevious"])
        self.assertIn("extract-tail", state["shots"][1]["postActions"])
        self.assertEqual(state["shots"][1]["subtitle"], plan["shots"][1]["subtitle_line"])
        self.assertEqual(len(state["shots"][1]["promptBlocks"]), 5)

    def test_real_export_stays_single_file_and_source_is_unchanged(self):
        plan = example("live_wallpaper")
        plan["shots"][0]["clean_base_image"] = "synthetic-reference.png"
        quote = quote_gate.estimate_quote(plan)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "video_project.json"
            before = json.dumps(plan, ensure_ascii=False).encode("utf-8")
            source.write_bytes(before)
            Image.new("RGB", (8, 8), (96, 128, 160)).save(root / "synthetic-reference.png")
            board = quote_gate.render_director_board_html(plan, quote, root / "board.html", plan_path=source)
            self.assertEqual(source.read_bytes(), before)
            text = board.read_text(encoding="utf-8")
        parser = _BoardMarkup()
        state = parser.decode(text)
        self.assertEqual(parser.token_values, [""])
        self.assertEqual(parser.executable_scripts, 1)
        self.assertFalse(state["studio"])
        self.assertTrue(state["shots"][0]["monitor"]["previewInDom"])
        self.assertEqual(state["shots"][0]["monitor"]["placeholder"]["subline"], "")
        self.assertIn("qa-frames", state["offlineCommands"])
        self.assertEqual(text.count('<img alt="首尾参考原画" draggable="false" src="data:image/jpeg;base64,'), 1)
        self.assertNotIn("data:image/jpeg;base64,", "".join(parser.state_chunks))
        matching_prompt = re.search(r'<pre hidden class="prompt-code">(.*?)</pre>', text, re.S)
        self.assertIsNotNone(matching_prompt)
        self.assertEqual(html.unescape(matching_prompt[1]), state["shots"][0]["prompt"])

    def test_studio_token_remains_in_meta_only_and_commands_are_absent(self):
        plan = example("tvc_trailer")
        cue = quote_gate.estimate_quote(plan)
        token = "synthetic-local-board-token"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            page = director_board.board_page(plan, cue, root / "video_project.json", root, token)
        parser = _BoardMarkup()
        state = parser.decode(page)
        self.assertEqual(parser.token_values, [token])
        self.assertEqual(page.count(token), 1)
        self.assertNotIn(token, "".join(parser.state_chunks))
        self.assertTrue(state["studio"])
        self.assertEqual(state["offlineCommands"], "")
        self.assertEqual(parser.executable_scripts, 1)
