import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image
import support
from scripts.clean_patch import apply_clean_base_patch, patch_frame_directory


class PatchTests(unittest.TestCase):
    def setUp(self):
        y, x = np.indices((120, 200))
        self.base = np.stack((20+x//2+y//4, 10+y+x//4, 40+x//3+y//2), axis=-1).astype("uint8")
        self.box = (.75, .70, .95, .90)

    def test_gain_offset_and_feather(self):
        for gain, offset in ((1.12, 8), (.93, 4), (1.09, 6)):
            reference = np.rint(self.base*gain+offset).astype("uint8")
            marked = reference.copy()
            marked[84:108, 150:190] = 250
            restored = apply_clean_base_patch(marked, self.base, self.box, 6)
            error = restored.astype(float)-reference
            self.assertLess(np.abs(error[84:108, 150:190]).mean()/255, 3/255)
            self.assertLessEqual(np.abs(np.diff(error, axis=1)).max(), 1)
            np.testing.assert_array_equal(restored[:, :144], reference[:, :144])

    def test_resized_base(self):
        large = np.asarray(Image.fromarray(self.base).resize((400, 240)))
        restored = apply_clean_base_patch(self.base, large, self.box)
        self.assertLess(np.abs(restored.astype(float)-self.base).mean(), 1)

    def test_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root/"序列"
            src.mkdir()
            Image.fromarray(self.base).save(root/"base.png")
            for name in ("00.png","01.png"):
                Image.fromarray(self.base).save(src/name)
            dest = patch_frame_directory(src, root/"base.png", root/"patched")
            self.assertEqual(sorted(p.name for p in dest.iterdir()), ["00.png", "01.png"])

    def test_near_full_box_rejected_at_720p(self):
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        with self.assertRaisesRegex(ValueError, "No clean reference ring available"):
            apply_clean_base_patch(frame, frame, box_norm=(0.001, 0.001, 0.999, 0.999))
