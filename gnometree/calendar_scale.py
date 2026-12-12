"""Ordinal geometry and event density for the historical calendar."""

from calendar import monthrange
from datetime import date


def period_bounds(selected, mode):
    """Inclusive civil-date bounds, including truncated weeks at the date limits."""
    if mode == "week":
        monday = selected.toordinal() - selected.weekday()
        return date.fromordinal(max(1, monday)), date.fromordinal(min(date.max.toordinal(), monday + 6))
    if mode == "month":
        return selected.replace(day=1), selected.replace(day=monthrange(selected.year, selected.month)[1])
    if mode == "year":
        return date(selected.year, 1, 1), date(selected.year, 12, 31)
    return selected, selected


def scale_bounds(selected, event_ordinals):
    first = date.fromordinal(event_ordinals[0]) if event_ordinals else selected
    last = date.fromordinal(event_ordinals[-1]) if event_ordinals else selected
    return (date(min(first.year, selected.year), 1, 1).toordinal(),
            date(max(last.year, selected.year), 12, 31).toordinal() + 1)


def date_at(fraction, bounds):
    start, stop = bounds
    return date.fromordinal(min(stop - 1, max(start, start + int(fraction * (stop - start)))))


def bin_bounds(bounds, index, count):
    """The half-open range of ordinals assigned to one histogram bin."""
    start, stop = bounds
    span = stop - start
    return tuple(start + (i * span + count - 1) // count for i in (index, index + 1))


def density(event_ordinals, bounds, count):
    start, stop = bounds
    bins = [0] * count
    for ordinal in event_ordinals:
        if start <= ordinal < stop:
            bins[(ordinal - start) * count // (stop - start)] += 1
    return tuple(bins)
