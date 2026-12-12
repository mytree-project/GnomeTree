"""Selection and geometry for the lifespan view, independent of GTK."""

from dataclasses import dataclass, replace

from .dates import GeneDate, year_coordinate
from .tree import ANCESTORS, CARDS_PER_ROW, DESCENDANTS, INITIAL_VERTICAL_DEPTH, select_local_family


YEAR_PIXELS = 7
OPEN_END_WIDTH = 98
UNCERTAIN_WIDTH = 20
LABEL_WIDTH = 152
MORE_WIDTH = 26
BAR_HEIGHT = 24
ROW_HEIGHT = 40
LANE_GAP = 12


@dataclass(frozen=True)
class LifespanFamily:
    people: tuple[int, ...]
    hidden: dict[int, tuple[int, ...]]


def select_lifespan_family(graph, center, spouses, *, names, sexes, revealed=(), depth=INITIAL_VERTICAL_DEPTH):
    if center is None:
        return LifespanFamily((), {})
    selected = select_local_family(graph, center, spouses, names=names, sexes=sexes, depth=depth)
    people = tuple(dict.fromkeys((*selected.generation, *revealed)))
    visible = set(people)
    hidden = {}
    for person in people:
        links = graph.get(person, ())
        neighbors = {other for other, _ in links}
        for parent, direction in links:
            if direction == ANCESTORS:
                neighbors.update(child for child, step in graph.get(parent, ()) if step == DESCENDANTS)
        if missing := neighbors - visible:
            hidden[person] = tuple(sorted(missing, key=lambda pid: (names.get(pid, ()), pid))[:CARDS_PER_ROW])
    return LifespanFamily(people, hidden)


@dataclass(frozen=True)
class DateBand:
    first: float
    last: float
    before: int = 0
    after: int = 0

    def pixels(self, year_width):
        return self.first * year_width - self.before, self.last * year_width + self.after


def date_band(when):
    if when is None or when.start is None:
        return None
    first = year_coordinate(when.start.bound())
    last = year_coordinate((when.end or when.start).bound(upper=True))
    if when.kind == "before":
        return DateBand(first, first, before=OPEN_END_WIDTH)
    if when.kind == "after":
        return DateBand(last, last, after=OPEN_END_WIDTH)
    if when.kind == "about":
        return DateBand(first, last, before=UNCERTAIN_WIDTH, after=UNCERTAIN_WIDTH)
    return DateBand(first, last)


@dataclass(frozen=True)
class Lifespan:
    person: int
    birth: GeneDate | None
    death: GeneDate | None
    death_recorded: bool

    @property
    def death_mark(self):
        if self.death is not None and self.death.start is not None:
            return ""
        return "†" if self.death_recorded else "?"

    @property
    def bands(self):
        return date_band(self.birth), date_band(self.death)


@dataclass(frozen=True)
class LifespanBar:
    person: Lifespan
    left: float
    right: float
    birth_fade: float
    death_fade: float
    label_left: float
    more: bool
    row: int

    @property
    def hit_left(self):
        return min(self.left, self.label_left)

    @property
    def more_start(self):
        return max(self.right, self.label_left + LABEL_WIDTH)

    @property
    def hit_right(self):
        return self.more_start + (MORE_WIDTH if self.more else 0)

    def opacity_stops(self):
        width = self.right - self.left
        if not width:
            return ((0, 1), (1, 1))
        # When both uncertain bands overlap, transition directly between their ramps.
        if self.birth_fade + self.death_fade > width:
            peak = width / (self.birth_fade + self.death_fade)
            return ((0, 0), (self.birth_fade / (self.birth_fade + self.death_fade), peak), (1, 0))
        return (
            (0, 0 if self.birth_fade else 1),
            (self.birth_fade / width, 1),
            (1 - self.death_fade / width, 1),
            (1, 0 if self.death_fade else 1),
        )


@dataclass(frozen=True)
class LifespanLayout:
    bars: tuple[LifespanBar, ...]
    undated: tuple[Lifespan, ...]
    row_count: int
    years: tuple[float, float] | None

    @property
    def height(self):
        return (self.row_count + len(self.undated) + bool(self.undated) + 1) * ROW_HEIGHT


def layout_lifespans(people, year_width=YEAR_PIXELS, *, names=None, hidden=frozenset()):
    """Pack drawn extents, including caps, labels and expansion buttons, in chronological order."""
    names = names or {}
    candidates = []
    undated = []
    anchors = []
    for person in people:
        birth, death = person.bands
        if (birth is None and death is None) or (birth and death and birth.first > death.last):
            undated.append(person)
            continue
        for band in (birth, death):
            if band:
                anchors.extend((band.first, band.last))
        if birth is None:
            start, end = death.pixels(year_width)
            left, right = start - OPEN_END_WIDTH, end
            birth_fade, death_fade = OPEN_END_WIDTH, end - start
        elif death is None:
            start, end = birth.pixels(year_width)
            left, right = start, end + OPEN_END_WIDTH
            birth_fade, death_fade = end - start, OPEN_END_WIDTH
        else:
            left, birth_end = birth.pixels(year_width)
            death_start, right = death.pixels(year_width)
            birth_fade, death_fade = birth_end - left, right - death_start
        label_left = (left + right - LABEL_WIDTH) / 2
        more = person.person in hidden
        candidates.append(LifespanBar(person, left, right, birth_fade, death_fade, label_left, more, 0))

    def person_key(person):
        return names.get(person.person, ()), person.person

    bars = []
    ends = []
    for bar in sorted(candidates, key=lambda bar: (bar.hit_left, bar.hit_right, person_key(bar.person))):
        row = next((i for i, end in enumerate(ends) if end + LANE_GAP <= bar.hit_left), len(ends))
        if row == len(ends):
            ends.append(bar.hit_right)
        else:
            ends[row] = bar.hit_right
        bars.append(replace(bar, row=row))
    return LifespanLayout(tuple(bars), tuple(sorted(undated, key=person_key)), len(ends),
                          (min(anchors), max(anchors)) if anchors else None)
