import json
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np
import support
from scripts.audio_sync import evaluate_asmr_purity, load_beat_grid, snap_cuts_to_beats


class AudioTests(unittest.TestCase):
    def test_noise_clicks(self):
        rng = np.random.default_rng(21)
        pcm = np.zeros(48000)
        for start in range(1000, 46000, 4800):
            pcm[start:start+500] = rng.normal(0, .25, 500)
        self.assertTrue(evaluate_asmr_purity(pcm, 24000)["is_clean_asmr"])

    def test_sustained_triad(self):
        t = np.arange(48000)/24000
        pcm = sum(np.sin(2*np.pi*f*t) for f in (440, 554, 659))
        pcm[12000:12500] += np.random.default_rng(9).normal(size=500)
        result = evaluate_asmr_purity(pcm, 24000)
        self.assertFalse(result["is_clean_asmr"])
        self.assertGreater(result["tonal_contamination_score"], .62)

    def test_project_grids_legacy_and_muse_wish_blueprint(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"project.json"
            for fields in ({"bpm":100}, {"tempo":100}, {"meta":{"bpm":100}}):
                legacy = dict(
                    fields,
                    exports={"wav":"mix.wav"},
                    sections=[{"name":"intro", "start_beat":0, "end_beat":4}],
                )
                path.write_text(json.dumps(legacy), encoding="utf-8")
                grid = load_beat_grid(path, duration_sec=3)
                self.assertEqual(grid["beat_times_sec"], [0, .6, 1.2, 1.8, 2.4])
                self.assertEqual(grid["downbeat_times_sec"], [0, 2.4])
                self.assertEqual(Path(grid["audio_path"]), path.parent/"mix.wav")
                self.assertEqual(grid["sections"][0]["end_sec"], 2.4)

            # Real muse-wish-studio blueprint + artifacts format (must strip heavy keys like lyric_tokens)
            (path.parent / "audio").mkdir()
            (path.parent / "audio/master.wav").write_bytes(b"RIFF")
            mw = {
                "project_id": "mw_test",
                "blueprint": {
                    "bpm": 109,
                    "time_sig": "4/4",
                    "total_bars": 24,
                    "sections": [
                        {
                            "id": "intro_1", "kind": "Intro", "label": "前奏", "bars": 4,
                            "melody_notes": [{"pitch": 64}],
                            "lyric_tokens": [{"char": "风", "pitch": 64, "dur": 0.5}],
                            "lyrics_lines": ["测试歌词"],
                            "pattern_dsl": "x---x---",
                            "energy": 0.7,
                            "locked": False,
                        },
                        {"id": "verse_1", "kind": "Verse", "bars": 8, "chords": [{"symbol": "Fmaj7"}]},
                        {"id": "chorus_1", "kind": "Chorus", "bars": 8},
                        {"id": "outro_1", "kind": "Outro", "bars": 4},
                    ],
                },
                "artifacts": {
                    "export_master_wav": "export/missing.wav",
                    "master_wav": "audio/master.wav",
                },
            }
            path.write_text(json.dumps(mw), encoding="utf-8")
            grid_mw = load_beat_grid(path, duration_sec=1.0)
            self.assertEqual(grid_mw["bpm"], 109.0)
            self.assertEqual(len(grid_mw["sections"]), 4)
            allowed_summary_keys = {"id", "name", "kind", "label", "bars", "start_bar", "end_bar", "start_beat", "end_beat", "start_sec", "end_sec"}
            for sec in grid_mw["sections"]:
                self.assertTrue(set(sec.keys()).issubset(allowed_summary_keys), f"unexpected keys: {sec.keys()}")
                for forbidden in ("lyric_tokens", "lyrics_lines", "melody_notes", "chords", "pattern_dsl", "energy", "locked"):
                    self.assertNotIn(forbidden, sec)
            self.assertEqual(grid_mw["sections"][0]["label"], "前奏")
            self.assertEqual(grid_mw["sections"][0]["start_bar"], 0)
            self.assertEqual(grid_mw["sections"][0]["end_bar"], 4)
            self.assertEqual(grid_mw["sections"][0]["end_beat"], 16.0)
            self.assertAlmostEqual(grid_mw["sections"][-1]["end_sec"], 52.844, places=2)
            self.assertEqual(Path(grid_mw["audio_path"]), (path.parent / "audio/master.wav").resolve())

            # 3/4, 3/8, 5/8 time signatures (including non-integer quarter-note bar lengths)
            mw_waltz = {"blueprint": {"bpm": 120, "time_sig": "3/4", "sections": [{"id": "s1", "bars": 2}]}}
            path.write_text(json.dumps(mw_waltz), encoding="utf-8")
            grid_w = load_beat_grid(path, duration_sec=3.0)
            self.assertEqual(grid_w["downbeat_times_sec"], [0.0, 1.5])
            self.assertEqual(grid_w["sections"][0]["end_beat"], 6.0)

            mw_38 = {"blueprint": {"bpm": 120, "time_sig": "3/8", "sections": [{"id": "s1", "bars": 4}]}}
            path.write_text(json.dumps(mw_38), encoding="utf-8")
            grid_38 = load_beat_grid(path, duration_sec=3.0)
            self.assertEqual(grid_38["downbeat_times_sec"], [0.0, 0.75, 1.5, 2.25])
            self.assertEqual(grid_38["sections"][0]["end_beat"], 6.0)
            self.assertEqual(grid_38["sections"][0]["end_sec"], 3.0)

            mw_58 = {"blueprint": {"bpm": 120, "time_sig": "5/8", "sections": [{"id": "s1", "bars": 2}]}}
            path.write_text(json.dumps(mw_58), encoding="utf-8")
            grid_58 = load_beat_grid(path, duration_sec=3.0)
            self.assertEqual(grid_58["downbeat_times_sec"], [0.0, 1.25, 2.5])

    def test_snap(self):
        self.assertEqual(snap_cuts_to_beats([.10, .31, .98], [0, .5, 1]), [0, .31, 1])
        self.assertEqual(snap_cuts_to_beats([.1], []), [.1])

    def test_wav_onsets(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"kick.wav"
            pcm = np.zeros(16000, dtype="<i2")
            for i in range(2000, 16000, 4000):
                pcm[i:i+150] = 12000
            with wave.open(str(path), "wb") as out:
                out.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
                out.writeframes(pcm.tobytes())
            grid = load_beat_grid(wav_path=path)
        np.testing.assert_allclose(grid["beat_times_sec"], [.25, .75, 1.25, 1.75], atol=.01)
        self.assertEqual(grid["bpm"], 120)
