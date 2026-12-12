import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gnometree.preferences import Preferences
from gnometree.tree import layout


class PreferencesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "config" / "preferences.json"

    def test_defaults_round_trip_and_reset(self):
        preferences = Preferences(self.path)
        defaults = {
            "color_by_sex": True, "shade_deceased": True, "vertical_depth": 3,
            "hourglass_ancestors": 3, "hourglass_descendants": 3,
            "ancestor_rings": 3, "descendant_rings": 3, "language": "pl",
        }
        self.assertEqual(preferences.values, defaults)
        custom = {
            "color_by_sex": False, "shade_deceased": False, "vertical_depth": 0,
            "hourglass_ancestors": 4, "hourglass_descendants": 2,
            "ancestor_rings": 7, "descendant_rings": 8, "language": "en",
        }
        preferences.save(custom)
        self.assertEqual(Preferences(self.path).values, custom)
        preferences.save({})
        self.assertEqual(Preferences(self.path).values, defaults)

    def test_malformed_and_out_of_range_values_fall_back_individually(self):
        self.path.parent.mkdir()
        self.path.write_text(json.dumps({
            "color_by_sex": 0, "shade_deceased": False, "vertical_depth": True,
            "hourglass_ancestors": -1, "hourglass_descendants": 21,
            "ancestor_rings": 8, "descendant_rings": 2.5, "language": ["en"],
        }), encoding="utf-8")
        values = Preferences(self.path).values
        self.assertIs(values["color_by_sex"], True)
        self.assertIs(values["shade_deceased"], False)
        self.assertEqual(values["language"], "pl")
        for key in ("vertical_depth", "hourglass_ancestors", "hourglass_descendants", "ancestor_rings",
                    "descendant_rings"):
            self.assertEqual(values[key], 3, key)

    def test_failed_write_preserves_previous_preferences(self):
        preferences = Preferences(self.path)
        preferences.save({"color_by_sex": False})
        with patch.object(Path, "replace", side_effect=OSError):
            with self.assertRaises(OSError):
                preferences.save({"color_by_sex": True})
        self.assertFalse(preferences.values["color_by_sex"])
        self.assertFalse(Preferences(self.path).values["color_by_sex"])
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_vertical_depth_preserves_default_and_allows_only_the_center(self):
        graph = {
            pid: [(other, other - pid) for other in (pid - 1, pid + 1) if 0 <= other <= 9]
            for pid in range(10)
        }
        self.assertEqual(set(layout(graph, 4, 1140, 760).nodes), set(range(1, 8)))
        self.assertEqual(set(layout(graph, 4, 1140, 760, depth=1).nodes), {3, 4, 5})
        self.assertEqual(set(layout(graph, 4, 1140, 760, depth=0).nodes), {4})
