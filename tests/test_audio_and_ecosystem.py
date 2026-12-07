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

    def test_project_grids(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"project.json"
            for fields in ({"bpm":100}, {"tempo":100}, {"meta":{"bpm":100}}):
                path.write_text(json.dumps(dict(fields, exports={"wav":"mix.wav"})), encoding="utf-8")
                grid = load_beat_grid(path, duration_sec=3)
                self.assertEqual(grid["beat_times_sec"], [0, .6, 1.2, 1.8, 2.4])
                self.assertEqual(grid["downbeat_times_sec"], [0, 2.4])
                self.assertEqual(Path(grid["audio_path"]), path.parent/"mix.wav")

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
