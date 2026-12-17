"""Exact frozen producer PCM and original color cue through the compositor API."""
from io import BytesIO
import json
from pathlib import Path
import sys
import unittest
import wave

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "flow-director"))
from scripts import anime_compositor as a
from scripts.pv_project_assets import PvInputError


def pcm(width, frames):
    out = BytesIO()
    with wave.open(out, "wb") as writer:
        writer.setparams((2, width, 24_000, frames, "NONE", "not compressed"))
        writer.writeframes(bytes(2 * width * frames))
    return out.getvalue()


def png(size, rgba):
    out = BytesIO()
    Image.new("RGBA", size, rgba).save(out, format="PNG")
    return out.getvalue()


def wire(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True).encode("ascii")


class AnimePcmClockTests(unittest.TestCase):
    def test_frozen_12s_requires_exact_pcm16_but_generic_wavs_still_work(self):
        for width in (2, 3, 4):
            with self.subTest(width=width):
                wav = pcm(width, 288000)
                self.assertEqual(len(wav), 44 + 2 * width * 288000)
                self.assertEqual(a._audio(wav), (24000, 2, 288, 288000))
                if width == 2:
                    self.assertEqual(a._audio(wav, expected_bits=16), (24000, 2, 288, 288000))
                else:
                    with self.assertRaisesRegex(PvInputError, "^anime_invalid_pcm$"):
                        a._audio(wav, expected_bits=16)

    def test_canonical_style_palette_is_a_camera_cue_not_a_cast_recolor(self):
        swatch = {"base_hex": "#AAAAAA", "shadow_1_hex": "#444444", "highlight_hex": "#EEEEEE"}
        style = {"schema_version": "1.0", "profile_id": "tiny-clubroom", "paper_grain": False,
                 "wet_rim": False, "swatches": {mode: swatch for mode in ("skin", "hair", "uniform")},
                 "iro_toresu_line_hex": "#AF2F23", "line_width_px": 1.5, "max_quantized_delta_e2000": 3.5}
        eyes = {value: f"eye_{value}.png" for value in a.EYES}
        mouths = {value: f"mouth_{value}.png" for value in a.MOUTHS}
        cast = wire({"schema_version": "1.0", "character_id": "iris", "canvas_size": [32, 32], "height_cm": 156,
                     "head_pivot_xy": [16, 16], "eye_roi": [2, 2, 5, 5], "mouth_roi": [7, 8, 10, 11],
                     "body_base_rgba": "body.png", "eye_layers": eyes, "mouth_layers": mouths})
        mix = wire({"schema_version": "1.0", "fps": 24, "mixed_master_wav": "mixed.wav",
                    "subtitles_ass": "dialogue.ass", "subtitles_vtt": "dialogue.vtt",
                    "integrated_lufs": -14, "true_peak_dbtp": -1,
                    "tracks": {"iris": {"mouth_track_24fps": ["closed"]}}})
        body = png((32, 32), (66, 88, 105, 255))
        blank = png((3, 3), (0, 0, 0, 0))
        inputs = {"body.png": body, "mixed.wav": pcm(2, 1000), "dialogue.ass": b"[Script Info]\n",
                  "dialogue.vtt": b"WEBVTT\n", **{name: blank for name in (*eyes.values(), *mouths.values())}}
        pin = a.CornerPin(((2, 2), (30, 2), (30, 16), (2, 16)), "A1", source_size=(32, 32))
        one, two = [a.prepare_shot(cast, mix, inputs, background_png=body, size=(32, 32),
                                  pin=pin, style_profile=wire(style | {"iro_toresu_line_hex": color}))
                    for color in ("#AF2F23", "#2353AF")]
        self.assertNotEqual(one.pin[0].tobytes(), two.pin[0].tobytes())
        self.assertEqual(one.actors[0].body.tobytes(), two.actors[0].body.tobytes())
        self.assertEqual((one.samples, one.frame_count), (1000, 1))


if __name__ == "__main__":
    unittest.main()
