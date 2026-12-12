"""Time geometry for the ancestor rosette, independent of GTK and persistence."""

from calendar import isleap
from dataclasses import dataclass
from datetime import date
from functools import cache
from math import atan2, ceil, hypot, tau

from .tree import (
    INITIAL_ROSETTE_DEPTH, ROSETTE_CENTER_RADIUS, ROSETTE_START_ANGLE, RosetteSector,
    ancestor_parent_slots, layout_ancestor_rosette,
)

YEAR_WIDTH = 5
UNDATED_GENERATION = 27
MISSING_TAIL = 7 * YEAR_WIDTH


def point_year(point):
    day = (point.bound() - date(point.year, 1, 1)).days
    return point.year + day / (365 + isleap(point.year))


def birth_boundary(when):
    if when is None or when.start is None:
        return None, 4
    first = point_year(when.start)
    if when.kind == "between":
        last = point_year(when.end)
        return (first + last) / 2, max(1, (last - first) / 2)
    if when.kind in ("before", "after"):
        return first, 5
    if when.kind == "about":
        return first, 3
    # Position an exact or partial date at the start of its recorded precision.
    return first, 0


@dataclass(frozen=True)
class ChronologicalSector:
    slot: RosetteSector
    inner: float
    outer: float
    inner_fade: float
    outer_fade: float
    missing_parents: tuple[bool, bool]


@dataclass(frozen=True)
class ChronologicalRosette:
    center: int | None
    rings: tuple[tuple[ChronologicalSector, ...], ...] = ()
    can_expand: bool = False
    origin: float | None = None
    center_uncertain: bool = False
    missing_center_parents: tuple[bool, bool] = (False, False)

    @property
    def radius(self):
        return max(
            (sector.outer + max(sector.outer_fade, MISSING_TAIL if any(sector.missing_parents) else 0)
             for ring in self.rings for sector in ring),
            default=ROSETTE_CENTER_RADIUS + (MISSING_TAIL if any(self.missing_center_parents) else 0),
        )

    def decades(self, step=10):
        if self.origin is None:
            return
        oldest = min((self.origin - (sector.outer - ROSETTE_CENTER_RADIUS) / YEAR_WIDTH
                      for ring in self.rings for sector in ring), default=self.origin)
        latest = int(min(9999, self.origin)) // step * step
        for year in range(latest, max(1, ceil(oldest)) - 1, -step):
            yield year, ROSETTE_CENTER_RADIUS + (self.origin - year) * YEAR_WIDTH

    def person_at(self, x, y, *, gutter=0):
        distance = hypot(x, y)
        if distance < ROSETTE_CENTER_RADIUS:
            return self.center
        if abs(y) < gutter:
            return None
        turn = ((atan2(y, x) - ROSETTE_START_ANGLE) % tau) / tau
        for ring in self.rings:
            for sector in ring:
                if sector.inner <= distance < sector.outer and sector.slot.start <= turn < sector.slot.end:
                    return sector.slot.person
        return None


def layout_chronological_rosette(parent_roles, center, births, depth=INITIAL_ROSETTE_DEPTH):
    @cache
    def roles(person):
        return parent_roles(person)

    standard = layout_ancestor_rosette(roles, center, depth)
    if center is None:
        return ChronologicalRosette(None)

    @cache
    def boundary(person):
        return birth_boundary(births.get(person))

    # When the center is undated, dated ancestors still anchor the calendar scale.
    # Otherwise use only relative distances and omit calendar years altogether.
    origin, center_fade = boundary(center)
    has_calendar = origin is not None
    if not has_calendar:
        anchors = [
            year + generation * UNDATED_GENERATION
            for generation, ring in enumerate(standard.rings, 1) for slot in ring
            if slot.person is not None and (year := boundary(slot.person)[0]) is not None
        ]
        has_calendar = bool(anchors)
        origin = max(anchors, default=0)

    def radius(year):
        return ROSETTE_CENTER_RADIUS + (origin - year) * YEAR_WIDTH

    # Limit the look-ahead to the visible slots of this occurrence of the person.
    def earlier_anchors(generation, index, before):
        for level in range(generation + 1, len(standard.rings)):
            distance = level - generation
            start = index << distance
            for slot in standard.rings[level][start:start + (1 << distance)]:
                if slot.person is not None:
                    year, _ = boundary(slot.person)
                    if year is not None and year < before:
                        yield (before - year) / (distance + 1)

    rings = []
    children = {0: (origin, center_fade * YEAR_WIDTH)}
    for generation, ring in enumerate(standard.rings):
        sectors = []
        parents = {}
        for index, slot in enumerate(ring):
            if slot.person is None:
                continue
            child_year, child_fade = children[index // 2]
            year, uncertainty = boundary(slot.person)
            if year is None or year >= child_year:
                # A missing or contradictory date is an uncertain graphical placement.
                gap = min(earlier_anchors(generation, index, child_year), default=UNDATED_GENERATION)
                year = child_year - min(gap, UNDATED_GENERATION)
                uncertainty = 4
            inner, outer = radius(child_year), radius(year)
            fade = min(uncertainty * YEAR_WIDTH, (outer - inner) / 3)
            parents[index] = year, fade
            sectors.append(ChronologicalSector(
                slot, inner, outer, min(child_fade, (outer - inner) / 3), fade,
                tuple(parent is None for parent in ancestor_parent_slots(roles(slot.person))),
            ))
        children = parents
        rings.append(tuple(sectors))

    missing = tuple(parent is None for parent in ancestor_parent_slots(roles(center))) if rings else (False, False)
    return ChronologicalRosette(center, tuple(rings), standard.can_expand,
                                origin if has_calendar else None, center_fade > 0, missing)
