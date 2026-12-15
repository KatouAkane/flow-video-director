"""G1 contract probes. Real local files, no services, model weights or paid work."""
import hashlib
import io
import json
import tempfile
import threading
import unittest
import wave
from contextlib import closing, redirect_stdout
from http.client import HTTPConnection
from pathlib import Path

import support  # register the plugin package from the isolated test directory
from scripts import audio_sync, colab_burst, director_cli, fast_assembler, quote_gate, stage1, studio_server


# Wire literals match the other shadow repositories, UTF-8 without trailing newlines.
CARD = '{"schemaVersion":1,"id":"iris","name":"Iris","engine":"illustrious","identityTags":["blue eyes"],"paletteHex":["#123456","#ABCDEF"],"referenceImage":"iris_character_sheet.png","views":["front_full","side_portrait"]}'
GRID = '{"schema":"MuseWish/beat-grid/1","title":"Iris","key":"C","bpm":120,"time_sig":"6/8","duration_ms":1500,"bars":[{"bar":1,"ms":0,"chord":"C"}],"beats":[{"bar":1,"beat":1,"ms":0,"accent":"strong"},{"bar":1,"beat":2,"ms":250,"accent":"weak"},{"bar":1,"beat":3,"ms":500,"accent":"weak"},{"bar":1,"beat":4,"ms":750,"accent":"secondary"},{"bar":1,"beat":5,"ms":1000,"accent":"weak"},{"bar":1,"beat":6,"ms":1250,"accent":"weak"}],"section_cuts":[{"id":"A","start_ms":0,"end_ms":1500,"energy":0.8,"motion":"cut","climax":true}],"impact_peaks_ms":[250,750],"words":[{"start_ms":250,"end_ms":750,"text":"星","reading":"ほし","pitch":60,"line":1,"lang":"ja","section":"A"}]}'
PLAN = '{"project_id":"iris","title":"Iris","mode":"narrative_cut","provider":"flow_inbox","aspect_ratio":"16:9","fps":60,"quote_budget":{"approved_by_user":false,"double_confirmed":false},"ecosystem_links":{"muse_wish_project_json":"beat_grid_storyboard.json","external_bgm_path":"bgm_master.wav","vocal_dry_path":"vocal_dry.wav"},"shots":[{"shot_id":"s01","kind":"flow_narrative_video","duration_sec":1.5,"native_download_res":"720p","prompt_5block":{"framing_and_light":"Wide shot, natural light","subject_and_texture":"A coastal road, hand-painted sky and textured paper","single_continuous_action":"Track a wave to shore","hard_negatives":"No logos or watermarks","audio_foley_suffix":"No music"}}]}'
TIMELINE = '[{"tabId":"iris","titleZh":"Iris","shotCode":"s01","notesZh":"Track a wave to shore","tier":"safe_720p","bpm":120,"timeSignature":"6/8","fps":16,"beats":6,"startSec":0,"endSec":1.5,"durationSec":1.5,"frameCount":25,"actualClipSec":1.5625,"clampedByTier":false,"label":"","text":"Track a wave to shore"}]'

CATALOG = """
export const SHARED_QWEN3VL_CLIP_ARTIFACT: CuratedModelArtifactFile = {
  artifactKey: 'clip/qwen3vl_4b_fp8_scaled.safetensors',
};
export const SHARED_QWEN_IMAGE_VAE_ARTIFACT: CuratedModelArtifactFile = {
  artifactKey: 'vae/qwen_image_vae.safetensors',
};
const RAW_PACKS: readonly Omit<CuratedModelPackSpec, 'nominalTotalBytes'>[] = [
  {
    packId: 'krea2_turbo_nvfp4',
    files: [
      {artifactKey: 'unet/krea2_turbo_nvfp4.safetensors'},
      SHARED_QWEN3VL_CLIP_ARTIFACT,
      SHARED_QWEN_IMAGE_VAE_ARTIFACT,
    ],
    canvasBinding: {arch: 'krea2'},
  },
  {
    packId: 'illustrious_xl_v20',
    files: [{artifactKey: 'checkpoints/Illustrious-XL-v2.0.safetensors'}],
  },
];
"""


