import unittest
from collections import defaultdict

from gnometree.tree import Layout, layout, route_connections


class Connections(unittest.TestCase):
    def test_siblings_flank_a_couple_in_the_parents_row_without_recorded_sex(self):
        graph = defaultdict(set)
        for parent, child in (
            (2, 1), (3, 1), (7, 2), (7, 4), (8, 3), (8, 5), (8, 6),
        ):
            graph[parent].add((child, 1))
            graph[child].add((parent, -1))
        graph[2].add((3, 0))
        graph[3].add((2, 0))
        scene = layout(graph, 1, 1400, 900, spouses={(2, 3)}, births={5: 55, 6: 65})
        row = sorted((2, 3, 4, 5, 6), key=lambda pid: scene.nodes[pid][0])
        self.assertEqual(row, [4, 2, 3, 6, 5])
        self.assertTrue(all(scene.nodes[pid][1] < 0 for pid in row))

    def test_siblings_on_each_side_are_ordered_from_youngest_to_oldest(self):
        graph = defaultdict(set)
        for a, b in ((1, 2), (1, 3), (1, 4), (2, 5), (2, 6), (2, 7)):
            graph[a].add((b, 0))
            graph[b].add((a, 0))
        births = {1: 20, 2: 90, 3: 40, 4: 50, 5: 55, 6: 65}
        for center in (1, 2):
            with self.subTest(center=center):
                scene = layout(
                    graph, center, 1400, 900, spouses={(1, 2)},
                    sexes={1: "male", 2: "female"}, births=births,
                )
                self.assertEqual(list(sorted(scene.nodes, key=scene.nodes.get)), [4, 3, 1, 2, 6, 5, 7])
                self.assertEqual(scene.nodes[1][0], -scene.nodes[2][0])

    def test_siblings_flank_a_couple_in_the_descendant_row(self):
        graph = {
            1: {(20, 1), (30, 1)},
            2: {(5, 1), (10, 1)},
            5: {(2, -1)},
            10: {(2, -1), (20, 0)},
            20: {(1, -1), (10, 0), (30, 0)},
            30: {(1, -1), (20, 0)},
        }
        sexes = {10: "female", 20: "male"}
        for center in (1, 10, 20):
            with self.subTest(center=center):
                scene = layout(graph, center, 1400, 900, spouses={(10, 20)}, sexes=sexes)
                self.assertEqual(len({scene.nodes[pid][1] for pid in (30, 20, 10, 5)}), 1)
                self.assertEqual(
                    sorted((30, 20, 10, 5), key=lambda pid: scene.nodes[pid][0]),
                    [30, 20, 10, 5],
                )

    def test_explicit_sibling_line_is_hidden_even_when_shared_parent_is_offscreen(self):
        graph = {
            1: {(2, 0), (3, -1), (4, -1)},
            2: {(1, 0), (3, -1)},
            3: {(1, 1), (2, 1)},
            4: {(1, 1)},
        }
        scene = layout(graph, 1, 1200, 600)
        self.assertTrue(scene.solid)
        self.assertFalse(scene.siblings)

        offscreen = Layout(nodes={pid: scene.nodes[pid] for pid in (1, 2)})
        route_connections(offscreen, graph, frozenset())
        self.assertFalse(offscreen.siblings)

    def test_collapsed_branch_preserves_the_centers_direct_line(self):
        graph = defaultdict(set)
        for parent, child in (
            (3, 1), (3, 2), (4, 2), (5, 4), (6, 3), (2, 7), (7, 8), (1, 9), (2, 9),
        ):
            graph[parent].add((child, 1))
            graph[child].add((parent, -1))
        for a, b in ((1, 2), (5, 6)):
            graph[a].add((b, 0))
            graph[b].add((a, 0))
        expanded = layout(graph, 1, 1400, 900)
        self.assertEqual(set(expanded.nodes), set(range(1, 10)))

        collapsed = layout(graph, 1, 1400, 900, collapsed={2})
        self.assertEqual(set(collapsed.nodes), {1, 2, 3, 6, 9})
        self.assertEqual(collapsed.collapsed, {2})
        self.assertNotIn(6, collapsed.hidden)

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
        x, _ = scene.nodes[5]
        self.assertFalse(any(
            start[1] == end[1] == bus and min(start[0], end[0]) <= min(x, mid)
            and max(start[0], end[0]) >= max(x, mid)
            for start, end in scene.solid
        ))
        self.assertFalse(scene.siblings)

    def test_central_couple_orders_both_families_through_grandparents(self):
        graph = defaultdict(set)
        spouses = {(2, 20), (3, 19), (4, 18), (5, 17), (6, 16), (7, 15)}
        for wife, husband in spouses:
            graph[wife].add((husband, 0))
            graph[husband].add((wife, 0))
        for child, parents in {
            20: (18, 4), 2: (19, 3), 18: (16, 6), 4: (17, 5),
            19: (15, 7), 11: (18, 4), 10: (19, 3),
        }.items():
            for parent in parents:
                graph[parent].add((child, 1))
                graph[child].add((parent, -1))
        sexes = {p: sex for wife, husband in spouses for p, sex in ((wife, "female"), (husband, "male"))}

        for center in (2, 20):
            with self.subTest(center=center):
                scene = layout(graph, center, 1400, 900, spouses=spouses, sexes=sexes)
                for row in ((11, 20, 2, 10), (18, 4, 19, 3), (16, 6, 17, 5, 15, 7)):
                    xs = [scene.nodes[p][0] for p in row]
                    self.assertEqual(xs, sorted(xs))
                self.assertEqual(scene.nodes[2][0], -scene.nodes[20][0])
                self.assertLess(scene.nodes[5][0], 0)
                self.assertGreater(scene.nodes[15][0], 0)

    def test_narrow_view_shows_both_families_and_can_reveal_siblings(self):
        graph = {
            1: {(2, 0), (3, 0), (4, -1), (5, -1)},
            2: {(1, 0), (6, -1), (7, -1)},
            3: {(1, 0)},
            4: {(1, 1)}, 5: {(1, 1)}, 6: {(2, 1)}, 7: {(2, 1)},
        }
        spouse = {(1, 2)}
        scene = layout(graph, 1, 400, 600, spouses=spouse)
        self.assertEqual(set(scene.nodes), {1, 2, 4, 6})
        self.assertIn(1, scene.hidden)
        revealed = layout(graph, 1, 400, 600, page=1, earlier=scene.nodes, spouses=spouse)
        self.assertIn(3, revealed.nodes)

    def test_siblings_keep_distinct_style(self):
        graph = {1: {(2, 0)}, 2: {(1, 0)}}
        scene = layout(graph, 1, 800, 600)
        self.assertFalse(scene.solid)
        self.assertEqual(len(scene.siblings), 1)
