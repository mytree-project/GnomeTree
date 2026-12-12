import unittest
from itertools import pairwise

from gnometree.dates import GeneDate, Point, year_coordinate
from gnometree.lifespan import OPEN_END_WIDTH, YEAR_PIXELS, Lifespan, date_band, layout_lifespans, select_lifespan_family
from gnometree.tree import CARDS_PER_ROW, layout


def exact(year, month=1, day=1):
    return GeneDate("exact", Point(year, month, day))


class LifespanTests(unittest.TestCase):
    def test_exact_intervals_use_one_scale_and_are_packed_without_overlaps(self):
        people = [
            Lifespan(1, exact(1900), exact(1970), True),
            Lifespan(2, exact(1910), exact(1980), True),
            Lifespan(3, exact(2020), exact(2040), True),
            Lifespan(4, exact(2020), exact(2020), True),
        ]
        chart = layout_lifespans(people, hidden={1})
        self.assertEqual(chart, layout_lifespans(reversed(people), hidden={1}))
        bars = {bar.person.person: bar for bar in chart.bars}
        self.assertEqual((bars[1].left, bars[1].right), (1900 * YEAR_PIXELS, 1970 * YEAR_PIXELS))
        self.assertEqual(bars[4].left, bars[4].right)
        self.assertNotEqual(bars[1].row, bars[2].row)
        self.assertEqual(chart.row_count, 2)
        for row in range(chart.row_count):
            for left, right in pairwise(bar for bar in chart.bars if bar.row == row):
                self.assertLess(left.hit_right, right.hit_left)

    def test_open_ends_are_screen_fades_and_distinguish_death_evidence(self):
        people = [
            Lifespan(1, exact(1900), GeneDate(), True),
            Lifespan(2, exact(1900), None, False),
            Lifespan(3, None, exact(1920), True),
            Lifespan(4, None, None, False),
            Lifespan(5, exact(1970), exact(1900), True),
        ]
        for zoom in (2, 14):
            chart = layout_lifespans(people, zoom)
            bars = {bar.person.person: bar for bar in chart.bars}
            self.assertEqual(bars[1].right - bars[1].left, OPEN_END_WIDTH)
            self.assertEqual(bars[2].death_fade, OPEN_END_WIDTH)
            self.assertEqual(bars[3].birth_fade, OPEN_END_WIDTH)
            self.assertEqual(bars[3].right, 1920 * zoom)
            self.assertEqual(chart.years, (1900, 1920))
            self.assertEqual([person.person for person in chart.undated], [4, 5])
        self.assertEqual([person.death_mark for person in people], ["†", "?", "", "?", ""])

    def test_partial_approximate_and_bounded_dates_produce_soft_edges(self):
        partial = date_band(GeneDate("exact", Point(1900, 5)))
        self.assertEqual(partial.first, year_coordinate(Point(1900, 5, 1).bound()))
        self.assertEqual(partial.last, year_coordinate(Point(1900, 5, 31).bound()))
        for kind, before, after in (("before", True, False), ("after", False, True), ("about", True, True)):
            band = date_band(GeneDate(kind, Point(1900)))
            self.assertEqual((bool(band.before), bool(band.after)), (before, after))
        between = GeneDate("between", Point(1900), Point(1910))
        bar, = layout_lifespans([Lifespan(1, between, GeneDate("about", Point(1905)), True)]).bars
        stops = bar.opacity_stops()
        self.assertEqual((stops[0], stops[-1]), ((0, 0), (1, 0)))
        self.assertTrue(any(0 < alpha < 1 for _, alpha in stops))

    def test_family_selection_uses_classic_fragment_then_keeps_revealed_members(self):
        children = tuple(range(2, 22))
        graph = {1: {(child, 1) for child in children}, **{child: {(1, -1)} for child in children}}
        names = {pid: (f"{pid:02}", "") for pid in graph}
        options = dict(names=names, sexes={})
        selected = select_lifespan_family(graph, 1, frozenset(), **options)
        self.assertEqual(set(selected.people), set(layout(graph, 1, 1000, 600, **options).nodes))
        self.assertEqual(len(selected.hidden[1]), CARDS_PER_ROW)
        revealed = selected.hidden[1]
        expanded = select_lifespan_family(graph, 1, frozenset(), revealed=revealed, **options)
        self.assertEqual(set(expanded.people), set(selected.people) | set(revealed))
        self.assertTrue(set(revealed).isdisjoint(expanded.hidden[1]))
        self.assertNotIn(999, expanded.people)