class StageOne(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.grid = self.put("beat_grid_storyboard.json", GRID)
        self.card = self.put("iris.character-card.json", CARD)
        self.board = self.put("iris_timeline.json", TIMELINE)
        for sample, name in ((1, "vocal_dry.wav"), (2, "bgm_master.wav")):
            with wave.open(str(self.root / name), "wb") as out:
                out.setparams((1, 2, 16000, 24000, "NONE", "not compressed"))
                out.writeframes(sample.to_bytes(2, "little") * 24000)

    def put(self, name, value):
        dest = self.root / name
        dest.write_bytes(value.encode())
        return dest

    def review_only(self, plan):
        self.assertEqual(quote_gate.validate_project_plan(plan), [])
        self.assertIs(plan["quote_budget"]["approved_by_user"], False)
        self.assertIs(plan["quote_budget"]["double_confirmed"], False)
        self.assertFalse(quote_gate.estimate_quote(plan)["can_proceed"])

    def test_musewish_wire_handoff_and_real_audio(self):
        handoff = self.put("video_project.json", PLAN)
        checksums = {
            handoff: "d6a367dab0ac9cb1fc73f9ad9ac514b6bac9bf9da001af8f245c21a6c1ce055c",
            self.grid: "475e906136ea30183aeb2e6f7f6bd79ef14b3c082e94fdb57bb63ff1a9fd8b7e",
            self.root / "vocal_dry.wav": "679bc81d753f87547594fba523eaee06c62590c0bdedc445d44c4836b72c882a",
            self.root / "bgm_master.wav": "237b438b05b803c334e345fd4db57fbe562f4094ad593bb5a18ac841bf673533",
        }
        for path, expected in checksums.items():
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), expected, path.name)
        plan = stage1.read_json(handoff)
        self.review_only(plan)
        links = plan["ecosystem_links"]
        native = {}
        beats, audio = fast_assembler._timeline_music(self.root, links, None, None, 1.5, True, native_out=native)
        self.assertEqual(beats, [0, .25, .5, .75, 1, 1.25])
        self.assertEqual(Path(audio), self.root / "bgm_master.wav")
        self.assertEqual(native["impact_peaks_ms"], [250, 750])
        with wave.open(str(self.root / links["vocal_dry_path"])) as dry:
            self.assertEqual(dry.getnframes() / dry.getframerate(), 1.5)

    def test_full_length_and_six_eighths_clock_without_explicit_beats(self):
        raw = json.loads(GRID)
        raw.pop("beats")
        raw["duration_ms"] = 30000
        self.grid.write_text(json.dumps(raw), encoding="utf-8")
        grid = audio_sync.load_beat_grid(self.grid)
        self.assertEqual(grid["duration_ms"], 30000)
        self.assertEqual(grid["beat_times_sec"][:7], [0, .25, .5, .75, 1, 1.25, 1.5])
        self.assertEqual(grid["downbeat_times_sec"][:2], [0, 1.5])
        self.assertEqual(grid["beat_times_sec"][-1], 29.75)
        self.assertEqual(audio_sync.load_beat_grid(self.grid, duration_sec=1)["beat_times_sec"], [0, .25, .5, .75])

    def test_bilingual_srt_and_jianying_microsecond_track(self):
        grid = audio_sync.load_beat_grid(self.grid)
        self.assertTrue(grid["section_cuts"][0]["climax"])
        self.assertEqual(grid["words"][0]["reading"], "ほし")
        subtitle = self.root / "audio-plan.srt"
        with redirect_stdout(io.StringIO()):
            code = director_cli.main(["audio-plan", "--bgm-project", str(self.grid), "--lyrics-srt", str(subtitle)])
        self.assertEqual(code, 0)
        expected = "1\n00:00:00,250 --> 00:00:00,750\n星\nほし\n\n"
        self.assertEqual(subtitle.read_text(encoding="utf-8"), expected)
        draft = fast_assembler.export_jianying_draft_minimal(
            json.loads(PLAN), [{"shot_id": "s01", "path": str(self.root / "s01.mp4")}],
            self.root / "draft", project_dir=self.root)
        self.assertEqual((draft / "lyrics.srt").read_text(encoding="utf-8"), expected)
        data = stage1.read_json(draft / "draft_content.json")
        track = next(t for t in data["tracks"] if t.get("name") == "MuseWish")
        self.assertEqual(track["segments"][0]["target_timerange"], {"start": 250000, "duration": 500000})
        self.assertEqual(json.loads(data["materials"]["texts"][0]["content"])["text"], "星\nほし")
        self.assertEqual(data["duration"], 1500000)

    def test_flat_and_nested_cards_and_book(self):
        info = quote_gate.resolve_bunko_visual_dna(self.card, "iris")
        self.assertEqual(info["character_id"], "iris")
        self.assertEqual(info["locked_ref_image"], str(self.root / "iris_character_sheet.png"))
        self.assertEqual(list(info["palette_hex"].values()), ["#123456", "#ABCDEF"])
        hero = dict(id="iris", locked_ref_image="hero.png", palette_hex={"hair": "#123456"})
        for doc in ({"character": hero}, {"characters": [hero]}, {"characters": {"iris": hero}}):
            path = self.put("visual_dna.json", json.dumps(doc))
            self.assertEqual(quote_gate.resolve_bunko_visual_dna(path, "iris")["palette_hex"], hero["palette_hex"])
        with self.assertRaises(ValueError):
            stage1.character_card({"character": dict(hero, locked_ref_image="../elsewhere.png")})
        with self.assertRaises(ValueError):
            stage1.character_card({"characters": [hero, hero]})

    def test_bunko_unicode_card_identity_roundtrip(self):
        slug = "星乃-01"
        internal = "card_" + hashlib.sha256(slug.encode()).hexdigest()[:24]
        hero = dict(id=internal, card_id=slug, name_zh="Iris", locked_ref_image="iris_character_sheet.png",
                    palette_hex={"swatch_0": "#123456", "swatch_1": "#ABCDEF"})
        envelope = dict(json.loads(CARD), id=slug, character=hero, schema_version="2.0.0", book_id="book01")
        for name, data in (("iris.character-card.json", envelope), ("visual_dna.json", {"characters": [hero]})):
            path = self.put(name, json.dumps(data, ensure_ascii=False))
            for requested in (None, slug, internal):
                result = quote_gate.resolve_bunko_visual_dna(path, requested)
                self.assertEqual(result["character_id"], requested or slug)
                self.assertEqual(result["palette_hex"], hero["palette_hex"])
        with self.assertRaises(ValueError):
            stage1.character_card(dict(envelope, id="different"))
        with self.assertRaises(ValueError):
            stage1.character_card({"characters": [hero, dict(hero, id="another")]}, slug)

    def test_native_directory_and_cli_always_review_only(self):
        with redirect_stdout(io.StringIO()):
            code = director_cli.main(["import-storyboard", "--storyboard", str(self.root),
                                      "--project-id", "iris", "--out", str(self.root)])
        self.assertEqual(code, 0)
        target = self.root / "video_project.json"
        plan = stage1.read_json(target)
        self.review_only(plan)
        self.assertEqual(plan["shots"][0]["duration_sec"], 1.5)
        self.assertEqual(plan["shots"][0]["character_id"], "iris")
        self.assertEqual(plan["fps"], 24)
        self.assertEqual(plan["ecosystem_links"]["vocal_dry_path"], "vocal_dry.wav")
        self.assertEqual(plan["ecosystem_links"]["muse_wish_project_json"], self.grid.name)
        self.assertEqual(plan["ecosystem_links"]["external_bgm_path"], "bgm_master.wav")
        self.assertEqual(plan["ecosystem_links"]["bunko_visual_dna_json"], self.card.name)
        with self.assertRaises(ValueError):
            stage1.import_storyboard(self.board, self.root)
        self.assertEqual(stage1.read_json(target), plan)

    def test_invalid_timing_and_untrusted_approvals(self):
        rows = json.loads(TIMELINE)
        data = dict(shots=rows, quote_budget={"approved_by_user": True}, provider="flow_browser")
        plan = stage1.storyboard_plan(data)
        self.review_only(plan)
        self.assertEqual(plan["provider"], "flow_inbox")
        for invalid in (.25, 31, float("nan"), True):
            with self.assertRaises(ValueError):
                stage1.storyboard_plan([dict(rows[0], durationSec=invalid)])
        with self.assertRaises(ValueError):
            stage1.native_grid(dict(json.loads(GRID), beats=[{"ms": 400}, {"ms": 0}]))

    def test_live_catalog_shared_constants_and_reloading(self):
        path = self.put("model-packs.ts", CATALOG)
        packs = colab_burst.load_scratch_catalog(path)
        self.assertEqual(packs["krea2_turbo_nvfp4"], ["models/unet/krea2_turbo_nvfp4.safetensors",
            "models/clip/qwen3vl_4b_fp8_scaled.safetensors", "models/vae/qwen_image_vae.safetensors"])
        self.put(path.name, CATALOG.replace("illustrious_xl_v20", "new_xl"))
        self.assertIn("new_xl", colab_burst.load_scratch_catalog(path))
        self.put(path.name, CATALOG.replace("clip/qwen3vl", "clip/../qwen3vl"))
        with self.assertRaises(ValueError):
            colab_burst.load_scratch_catalog(path)

    def test_scoped_studio_api_no_active_project_mutation(self):
        source = self.put("active.json", PLAN)
        server = studio_server.create_server(source, self.root, 0)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(.01,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

        def request(path, payload=None, token=False, status=200, **headers):
            if token:
                headers["X-Flow-Token"] = server.studio.token
            with closing(HTTPConnection(*server.server_address, timeout=5)) as conn:
                conn.request("GET" if payload is None else "POST", path, payload,
                             headers={"Content-Type": "application/json", **headers})
                reply = conn.getresponse()
                data = json.loads(reply.read())
                self.assertEqual(reply.status, status, data)
                return data

        health = request("/api/health")
        self.assertEqual(set(health), {"ok", "status", "service", "version", "protocols"})
        self.assertEqual(health["protocols"], [stage1.GRID])
        request("/api/health", status=403, Origin="null")
        request("/api/import-storyboard", TIMELINE, status=403)
        request("/api/import-storyboard", '{"out":"active.json"}', token=True, status=400)
        receipt = request("/api/import-storyboard", TIMELINE, token=True)
        result = self.root / receipt["video_project"]
        self.assertTrue(result.resolve().is_relative_to(self.root / "work" / "imports"))
        self.assertEqual(result.name, "video_project.json")
        self.review_only(stage1.read_json(result))
        self.assertEqual(source.read_bytes(), PLAN.encode())
