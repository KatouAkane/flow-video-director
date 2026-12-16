"""Pure G7 scene contract tests; synthetic IDs, no decoder or renderer."""
from dataclasses import FrozenInstanceError
import json
import math
import unittest

import support  # Registers the same installed scripts import as existing tests.
from scripts import comp_scene as model, quote_gate


def fixture():
    assets = [{"id": name, "kind": "rgba"}
              for name in ("background", "title", "singer", "petals", "mouth_closed",
                           "mouth_half", "mouth_open", "eyes_closed")]
    return {
        "schema": model.SCHEMA, "duration_ms": 3000, "seed": 7, "assets": assets,
        "camera": {
            "focal_mm": 35, "position": [0, 0, 640],
            "tracks": {"position": [{"ms": 0, "value": [0, 0, 640], "easing": [.82, 0, .18, 1]},
                                    {"ms": 1500, "value": [32, -12, 550]}]},
            "effects": [{"kind": "impact_wiggle", "frequency_hz": 8, "amp_px": 4, "decay_frames": 3}],
        },
        "comp_layers": [
            {"id": "back", "asset": "background", "position": [0, 0, -300], "blur_px": 3},
            {"id": "copy", "asset": "title", "position": [0, 10, -100],
             "matte": {"source_layer": "subject", "mode": "inverse_alpha"},
             "tracks": {"opacity": [{"ms": 0, "value": 0, "easing": [.2, .6, .3, 1]},
                                    {"ms": 250, "value": 1}],
                        "blend": [{"ms": 0, "value": "normal"}, {"ms": 750, "value": "screen"}]}},
            {"id": "subject", "asset": "singer", "position": [0, 0, 0],
             "effects": [{"kind": "lip_sync", "closed": "mouth_closed", "half": "mouth_half",
                          "open": "mouth_open", "blink": "eyes_closed"}]},
            {"id": "front", "asset": "petals", "position": [0, 0, 120], "blend": "add"},
        ],
        "adjustments": [{"kind": "fake_deep_glow", "core_px": 2, "halo_px": 12, "strength": .3},
                        {"kind": "rgb_split", "offset_px": 3, "duration_frames": 2}],
    }


def parse(value):
    return model.parse_scene(json.dumps(value))


