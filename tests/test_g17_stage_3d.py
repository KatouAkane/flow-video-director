import ast
from io import BytesIO
from pathlib import Path
import json
import sys
import unittest

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "flow-director"))
from scripts.stage_3d_core import Camera, StageError, axis_warning, blender_script, render_stage, stage_preset


class Stage3dTests(unittest.TestCase):
    def setUp(self):
        self.camera = Camera((0., -4., 1.7), (0., 3., 1.7))

    def test_three_geometric_sets_and_corner_pin_geometry(self):
        for name, screen_id in [
            ("clubroom", "blackboard"), ("diner_booth", "phone"), ("seaside_platform", "platform_sign")
        ]:
            with self.subTest(stage=name):
                stage = stage_preset(name)
                out = render_stage(stage, self.camera)
                artifacts = out.artifacts()
                self.assertEqual(set(artifacts), {"stage_depth.png", "stage_lineart.png", "screen_quads.json"})
                with Image.open(BytesIO(artifacts["stage_depth.png"])) as depth:
                    self.assertEqual(depth.size, (1280, 720))
                    d = np.asarray(depth)
                    self.assertGreaterEqual(d.dtype.itemsize, 2)
                    self.assertGreater(int(d.max()), 255)
                    self.assertTrue(np.any(d == 0))
                with Image.open(BytesIO(artifacts["stage_lineart.png"])) as line:
                    self.assertEqual(line.size, (1280, 720))
                    self.assertEqual(line.mode, "L")
                    self.assertEqual(set(np.unique(np.asarray(line))), {0, 255})
                wire = json.loads(artifacts["screen_quads.json"])
                self.assertEqual(wire["canvas_size"], [1280, 720])
                quad, = wire["quads"]
                self.assertEqual(quad["id"], screen_id)
                (tl_x, tl_y), (tr_x, tr_y), (br_x, br_y), (bl_x, bl_y) = quad["points_xy"]
                self.assertAlmostEqual(tl_x, bl_x, places=4)
                self.assertAlmostEqual(tr_x, br_x, places=4)
                self.assertAlmostEqual(tl_y, tr_y, places=4)
                self.assertAlmostEqual(bl_y, br_y, places=4)
                self.assertGreater(tr_x, tl_x)
                self.assertGreater(bl_y, tl_y)

    def test_perspective_quad_is_repeatable_and_changes_with_camera(self):
        stage = stage_preset("clubroom")
        camera = Camera((2, -3, 1.65), (0, 4, 1.8))
        manual = render_stage(stage, camera)
        self.assertEqual(manual.artifacts(), render_stage(stage, camera).artifacts())
        skewed, = manual.screen_quads["quads"]
        straight, = render_stage(stage, self.camera).screen_quads["quads"]
        self.assertNotEqual(skewed, straight)
        self.assertNotAlmostEqual(skewed["points_xy"][0][1], skewed["points_xy"][1][1], places=2)

    def test_known_metric_depth_and_hidden_edge_culling(self):
        camera = Camera((0, 0, 1), (0, 1, 1), near=1, far=11)
        front = {"id": "front", "min_xyz": (-.75, 2, .5), "max_xyz": (.75, 2.25, 1.5)}
        far = {"id": "rear", "min_xyz": (-.15, 4, .85), "max_xyz": (.15, 4.5, 1.15)}
        one = render_stage({"schema_version": "1.0", "boxes": [front], "screens": []}, camera)
        both = render_stage({"schema_version": "1.0", "boxes": [front, far], "screens": []}, camera)
        self.assertEqual(one.artifacts(), both.artifacts())
        with Image.open(BytesIO(one.depth_png)) as depth:
            self.assertEqual(depth.getpixel((640, 360)), 1 + round((2-1)/(11-1)*65534))
            self.assertEqual(depth.getpixel((10, 10)), 0)

    def test_screen_quad_not_offered_behind_foreground_object_or_camera(self):
        stage = stage_preset("clubroom")
        stage["boxes"].append({"id": "foreground_divider", "min_xyz": (-.45, 1, 1.15),
                               "max_xyz": (.45, 1.2, 2.42)})
        self.assertEqual(render_stage(stage, self.camera).screen_quads["quads"], [])
        stage = stage_preset("clubroom")
        self.assertEqual(render_stage(stage, Camera((0, 8, 1.7), (0, 2, 1.7))).screen_quads["quads"], [])
        self.assertEqual(render_stage(stage, Camera((0, 5.14, 1.7), (0, 6, 1.7))).screen_quads["quads"], [])

    def test_camera_near_plane_clips_faces_not_whole_box(self):
        box = {"id": "clip_box", "min_xyz": (-.4, .2, .8), "max_xyz": (.4, 2, 1.3)}
        scene = {"schema_version": "1.0", "boxes": [box], "screens": []}
        camera = Camera((0, 0, 1), (0, 1, 1), near=.5, far=20)
        d = render_stage(scene, camera).depth_png
        with Image.open(BytesIO(d)) as im:
            self.assertEqual(im.getpixel((640, 360)), 1 + round((2-.5)/(20-.5)*65534))

    def test_hard_surface_only_and_degenerate_inputs_fail_closed(self):
        stage = stage_preset("clubroom")
        stage["boxes"][0]["model"] = "character.vrm"
        with self.assertRaisesRegex(StageError, "unrecognized_fields_or_assets"):
            render_stage(stage, self.camera)
        stage = stage_preset("diner_booth")
        stage["screens"][0]["right_xyz"] = (0., 0., 0.)
        with self.assertRaisesRegex(StageError, "degenerate_vector"):
            render_stage(stage, self.camera)
        with self.assertRaisesRegex(StageError, "degenerate_vector"):
            render_stage(stage_preset("clubroom"), Camera((0., 0., 0.), (0., 0., 1.)))

    def test_axis_alarm_sign_and_neutral_band(self):
        a, b, start = (-1, 0, 0), (1, 0, 0), (-2, -3, 1)
        self.assertIsNone(axis_warning(a, b, start, (2, -2, 4)))
        self.assertEqual(axis_warning(a, b, start, (2, 2, -4)), "W_AXIS_180_CROSSED")
        self.assertIsNone(axis_warning(a, b, start, (2, .01, 4)))
        self.assertIsNone(axis_warning(a, b, start, (2, 0, 4), deadband_m=0))
        with self.assertRaises(StageError):
            axis_warning(a, (-1, 0, 5), start, (2, 1, 4))

    def test_optional_blender_script_is_static_well_formed_and_does_not_clear_user_scene(self):
        script = blender_script(stage_preset("clubroom"), self.camera)
        ast.parse(script)
        self.assertIn("from_pydata", script)
        self.assertIn("blackboard", script)
        self.assertIn("resolution_x = 1280", script)
        self.assertNotIn("bpy.ops", script)
        self.assertNotIn("unlink(", script)
