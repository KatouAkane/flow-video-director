import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image
import support
from scripts.frame_qa import analyze_frame_sequence, audit_cutout_dark_matte, build_contact_sheet_12


def frames(levels):
    return [np.full((32, 48, 3), level, np.uint8) for level in levels]


class FrameTests(unittest.TestCase):
    def test_periodic_double_steps(self):
        steps = [5 if i % 4 == 0 else 2 for i in range(1, 41)]
        result = analyze_frame_sequence(frames(np.cumsum([0]+steps)), 24)
        self.assertEqual(result["jitter_frame_indices"], list(range(4, 41, 4)))

    def test_collapse_and_earliest_trim(self):
        result = analyze_frame_sequence(frames([0]*80+[200, 0]*10), 30, 2)
        self.assertEqual(result["collapse_frame_indices"], list(range(80, 100)))
        self.assertEqual((result["trim_start_sec"], result["trim_end_sec"]), (0, 2))

    def test_later_clean_window(self):
        result = analyze_frame_sequence(frames([240, 0, 240, 0, 1, 2, 3]), 2, 2)
        self.assertEqual(result["best_start_frame"], 3)

    def test_loop_seam(self):
        for last, ok in ((0, True), (200, False)):
            result = analyze_frame_sequence(frames([0, 1, 2, 1, last]), 30, check_loop_seam=True)
            self.assertEqual(result["loop_seamless"], ok)
            self.assertEqual(result["recommend_crossfade_frames"] == 0, ok)
            self.assertAlmostEqual(result["seam_mse"], last**2, places=1)

    def test_contact_sheet(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = build_contact_sheet_12(frames(range(0, 240, 10)), 24, Path(tmp)/"sheet.jpg")
            with Image.open(dest) as im:
                self.assertEqual(im.format, "JPEG")
                self.assertEqual(im.size, (384, 96))
                self.assertGreater(im.getpixel((300, 90))[0], 220)

    def test_dark_matte(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"cut.png"
            for shade, passed in ((230, False), (128, True)):
                cut = np.full((20, 20, 4), 255, dtype=np.uint8)
                cut[0, :, :] = [shade, shade, shade, 100]
                Image.fromarray(cut).save(path)
                result = audit_cutout_dark_matte(path)
                self.assertEqual(result["edge_pixel_count"], 20)
                self.assertEqual(result["passed"], passed)
                self.assertEqual(result["halo_ratio"], float(not passed))
                self.assertTrue(path.with_name("cut_dark_matte_check.jpg").exists())
