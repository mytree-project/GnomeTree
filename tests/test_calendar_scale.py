import unittest
from datetime import date

from gnometree.calendar_scale import bin_bounds, date_at, density, period_bounds, scale_bounds


class CalendarScaleTests(unittest.TestCase):
    def test_calendar_periods_at_edges_and_leap_day(self):
        day = date(2024, 2, 29)
        self.assertEqual(period_bounds(day, "day"), (day, day))
        self.assertEqual(period_bounds(day, "week"), (date(2024, 2, 26), date(2024, 3, 3)))
        self.assertEqual(period_bounds(day, "month"), (date(2024, 2, 1), day))
        self.assertEqual(period_bounds(day, "year"), (date(2024, 1, 1), date(2024, 12, 31)))
        self.assertEqual(period_bounds(date.min, "week")[0], date.min)
        self.assertEqual(period_bounds(date.max, "week")[1], date.max)

    def test_empty_archive_and_selection_outside_data(self):
        current = date(1902, 6, 12)
        bounds = scale_bounds(current, ())
        self.assertEqual(date_at(-1, bounds), date(1902, 1, 1))
        self.assertEqual(date_at(2, bounds), date(1902, 12, 31))
        self.assertEqual(density((), bounds, 12), (0,) * 12)
        earlier = date(1850, 3, 1).toordinal()
        self.assertEqual(date_at(0, scale_bounds(current, (earlier,))), date(1850, 1, 1))
        self.assertEqual(date_at(1, scale_bounds(current, (earlier,))), date(1902, 12, 31))

    def test_density_counts_clusters_on_a_very_wide_scale(self):
        events = (date.min.toordinal(), *(date(1900, 5, 1).toordinal(),) * 70, date.max.toordinal())
        bounds = scale_bounds(date.today(), events)
        self.assertEqual((date_at(0, bounds), date_at(1, bounds)), (date.min, date.max))
        bins = density(events, bounds, 160)
        self.assertEqual(sum(bins), 72)
        self.assertEqual(max(bins), 70)
        self.assertEqual((bins[0], bins[-1]), (1, 1))

    def test_histogram_bins_zoom_to_exactly_the_ordinals_they_count(self):
        bounds = 1, 15
        events = tuple(range(*bounds))
        histogram = density(events, bounds, 5)
        for index, count in enumerate(histogram):
            start, stop = bin_bounds(bounds, index, 5)
            self.assertEqual(count, stop - start)
            self.assertEqual(date_at(0, (start, stop)).toordinal(), start)
            self.assertEqual(date_at(1, (start, stop)).toordinal(), stop - 1)