class CompSceneTests(unittest.TestCase):
    def test_typed_immutable_scene_uses_logical_assets_and_preserves_order(self):
        scene = parse(fixture())
        self.assertEqual(scene.schema, "Flow/comp-scene/1")
        self.assertEqual((scene.duration_ms, scene.seed), (3000, 7))
        self.assertEqual([layer.id for layer in scene.comp_layers], ["back", "copy", "subject", "front"])
        self.assertEqual([layer.position[2] for layer in scene.comp_layers], [-300, -100, 0, 120])
        self.assertEqual(scene.comp_layers[1].matte, model.Matte("subject", "inverse_alpha"))
        self.assertEqual(scene.comp_layers[3].scale, (1, 1))
        self.assertEqual([t.property for t in scene.comp_layers[1].tracks], ["blend", "opacity"])
        self.assertEqual(scene.comp_layers[1].tracks[1].keys[0].easing, (.2, .6, .3, 1))
        self.assertEqual(scene.comp_layers[2].effects[0].params[-1], ("blink", "eyes_closed"))
        self.assertEqual(dict(scene.adjustments[1].params)["duration_frames"], 2)
        source = fixture()
        different_field_order = json.dumps(source, sort_keys=True, indent=1).encode("utf-8")
        self.assertEqual(scene, model.parse_scene(different_field_order))
        source["comp_layers"][0]["position"][2] = 15
        self.assertEqual(scene.comp_layers[0].position[2], -300)
        with self.assertRaises(FrozenInstanceError):
            scene.camera.focal_mm = 50

    def test_lens_presets_use_fixed_horizontal_sensor_and_bounded_pose(self):
        value = fixture()
        wide = parse(value).camera
        value["camera"]["focal_mm"] = 50
        portrait = parse(value).camera
        self.assertEqual(wide.focal_mm, 35)
        self.assertAlmostEqual(wide.horizontal_fov_deg, math.degrees(2 * math.atan(36 / 70)))
        self.assertAlmostEqual(portrait.horizontal_fov_deg, math.degrees(2 * math.atan(36 / 100)))
        self.assertLess(portrait.horizontal_fov_deg, wide.horizontal_fov_deg)
        self.assertEqual(wide.near_plane, 1)
        value["camera"]["focal_mm"] = 42
        with self.assertRaisesRegex(ValueError, "Unsupported focal length"):
            parse(value)
        value["camera"]["focal_mm"] = 35
        value["camera"]["near_plane"] = 0
        with self.assertRaises(ValueError):
            parse(value)

    def test_inert_scene_rejects_invalid_layout_nonfinite_and_duplicates(self):
        value = fixture()
        raw = json.dumps(value)
        self.assertIn('"duration_ms": 3000', raw)
        with self.assertRaisesRegex(ValueError, "Duplicate scene field"):
            model.parse_scene(raw.replace('"duration_ms": 3000', '"duration_ms": 3000, "duration_ms": 3000', 1))
        for document in (b" " * (model.MAX_BYTES + 1), b"\xff", [], "{}"):
            with self.subTest(type_=type(document).__name__), self.assertRaises(ValueError):
                model.parse_scene(document)
        for invalid in (True, float("nan"), float("inf"), -1):
            value = fixture()
            value["comp_layers"][0]["opacity"] = invalid
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                parse(value)
        value = fixture()
        value["extra"] = {"kind": "unknown"}
        with self.assertRaisesRegex(ValueError, "Invalid scene fields"):
            parse(value)

    def test_keyframes_reject_duplicate_nonmonotone_discrete_easing_and_unsafe_effect_shapes(self):
        value = fixture()
        opacity = value["comp_layers"][1]["tracks"]["opacity"]
        for ms in (0, -1, 3001, True):
            opacity[1]["ms"] = ms
            with self.subTest(ms=ms), self.assertRaises(ValueError):
                parse(value)
        opacity[1]["ms"] = 250
        opacity[0]["easing"] = [1.1, .6, .3, 1]
        with self.assertRaises(ValueError):
            parse(value)
        opacity[0]["easing"] = [.2, .6, .3, 1]
        value["comp_layers"][1]["tracks"]["blend"][0]["easing"] = [.2, .6, .3, 1]
        with self.assertRaisesRegex(ValueError, "Discrete blend"):
            parse(value)
        value = fixture()
        value["adjustments"][0]["halo_px"] = 1
        with self.assertRaisesRegex(ValueError, "extend beyond"):
            parse(value)
        value = fixture()
        for effect in ({"kind": "other"}, {"kind": "rgb_split", "offset_px": 3, "duration_frames": True}):
            value["adjustments"] = [effect]
            with self.subTest(effect=effect), self.assertRaises(ValueError):
                parse(value)
        value = fixture()
        value["comp_layers"][2]["effects"][0]["blink"] = "unregistered_asset"
        with self.assertRaisesRegex(ValueError, "Unknown RGBA"):
            parse(value)

    def test_ids_matte_references_and_cycle_are_strict(self):
        value = fixture()
        value["assets"].append({"id": "background", "kind": "rgba"})
        with self.assertRaisesRegex(ValueError, "Duplicate asset ID"):
            parse(value)
        value = fixture()
        value["comp_layers"][2]["id"] = "copy"
        with self.assertRaisesRegex(ValueError, "Duplicate layer ID"):
            parse(value)
        value = fixture()
        value["comp_layers"][2]["asset"] = "unregistered_asset"
        with self.assertRaisesRegex(ValueError, "Unknown layer asset"):
            parse(value)
        value = fixture()
        value["comp_layers"][1]["matte"]["source_layer"] = "missing"
        with self.assertRaisesRegex(ValueError, "Unknown matte layer"):
            parse(value)
        value = fixture()
        value["comp_layers"][2]["matte"] = {"source_layer": "copy", "mode": "alpha"}
        with self.assertRaisesRegex(ValueError, "Matte cycle"):
            parse(value)

    def test_aggregate_budgets_apply_across_valid_individual_layers(self):
        value = fixture()
        base_layer = fixture()["comp_layers"][0]
        keys = [{"ms": n, "value": .5} for n in range(model.MAX_TRACK_KEYS)]
        value["comp_layers"] = [{**base_layer, "id": f"plane{n}", "tracks": {"opacity": keys}}
                                for n in range(model.MAX_LAYERS)]
        with self.assertRaisesRegex(ValueError, "Scene keyframe budget"):
            parse(value)
        base_effects = fixture()["adjustments"]
        value["comp_layers"] = [{**base_layer, "id": f"plane{n}", "effects": base_effects}
                                for n in range(model.MAX_LAYERS)]
        with self.assertRaisesRegex(ValueError, "Scene effect budget"):
            parse(value)
        value["comp_layers"].append({**base_layer, "id": "extra"})
        with self.assertRaisesRegex(ValueError, "layer count"):
            parse(value)

    def test_legacy_project_validation_is_a_separate_entrypoint(self):
        plan = support.example("live_wallpaper")
        self.assertEqual(quote_gate.validate_project_plan(plan), [])
        with self.assertRaisesRegex(ValueError, "Invalid scene fields"):
            parse(plan)
        self.assertTrue(quote_gate.validate_project_plan(fixture()))


if __name__ == "__main__":
    unittest.main()
