"""Selection and geometry for the lifespan view, independent of GTK."""

from dataclasses import dataclass, replace
from datetime import date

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
    evidence: tuple[float, ...] = ()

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
    row_count: int
    years: tuple[float, float] | None

    @property
    def height(self):
        return (self.row_count + 1) * ROW_HEIGHT


def selection_lines(chart, selected, graph, year_width):
    """Return date guides and direct parent/child connectors on the same axis as the bars."""
    bars = {bar.person.person: bar for bar in chart.bars}
    current = bars.get(selected)
    if current is None:
        return (), ()

    def date_x(when):
        if when and when.kind == "exact" and when.start.day is not None:
            return year_coordinate(when.start.bound()) * year_width
        return None

    birth_x = date_x(current.person.birth)
    guides = tuple(dict.fromkeys(x for x in (birth_x, date_x(current.person.death)) if x is not None))
    connectors = []
    for relative, direction in sorted(graph.get(selected, ())):
        if direction not in (ANCESTORS, DESCENDANTS) or relative not in bars:
            continue
        other = bars[relative]
        x = birth_x if direction == ANCESTORS else date_x(other.person.birth)
        if x is not None and current.left <= x <= current.right and other.left <= x <= other.right:
            start_offset = 0
            if direction == DESCENDANTS:
                start_offset = BAR_HEIGHT / 2 if other.row > current.row else -BAR_HEIGHT / 2
            connectors.append((x, current.row, other.row, start_offset))
    return guides, tuple(connectors)


def layout_lifespans(people, year_width=YEAR_PIXELS, *, names=None, hidden=frozenset(), today=None):
    """Pack drawn extents, including caps, labels and expansion buttons, in chronological order."""
    names = names or {}
    candidates = []
    anchors = []
    current_year = year_coordinate(today or date.today())
    today_x = current_year * year_width
    for person in people:
        birth, death = person.bands
        evidence = [
            year for year in person.evidence if year <= current_year
            and (not birth or birth.first != birth.last or birth.before or birth.after or year >= birth.first)
            and (not death or death.first != death.last or death.before or death.after or year <= death.last)
        ]
        if not (birth or death or evidence):
            continue
        if birth and death and birth.first > death.last:
            if birth == DateBand(birth.first, birth.first) and death == DateBand(death.last, death.last):
                continue

        proof_start = min(evidence, default=float("inf")) * year_width
        proof_end = max(evidence, default=float("-inf")) * year_width
        if birth:
            left, solid_start = birth.pixels(year_width)
            if solid_start > left:
                left = min(left, proof_start - UNCERTAIN_WIDTH)
                solid_start = min(solid_start, proof_start)
        else:
            solid_start = min(proof_start, death.pixels(year_width)[0] if death else float("inf"))
            left = solid_start - OPEN_END_WIDTH

        if death:
            solid_end, right = death.pixels(year_width)
            if right > solid_end:
                right = max(right, proof_end + UNCERTAIN_WIDTH)
                solid_end = max(solid_end, proof_end)
        elif person.death_recorded:
            solid_end = max(proof_end, solid_start)
            right = solid_end + OPEN_END_WIDTH
        else:
            right = today_x
            solid_end = max(today_x - OPEN_END_WIDTH, proof_end)
        if right < left:
            continue
        birth_fade = max(0, min(right, solid_start) - left)
        death_fade = max(0, right - max(left, solid_end))
        anchors.extend(year for band in (birth, death) if band for year in (band.first, band.last))
        anchors.extend(evidence)
        if not person.death_recorded:
            anchors.append(current_year)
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
    return LifespanLayout(tuple(bars), len(ends),
                          (min(anchors), max(anchors)) if anchors else None)
