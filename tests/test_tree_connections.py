import unittest
from collections import defaultdict
from fractions import Fraction
from math import cos, sin, tau

from gnometree.tree import (
    ANCESTORS, COLUMN_SPACING, DESCENDANTS, HOURGLASS_COLUMN_SPACING, HOURGLASS_ROW_SPACING, ROW_SPACING,
    MAX_ROSETTE_DEPTH, ROSETTE_CENTER_RADIUS, ROSETTE_RADIAL_START, ROSETTE_RING_WIDTH, ROSETTE_START_ANGLE,
    Layout, Navigation, layout, layout_ancestor_rosette, layout_descendant_rosette, layout_hourglass,
    rosette_ring_radius, route_connections,
)


def occupied_slots(sectors):
    return {slot: sector.person for slot, sector in enumerate(sectors) if sector.person is not None}


def family_graph(parents, spouses=(), siblings=()):
    graph = defaultdict(set)
    for child, family in parents.items():
        for parent in family:
            graph[parent].add((child, 1))
            graph[child].add((parent, -1))
    for a, b in (*spouses, *siblings):
        graph[a].add((b, 0))
        graph[b].add((a, 0))
    return graph


def connector_intersections(scene):
    # Read the rendered segments independently of the layout's score.
    # A drop or stem ends at its own rail, never crosses through it.
    rails, verticals = [], []
    for path in scene.solid:
        for (x, y), (xx, yy) in zip(path, path[1:]):
            if y == yy and y % ROW_SPACING:
                rails.append((min(x, xx), max(x, xx), y))
            elif x == xx:
                verticals.append((x, min(y, yy), max(y, yy)))
    return [
        (x, y) for left, right, y in rails for x, top, bottom in verticals
        if left <= x <= right and top < y < bottom
    ]


