import unittest
from collections import defaultdict

from gnometree.tree import layout


class Connections(unittest.TestCase):
    def test_shared_bus_only_for_children_of_both_spouses(self):
        graph = defaultdict(set)
        for parent, child in ((1, 3), (2, 3), (1, 4), (2, 4), (1, 5)):
            graph[parent].add((child, 1))
            graph[child].add((parent, -1))
        graph[1].add((2, 0))
        graph[2].add((1, 0))
        scene = layout(graph, 1, 1200, 600, spouses={(1, 2)})
        left, right = sorted((scene.nodes[1][0], scene.nodes[2][0]))
        self.assertIn([(left + 90, 0), (right - 90, 0)], scene.solid)
        mid = (left + right) / 2
        bus = next(end[1] for start, end in scene.solid if start == (mid, 0))
        for child in (3, 4):
            x, y = scene.nodes[child]
            self.assertIn([(x, bus), (x, y - 38)], scene.solid)
        x, y = scene.nodes[5]
        self.assertNotIn([(x, bus), (x, y - 38)], scene.solid)
        self.assertFalse(scene.siblings)

    def test_siblings_keep_distinct_style(self):
        graph = {1: {(2, 0)}, 2: {(1, 0)}}
        scene = layout(graph, 1, 800, 600)
        self.assertFalse(scene.solid)
        self.assertEqual(len(scene.siblings), 1)
