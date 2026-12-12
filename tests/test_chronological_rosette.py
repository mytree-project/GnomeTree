import math
import unittest

from gnometree.chronological import MISSING_TAIL, YEAR_WIDTH, layout_chronological_rosette
from gnometree.dates import GeneDate, Point
from gnometree.tree import ROSETTE_CENTER_RADIUS, layout_ancestor_rosette


def exact(year, month=None, day=None):
    return GeneDate("exact", Point(year, month, day))


class ChronologicalRosetteTests(unittest.TestCase):
    def setUp(self):
        self.parents = {
            1: {2: "father", 3: "mother"},
            2: {4: "father", 5: "mother"},
            3: {6: "father", 7: "mother"},
        }
        self.births = {person: exact(year) for person, year in enumerate(
            (1990, 1960, 1970, 1930, 1935, 1940, 1948), 1
        )}

    def layout(self, depth=2):
        return layout_chronological_rosette(lambda pid: self.parents.get(pid, {}), 1, self.births, depth)

    def test_reference_geometry_uses_one_scale_and_preserves_angular_slots(self):
        rosette = self.layout()
        standard = layout_ancestor_rosette(lambda pid: self.parents.get(pid, {}), 1, 2)
        for ring, standard_ring in zip(rosette.rings, standard.rings):
            self.assertEqual(tuple(sector.slot for sector in ring), standard_ring)
        self.assertEqual(
            [round((s.outer - s.inner) / YEAR_WIDTH) for ring in rosette.rings for s in ring],
            [30, 20, 30, 25, 30, 22],
        )
        for sector in rosette.rings[0]:
            self.assertEqual(sector.inner, ROSETTE_CENTER_RADIUS)
            self.assertEqual(sector.outer_fade, 0)
        for index, sector in enumerate(rosette.rings[1]):
            self.assertEqual(sector.inner, rosette.rings[0][index // 2].outer)
        self.assertEqual(dict(rosette.decades())[1960], rosette.rings[0][0].outer)

    def test_same_full_date_has_same_radius_in_different_generations(self):
        self.births[2] = self.births[6] = exact(1960, 7, 17)
        rosette = self.layout()
        self.assertEqual(rosette.rings[0][0].outer, rosette.rings[1][2].outer)
        self.assertGreater(rosette.rings[0][0].outer, ROSETTE_CENTER_RADIUS + 29 * YEAR_WIDTH)
        self.assertLess(rosette.rings[0][0].outer, ROSETTE_CENTER_RADIUS + 30 * YEAR_WIDTH)

    def test_unknown_approximate_and_conflicting_dates_keep_people_and_fade(self):
        self.births[2] = GeneDate()
        self.births[3] = GeneDate("about", Point(1970))
        self.births[6] = exact(1980)
        rosette = self.layout()
        father, mother = rosette.rings[0]
        self.assertGreater(father.outer_fade, 0)
        self.assertGreater(mother.outer_fade, 0)
        conflict = rosette.rings[1][2]
        self.assertGreater(conflict.outer, conflict.inner)
        self.assertGreater(conflict.outer_fade, 0)
        self.assertEqual(conflict.slot.person, 6)
        self.assertEqual(conflict.missing_parents, (True, True))
        self.assertGreaterEqual(rosette.radius, conflict.outer + MISSING_TAIL)

    def test_missing_and_hidden_parents_are_distinct(self):
        self.parents[2].pop(5)
        rosette = self.layout(depth=1)
        self.assertTrue(rosette.can_expand)
        self.assertEqual(rosette.rings[0][0].missing_parents, (False, True))
        expanded = self.layout()
        self.assertEqual([sector.slot.person for sector in expanded.rings[1]], [4, 6, 7])

    def test_unknown_center_uses_dates_only_if_available_and_keeps_gutter_clear(self):
        self.births.pop(1)
        dated = self.layout()
        self.assertTrue(dated.center_uncertain)
        self.assertIsNotNone(dated.origin)
        self.assertTrue(list(dated.decades()))
        self.births.clear()
        undated = self.layout()
        self.assertIsNone(undated.origin)
        self.assertEqual(list(undated.decades()), [])
        self.assertEqual(dated.person_at(0, 0, gutter=14), 1)
        father = dated.rings[0][0]
        distance = (father.inner + father.outer) / 2
        self.assertEqual(dated.person_at(0, distance, gutter=14), 2)
        self.assertIsNone(dated.person_at(math.sqrt(distance ** 2 - 25), 5, gutter=14))