class Connections(unittest.TestCase):
    def test_rosette_preserves_empty_sectors_and_splits_each_branch(self):
        parents = {
            1: {2: "mother"}, 2: {3: "father", 4: "mother"},
            3: {5: "mother"}, 4: {5: "father"}, 5: {6: "father"},
        }
        get_parents = lambda p: parents.get(p, {})
        rosette = layout_ancestor_rosette(get_parents, 1)
        self.assertEqual(tuple(map(occupied_slots, rosette.rings)), ({1: 2}, {2: 3, 3: 4}, {5: 5, 6: 5}))
        self.assertTrue(rosette.can_expand)
        self.assertEqual(rosette.person_at(0, 0), 1)
        self.assertEqual(rosette.person_at(0, -ROSETTE_CENTER_RADIUS - 1), 2)
        self.assertIsNone(rosette.person_at(0, ROSETTE_CENTER_RADIUS + 1))
        for generation, sectors in enumerate(rosette.rings, 1):
            radius = ROSETTE_CENTER_RADIUS + (generation - 0.5) * ROSETTE_RING_WIDTH
            count = 1 << generation
            self.assertEqual(len(sectors), count)
            for slot in range(count):
                angle = ROSETTE_START_ANGLE + tau * (slot + 0.5) / count
                self.assertEqual(rosette.person_at(radius * cos(angle), radius * sin(angle)), sectors[slot].person)
        self.assertIsNone(rosette.person_at(0, -rosette.radius - 1))

        expanded = layout_ancestor_rosette(get_parents, 1, 4)
        self.assertEqual(expanded.rings[:-1], rosette.rings)
        self.assertEqual(occupied_slots(expanded.rings[-1]), {10: 6, 12: 6})
        self.assertFalse(expanded.can_expand)
        collapsed = layout_ancestor_rosette(get_parents, 1, 0)
        self.assertEqual(collapsed.rings, ())
        self.assertTrue(collapsed.can_expand)
        self.assertEqual(collapsed.person_at(0, 0), 1)

    def test_rosette_keeps_three_empty_rings_and_accepts_unassigned_parent_roles(self):
        isolated = layout_ancestor_rosette(lambda _: {}, 1)
        self.assertEqual(tuple(map(len, isolated.rings)), (2, 4, 8))
        self.assertEqual(tuple(map(occupied_slots, isolated.rings)), ({}, {}, {}))
        self.assertFalse(isolated.can_expand)
        rosette = layout_ancestor_rosette(lambda p: {2: "mother", 3: None} if p == 1 else {}, 1)
        self.assertEqual(tuple(map(occupied_slots, rosette.rings)), ({0: 3, 1: 2}, {}, {}))

    def test_rosette_caps_deep_ancestry_and_hits_people_in_longer_sectors(self):
        def parents(pid):
            return {pid + 1: "mother"} if pid <= 80 else {}

        self.assertTrue(layout_ancestor_rosette(parents, 1, MAX_ROSETTE_DEPTH - 1).can_expand)
        rosette = layout_ancestor_rosette(parents, 1, 80)
        self.assertEqual(len(rosette.rings), MAX_ROSETTE_DEPTH)
        self.assertFalse(rosette.can_expand)
        self.assertEqual(rosette.radius, rosette_ring_radius(MAX_ROSETTE_DEPTH))
        for generation in range(ROSETTE_RADIAL_START, MAX_ROSETTE_DEPTH + 1):
            inner = rosette_ring_radius(generation - 1)
            outer = rosette_ring_radius(generation)
            self.assertGreater(outer - inner, ROSETTE_RING_WIDTH)
            angle = ROSETTE_START_ANGLE + tau * (1 - 0.5 / (1 << generation))
            for radius in (inner + 1, outer - 1):
                self.assertEqual(rosette.person_at(radius * cos(angle), radius * sin(angle)), generation + 1)
        self.assertIsNone(rosette.person_at(rosette.radius + 1, 0))

    def test_descendant_rosette_splits_only_the_parent_sector_for_each_set_of_children(self):
        graph = defaultdict(set)
        for parent, child in (
            (1, 2), (1, 3), (1, 4), (1, 5), (20, 2), (20, 3), (20, 22), (21, 4), (21, 5),
            (2, 6), (2, 7), (2, 8), (4, 8), (4, 9), (5, 10), (5, 11), (6, 12), (12, 13),
        ):
            graph[parent].add((child, DESCENDANTS))
            graph[child].add((parent, ANCESTORS))
        graph[1].update({(20, 0), (21, 0)})

        rosette = layout_descendant_rosette(graph, 1)
        self.assertEqual(len(rosette.rings), 3)
        self.assertTrue(rosette.can_expand)
        self.assertEqual(rosette.person_at(0, 0), 1)
        self.assertEqual([sector.person for sector in rosette.rings[0]], [2, 3, 4, 5])
        self.assertTrue(all(sector.end - sector.start == Fraction(1, 4) for sector in rosette.rings[0]))
        self.assertEqual(
            [(sector.start, sector.end, sector.person) for sector in rosette.rings[1]],
            [(Fraction(a, 24), Fraction(b, 24), person) for a, b, person in (
                (0, 2, 6), (2, 4, 7), (4, 6, 8), (6, 12, None),
                (12, 15, 8), (15, 18, 9), (18, 21, 10), (21, 24, 11),
            )],
        )
        self.assertEqual(rosette.rings[2][0].person, 12)
        self.assertEqual(rosette.rings[2][0].end, Fraction(1, 12))
        self.assertTrue(all(sector.person is None for sector in rosette.rings[2][1:]))
        radius = (rosette_ring_radius(1) + rosette_ring_radius(2)) / 2
        for sector in rosette.rings[1]:
            angle = tau * (sector.start + sector.end) / 2
            self.assertEqual(rosette.person_at(radius * cos(angle), radius * sin(angle)), sector.person)

        expanded = layout_descendant_rosette(graph, 1, 4)
        self.assertEqual(expanded.rings[:-1], rosette.rings)
        self.assertEqual(expanded.rings[-1][0].person, 13)
        self.assertFalse(expanded.can_expand)

    def test_descendant_rosette_orders_siblings_and_stops_at_the_last_known_ring(self):
        graph = {1: {(2, DESCENDANTS), (3, DESCENDANTS), (4, DESCENDANTS)}}
        names = {2: ("Zając", "Ola"), 3: ("Kowal", "Jan"), 4: ("Wójcik", "Ewa")}
        rosette = layout_descendant_rosette(graph, 1, names=names, births={4: 1900})
        self.assertEqual(len(rosette.rings), 1)
        self.assertEqual([sector.person for sector in rosette.rings[0]], [4, 3, 2])
        self.assertFalse(rosette.can_expand)
        collapsed = layout_descendant_rosette(graph, 1, 0)
        self.assertEqual(collapsed.rings, ())
        self.assertTrue(collapsed.can_expand)
        childless = layout_descendant_rosette(graph, 2)
        self.assertEqual(childless.rings, ())
        self.assertFalse(childless.can_expand)

    def test_hourglass_only_displays_direct_relatives_in_generation_columns(self):
        graph = defaultdict(set)
        for parent, child in (
            (2, 1), (3, 1), (4, 2), (5, 2), (6, 3), (7, 3), (8, 4), (9, 8), (10, 8),
            (1, 11), (20, 11), (1, 12), (21, 12), (11, 13), (12, 14), (13, 15), (15, 16),
            (20, 22), (2, 23),
        ):
            graph[parent].add((child, 1))
            graph[child].add((parent, -1))
        for a, b in ((1, 20), (1, 21), (11, 12)):
            graph[a].add((b, 0))
            graph[b].add((a, 0))

        scene = layout_hourglass(graph, 1)
        columns = {
            -3: {8}, -2: {4, 5, 6, 7}, -1: {2, 3}, 0: {1}, 1: {11, 12}, 2: {13, 14}, 3: {15},
        }
        self.assertEqual(set(scene.nodes), {(pid, gen) for gen, ids in columns.items() for pid in ids})
        self.assertEqual(scene.nodes[1, 0], (0, 0))
        for (_, generation), (x, _) in scene.nodes.items():
            self.assertEqual(x, -generation * HOURGLASS_COLUMN_SPACING)
        self.assertEqual(scene.generations, {ANCESTORS: (3, True), DESCENDANTS: (3, True)})
        self.assertEqual(len(scene.solid), len(scene.nodes) - 1)

        changed = layout_hourglass(graph, 1, {ANCESTORS: 4, DESCENDANTS: 2})
        self.assertEqual(set(changed.nodes) - set(scene.nodes), {(9, -4), (10, -4)})
        self.assertEqual(set(scene.nodes) - set(changed.nodes), {(15, 3)})
        self.assertEqual(changed.generations, {ANCESTORS: (4, False), DESCENDANTS: (2, True)})

    def test_hourglass_keeps_all_paths_to_a_shared_ancestor(self):
        graph = {
            1: {(2, -1), (3, -1)}, 2: {(4, -1), (1, 1)}, 3: {(4, -1), (5, -1), (1, 1)},
            4: {(2, 1), (3, 1), (5, 1)}, 5: {(4, -1), (3, 1)},
        }
        scene = layout_hourglass(graph, 1)
        self.assertEqual({generation for pid, generation in scene.nodes if pid == 4}, {-2, -3})
        self.assertEqual(len(scene.solid), 6)
        self.assertEqual(scene.generations, {ANCESTORS: (3, False), DESCENDANTS: (0, False)})
        self.assertGreaterEqual(abs(scene.nodes[2, -1][1] - scene.nodes[3, -1][1]), HOURGLASS_ROW_SPACING)

    def test_hourglass_ancestors_align_from_parents_back_to_the_center(self):
        graph = defaultdict(set)
        for parent, child in (
            (2, 1), (3, 1), (4, 2), (5, 2), (6, 3), (7, 4), (8, 4), (9, 5), (10, 7), (1, 11),
        ):
            graph[parent].add((child, 1))
            graph[child].add((parent, -1))

        for depth in (2, 3, 4):
            with self.subTest(depth=depth):
                scene = layout_hourglass(graph, 1, {ANCESTORS: depth})
                heights = {node: y for node, (_, y) in scene.nodes.items()}
                for (person, generation), y in heights.items():
                    parents = [
                        heights[parent, generation - 1] for parent, delta in graph[person]
                        if delta == ANCESTORS and (parent, generation - 1) in heights
                    ]
                    if generation <= 0 and parents:
                        self.assertEqual(y, sum(parents) / len(parents))
                self.assertEqual(heights[6, -2] - heights[5, -2], HOURGLASS_ROW_SPACING)
                self.assertEqual(heights[1, 0], heights[11, 1])

    def test_seven_generations_can_extend_toward_either_end_of_the_tree(self):
        graph = defaultdict(set)
        for parent in range(10):
            child = parent + 1
            graph[parent].add((child, 1))
            graph[child].add((parent, -1))

        for center, generations in ((1, range(-1, 6)), (5, range(-3, 4)), (9, range(-5, 2))):
            with self.subTest(center=center):
                scene = layout(graph, center, 800, 480)
                self.assertEqual({y for _, y in scene.nodes.values()}, {n * ROW_SPACING for n in generations})
                self.assertEqual(scene.nodes[center], (0, 0))

    def test_sparse_generation_spreads_families_while_spouses_stay_together(self):
        graph = defaultdict(set)
        spouses = {(2, 3), (4, 5)}
        for a, b in spouses:
            graph[a].add((b, 0))
            graph[b].add((a, 0))
        for child, parents in {
            2: (1,), 4: (1,), 6: (2, 3), 7: (2, 3), 8: (2, 3),
            9: (4, 5), 10: (4, 5), 11: (4, 5),
        }.items():
            for parent in parents:
                graph[parent].add((child, 1))
                graph[child].add((parent, -1))

        scene = layout(graph, 1, 1400, 900, spouses=spouses)
        sparse, dense = (
            sorted(x for x, y in scene.nodes.values() if y == level * ROW_SPACING)
            for level in (1, 2)
        )
        self.assertEqual(dense[-1] - dense[0], 5 * COLUMN_SPACING)
        self.assertLess(sparse[-1] - sparse[0], dense[-1] - dense[0])
        for a, b in spouses:
            self.assertEqual(abs(scene.nodes[a][0] - scene.nodes[b][0]), COLUMN_SPACING)
        self.assertGreater(sparse[2] - sparse[1], COLUMN_SPACING)

    def test_ancestors_follow_their_children_even_with_a_wide_descendant_row(self):
        graph = defaultdict(set)
        spouses = {(1, 2), (3, 4), (5, 6), (8, 9), (10, 11)}
        for a, b in spouses:
            graph[a].add((b, 0))
            graph[b].add((a, 0))
        for child, parents in {
            1: (3, 4), 2: (5, 6), 3: (7,), 7: (8, 9), 8: (10, 11),
            **dict.fromkeys(range(12, 19), (1, 2)),
        }.items():
            for parent in parents:
                graph[parent].add((child, 1))
                graph[child].add((parent, -1))

        scene = layout(graph, 1, 1400, 900, spouses=spouses)
        xs = {pid: x for pid, (x, _) in scene.nodes.items()}
        self.assertLess(abs((xs[3] + xs[4]) / 2 - xs[1]), COLUMN_SPACING)
        self.assertLess(abs((xs[5] + xs[6]) / 2 - xs[2]), COLUMN_SPACING)
        self.assertEqual(xs[7], xs[3])
        self.assertEqual((xs[8] + xs[9]) / 2, xs[7])
        self.assertEqual((xs[10] + xs[11]) / 2, xs[8])
        self.assertIn([(xs[7], -2 * ROW_SPACING + 38), (xs[7], -2 * ROW_SPACING + 68)], scene.solid)

    def test_siblings_on_the_right_do_not_pull_both_parent_couples_to_the_left(self):
        graph = defaultdict(set)
        spouses = {(2, 3), (4, 5), (6, 7), (10, 11)}
        for a, b in spouses:
            graph[a].add((b, 0))
            graph[b].add((a, 0))
        for child, parents in {
            1: (2, 3), 2: (4, 5), 3: (6, 7), 7: (10, 11), 8: (10, 11), 9: (10, 11),
        }.items():
            for parent in parents:
                graph[parent].add((child, 1))
                graph[child].add((parent, -1))

        for owner in (7, 10):
            with self.subTest(owner=owner):
                scene = layout(graph, 1, 1400, 900, spouses=spouses, revealed=((owner, 8), (owner, 9)))
                xs = {pid: x for pid, (x, _) in scene.nodes.items()}
                left, right = (xs[4] + xs[5]) / 2, (xs[6] + xs[7]) / 2
                self.assertEqual(left + right, xs[2] + xs[3])
                self.assertLessEqual(max(abs(left - xs[2]), abs(right - xs[3])), COLUMN_SPACING / 2)
                self.assertEqual([xs[p] for p in (4, 5, 6, 7, 8, 9)], sorted(xs[p] for p in (4, 5, 6, 7, 8, 9)))

    def test_two_visible_spouses_can_flank_the_center(self):
        graph = {1: {(2, 0), (3, 0)}, 2: {(1, 0)}, 3: {(1, 0)}}
        scene = layout(
            graph, 1, 800, 600, spouses={(1, 2), (1, 3)},
            sexes={1: "male", 2: "female", 3: "female"},
        )
        self.assertEqual(sorted(scene.nodes, key=scene.nodes.get)[1], 1)
        self.assertEqual(len(scene.solid), 2)
        self.assertTrue(all(y == 0 for path in scene.solid for _, y in path))

    def test_two_ancestral_branches_follow_the_couple_despite_sibling_order(self):
        # Synthetic links for #72. A sibling constraint puts the single
        # parent on the left of the other couple in the row-local order.
        spouses = {(1, 2), (3, 4)}
        parents = {1: (3, 4), 2: (5,), 3: (6,), 5: (7,), 8: (1, 2)}
        graph = family_graph(parents, spouses, siblings=[(3, 5)])
        names = {1: ("Kwapiszewski", "Wacław"), 2: ("Krasuska", "Stefania"), 5: ("Krasuska", "Marianna")}
        options = dict(names=names, sexes={1: "male", 2: "female"}, spouses=spouses)
        for center, partner in ((1, 2), (2, 1)):
            with self.subTest(center=center):
                nav = Navigation(center)
                scene = layout(graph, center, 400, 600, **options)
                self.assertEqual(set(scene.nodes), set(graph))
                self.assertEqual(connector_intersections(scene), [])
                self.assertLess(scene.nodes[1][0], scene.nodes[2][0])
                self.assertLess(max(scene.nodes[p][0] for p in (3, 4)), scene.nodes[5][0])
                self.assertLess(scene.nodes[6][0], scene.nodes[7][0])
                for a, b in spouses:
                    self.assertEqual(abs(scene.nodes[a][0] - scene.nodes[b][0]), COLUMN_SPACING)
                for child, family in parents.items():
                    x, y = scene.nodes[child]
                    self.assertTrue(any(path[-1] == (x, y - 38) for path in scene.solid))
                    for parent in family:
                        self.assertEqual(scene.nodes[parent][1], y - ROW_SPACING)
                for y in {y for _, y in scene.nodes.values()}:
                    xs = sorted(x for x, row in scene.nodes.values() if row == y)
                    self.assertTrue(all(b - a >= COLUMN_SPACING for a, b in zip(xs, xs[1:])))

                nav.toggle_branch(partner)
                compact = layout(graph, center, 600, 400, collapsed=nav.collapsed, **options)
                self.assertEqual(set(compact.nodes), {1, 2, 8} | ({3, 4, 6} if center == 1 else {5, 7}))
                self.assertFalse(connector_intersections(compact))
                nav.toggle_branch(partner)
                self.assertEqual(scene, layout(graph, center, 1600, 900, collapsed=nav.collapsed, **options))

    def test_two_couples_of_siblings_keep_only_one_unavoidable_crossing(self):
        # Both parental families have a child in each couple. Keeping
        # both couples adjacent forces the two sibling groups to overlap.
        spouses = {(1, 2), (5, 6), (3, 7)}
        parents = {1: (3, 7), 5: (3, 7), 2: (4,), 6: (4,)}
        graph = family_graph(parents, spouses, siblings=[(3, 4)])
        scene = layout(graph, 1, 800, 600, spouses=spouses)
        self.assertEqual(set(scene.nodes), set(graph))
        self.assertEqual(len(connector_intersections(scene)), 1)
        for a, b in spouses:
            self.assertEqual(abs(scene.nodes[a][0] - scene.nodes[b][0]), COLUMN_SPACING)

    def test_overlapping_family_spans_use_the_order_that_avoids_crossings(self):
        scene = Layout(nodes={1: (0, 0), 2: (220, 0), 3: (400, ROW_SPACING), 4: (620, ROW_SPACING)})
        graph = {1: {(3, 1)}, 2: {(4, 1)}, 3: {(1, -1)}, 4: {(2, -1)}}
        route_connections(scene, graph, frozenset())
        first_bus = next(end[1] for start, end in scene.solid if start == (-24, 38))
        second_bus = next(end[1] for start, end in scene.solid if start == (196, 38))
        self.assertGreater(first_bus, second_bus)

    def test_coparents_have_separate_stems_to_the_same_children(self):
        scene = Layout(nodes={1: (0, 0), 2: (220, 0), 3: (110, ROW_SPACING)})
        graph = {1: {(3, 1)}, 2: {(3, 1)}, 3: {(1, -1), (2, -1)}}
        route_connections(scene, graph, frozenset())
        first_bus = next(end[1] for start, end in scene.solid if start == (-24, 38))
        second_bus = next(end[1] for start, end in scene.solid if start == (196, 38))
        self.assertEqual(first_bus, second_bus)
        self.assertEqual(scene.solid.count([(110, first_bus), (110, ROW_SPACING - 38)]), 1)
        self.assertTrue(all(y > 0 for path in scene.solid for _, y in path))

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

    def test_side_branches_never_displace_the_centers_line_or_other_partners(self):
        spouses = {(1, 2), (1, 50)}
        parents = {1: (3,), 2: (4,), 3: (5,), 5: (6,), 7: (1,), 8: (7,), 9: (8,)}
        parents.update(dict.fromkeys(range(10, 17), (2,)))
        parents.update(dict.fromkeys(range(17, 24), (3,)))
        parents.update(dict.fromkeys(range(24, 31), (4,)))
        parents.update(dict.fromkeys(range(31, 38), (10,)))
        graph = family_graph(parents, spouses)
        scene = layout(graph, 1, 800, 600, spouses=spouses)
        core = {1, 2, 3, 5, 6, 7, 8, 9, 50}
        self.assertTrue(core < scene.nodes.keys())
        self.assertEqual(scene.branches[1], scene.nodes.keys() - core)
        compact = layout(graph, 1, 800, 600, spouses=spouses, collapsed={1})
        self.assertEqual(set(compact.nodes), core)
        self.assertEqual(compact.collapsed, {1})

    def test_collapse_only_affects_displayed_side_cards_and_resets_on_refocus(self):
        graph = family_graph({1: (2,), 2: (3,), 4: (3,), 5: (4,), 6: (5,)})
        nav = Navigation(1)
        scene = layout(graph, 1, 800, 600)
        self.assertEqual(set(scene.nodes), {1, 2, 3})
        self.assertFalse(scene.branches)
        nav.show_family(2, {4})
        expanded = layout(graph, 1, 800, 600, revealed=nav.revealed)
        self.assertEqual(expanded.branches[1], {4})
        self.assertNotIn(4, expanded.branches)
        nav.toggle_branch(1)
        nav.inspect(4)
        self.assertEqual(nav.center, 1)
        compact = layout(graph, 1, 800, 600, revealed=nav.revealed, collapsed=nav.collapsed)
        self.assertEqual(set(compact.nodes), set(scene.nodes))
        nav.focus(4)
        self.assertFalse(nav.collapsed)
        self.assertFalse(nav.revealed)
        focused = layout(graph, nav.center, 800, 600, collapsed=nav.collapsed)
        self.assertTrue({3, 4, 5, 6} <= focused.nodes.keys())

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

    def test_ancestor_siblings_are_summarized_before_their_families_are_discovered(self):
        spouses = {(4, 5), (6, 9)}
        graph = defaultdict(set)
        for parent, child in (
            (2, 1), (3, 2), (4, 3), (5, 3), (4, 6), (5, 6), (4, 7), (6, 8),
        ):
            graph[parent].add((child, 1))
            graph[child].add((parent, -1))
        for a, b in spouses:
            graph[a].add((b, 0))
            graph[b].add((a, 0))

        scene = layout(graph, 1, 1400, 900, spouses=spouses)
        self.assertEqual(set(scene.nodes), {1, 2, 3, 4, 5})
        self.assertEqual(scene.hidden_siblings, {3: {6, 7}})
        self.assertEqual(scene.hidden_children, {4: {6, 7}, 5: {6}})
        self.assertFalse(scene.hidden)

        focused = layout(graph, 3, 1400, 900, earlier=scene.nodes, spouses=spouses)
        self.assertIn(6, focused.nodes)
        self.assertIn(7, focused.nodes)
        self.assertNotIn(3, focused.hidden_siblings)

    def test_a_sibling_on_the_other_direct_line_keeps_their_card(self):
        spouses = {(1, 2)}
        graph = defaultdict(set, {1: {(2, 0)}, 2: {(1, 0)}})
        for parent, child in ((3, 1), (4, 2), (5, 3), (5, 4), (5, 6), (6, 7)):
            graph[parent].add((child, 1))
            graph[child].add((parent, -1))

        scene = layout(graph, 1, 1400, 900, spouses=spouses)
        self.assertEqual(set(scene.nodes), {1, 2, 3, 4, 5})
        self.assertEqual(scene.hidden_siblings, {3: {6}, 4: {6}})

    def test_both_visible_siblings_and_parents_can_expand_the_same_family(self):
        graph = defaultdict(set)
        for parent, child in (
            (2, 1), (3, 10), (4, 2), (5, 2), (4, 3), (5, 3),
            (4, 6), (5, 6), (4, 7), (5, 7), (6, 8),
        ):
            graph[parent].add((child, 1))
            graph[child].add((parent, -1))
        spouses = {(4, 5), (1, 10)}
        for a, b in spouses:
            graph[a].add((b, 0))
            graph[b].add((a, 0))

        scene = layout(graph, 1, 400, 600, spouses=spouses)
        self.assertEqual(scene.hidden_siblings, {2: {6, 7}, 3: {6, 7}})
        self.assertEqual(scene.hidden_children, {4: {6, 7}, 5: {6, 7}})
        for owner in (2, 3, 4, 5):
            with self.subTest(owner=owner):
                revealed = tuple((owner, pid) for pid in (6, 7))
                expanded = layout(graph, 1, 400, 600, spouses=spouses, revealed=revealed)
                self.assertEqual(set(expanded.nodes), set(scene.nodes) | {6, 7})
                self.assertEqual(expanded.nodes[6][1], expanded.nodes[2][1])
                self.assertEqual(expanded.nodes[7][1], expanded.nodes[3][1])
                self.assertFalse(expanded.hidden_siblings)
                self.assertFalse(expanded.hidden_children)
                self.assertEqual(expanded, layout(graph, 1, 1600, 1000, spouses=spouses, revealed=revealed))

    def test_collapsing_a_spouse_branch_keeps_the_couple_and_shared_child(self):
        spouses = {(1, 2), (2, 5), (4, 7)}
        graph = defaultdict(set)
        for parent, child in ((3, 2), (3, 4), (5, 6), (2, 6), (2, 8), (1, 8)):
            graph[parent].add((child, 1))
            graph[child].add((parent, -1))
        for a, b in spouses:
            graph[a].add((b, 0))
            graph[b].add((a, 0))

        expanded = layout(graph, 1, 1400, 900, spouses=spouses)
        self.assertEqual(set(expanded.nodes), set(range(1, 9)))
        collapsed = layout(graph, 1, 1400, 900, spouses=spouses, collapsed={2})
        self.assertEqual(set(collapsed.nodes), {1, 2, 8})
        self.assertEqual(collapsed.collapsed, {2})
        self.assertEqual(collapsed.hidden_children, {2: {6}})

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

    def test_resizing_keeps_both_families_and_card_positions(self):
        graph = {
            1: {(2, 0), (3, 0), (4, -1), (5, -1)},
            2: {(1, 0), (6, -1), (7, -1)},
            3: {(1, 0)},
            4: {(1, 1)}, 5: {(1, 1)}, 6: {(2, 1)}, 7: {(2, 1)},
        }
        spouse = {(1, 2)}
        scene = layout(graph, 1, 400, 600, spouses=spouse)
        self.assertEqual(set(scene.nodes), set(graph))
        self.assertEqual(scene, layout(graph, 1, 1400, 900, spouses=spouse))

    def test_siblings_keep_distinct_style(self):
        graph = {1: {(2, 0)}, 2: {(1, 0)}}
        scene = layout(graph, 1, 800, 600)
        self.assertFalse(scene.solid)
        self.assertEqual(len(scene.siblings), 1)
