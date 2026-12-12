import unittest
from datetime import date
from itertools import pairwise

from gnometree.dates import GeneDate, Point, year_coordinate
from gnometree.lifespan import BAR_HEIGHT, OPEN_END_WIDTH, YEAR_PIXELS, Lifespan, date_band, layout_lifespans, select_lifespan_family, selection_lines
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
            chart = layout_lifespans(people, zoom, today=date(2026, 12, 12))
            bars = {bar.person.person: bar for bar in chart.bars}
            self.assertEqual(bars[1].right - bars[1].left, OPEN_END_WIDTH)
            self.assertEqual(bars[2].death_fade, OPEN_END_WIDTH)
            self.assertEqual(bars[3].birth_fade, OPEN_END_WIDTH)
            self.assertEqual(bars[3].right, 1920 * zoom)
            today = year_coordinate(date(2026, 12, 12))
            self.assertEqual(bars[2].right, today * zoom)
            self.assertEqual(chart.years, (1900, today))
            self.assertEqual(set(bars), {1, 2, 3})

    def test_dated_events_define_a_solid_interval_even_with_uncertain_vitals(self):
        birth = GeneDate("about", Point(1880))
        death = GeneDate("between", Point(1930), Point(1940))
        people = [
            Lifespan(1, None, GeneDate(), True, (1900, 1935)),
            Lifespan(2, birth, death, True, (1880, 1935)),
        ]
        bars = {bar.person.person: bar for bar in layout_lifespans(people).bars}
        for pid, first in ((1, 1900), (2, 1880)):
            bar = bars[pid]
            self.assertEqual(bar.left + bar.birth_fade, first * YEAR_PIXELS)
            self.assertEqual(bar.right - bar.death_fade, 1935 * YEAR_PIXELS)
            self.assertGreater(bar.birth_fade, 0)
            self.assertGreater(bar.death_fade, 0)

    def test_selected_person_guides_and_connections_use_the_childs_exact_birth(self):
        people = [
            Lifespan(1, exact(1900), exact(1970), True),
            Lifespan(2, exact(1930), exact(2000), True),
            Lifespan(3, exact(1960), None, False),
            Lifespan(4, GeneDate("exact", Point(1962)), None, False),
            Lifespan(5, exact(1933), None, False),
        ]
        chart = layout_lifespans(people, today=date(2026, 12, 12))
        rows = {bar.person.person: bar.row for bar in chart.bars}
        graph = {2: {(1, -1), (3, 1), (4, 1), (5, 0), (6, 1)}}
        self.assertEqual(selection_lines(chart, None, graph, YEAR_PIXELS), ((), ()))
        self.assertEqual(selection_lines(chart, 2, graph, YEAR_PIXELS), (
            (1930 * YEAR_PIXELS, 2000 * YEAR_PIXELS),
            ((1930 * YEAR_PIXELS, rows[2], rows[1], 0),
             (1960 * YEAR_PIXELS, rows[2], rows[3], BAR_HEIGHT / 2 if rows[3] > rows[2] else -BAR_HEIGHT / 2)),
        ))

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
