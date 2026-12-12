"""Genealogical precision is retained through storage, display and ordering."""

from calendar import isleap, monthrange
from dataclasses import dataclass
from datetime import date, timedelta

from .i18n import gettext as tr

KINDS = {
    "unknown": "Nieznana",
    "exact": "Dokładna lub częściowa",
    "before": "Przed",
    "after": "Po",
    "about": "Około",
    "between": "Między",
}
MONTHS = {
    "exact": "styczeń luty marzec kwiecień maj czerwiec lipiec sierpień wrzesień październik listopad grudzień",
    "about": "stycznia lutego marca kwietnia maja czerwca lipca sierpnia września października listopada grudnia",
    "before": "styczniem lutym marcem kwietniem majem czerwcem lipcem sierpniem wrześniem październikiem listopadem grudniem",
    "after": "styczniu lutym marcu kwietniu maju czerwcu lipcu sierpniu wrześniu październiku listopadzie grudniu",
}


def year_coordinate(day):
    """A date's position on an axis whose labelled years are equally spaced."""
    elapsed = (day - date(day.year, 1, 1)).days
    return day.year + elapsed / (365 + isleap(day.year))


def format_numeric_date(value):
    return tr("{day:02}.{month:02}.{year:04}").format(day=value.day, month=value.month, year=value.year)


def parse_numeric_date(text):
    # The translated pattern gives the component order and separator together.
    pattern = tr("{day:02}.{month:02}.{year:04}")
    separator = pattern[pattern.index("}") + 1]
    fields = [part[1:part.index(":")] for part in pattern.split(separator)]
    return date(**dict(zip(fields, map(int, text.split(separator)), strict=True)))


@dataclass(frozen=True)
class Point:
    year: int
    month: int | None = None
    day: int | None = None

    def __post_init__(self):
        if self.day is not None and self.month is None:
            raise ValueError(tr("Podaj miesiąc, aby zapisać dzień."))
        try:
            date(
                self.year, 1 if self.month is None else self.month, 1 if self.day is None else self.day
            )
        except (ValueError, TypeError):
            raise ValueError(tr("Sprawdź rok, miesiąc i liczbę dni w miesiącu.")) from None

    def bound(self, upper=False):
        month = self.month or (12 if upper else 1)
        day = self.day or (monthrange(self.year, month)[1] if upper else 1)
        return date(self.year, month, day)

    def format(self, case):
        if not self.month:
            return str(self.year)
        month = tr(MONTHS["about" if self.day else case]).split()[self.month - 1]
        if self.day:
            return tr("{day} {month} {year}").format(day=self.day, month=month, year=self.year)
        return tr("{month} {year}").format(month=month, year=self.year)


@dataclass(frozen=True)
class GeneDate:
    kind: str = "unknown"
    start: Point | None = None
    end: Point | None = None

    def __post_init__(self):
        if (
            self.kind not in KINDS
            or (self.kind == "unknown") != (self.start is None)
            or (self.kind == "between") != (self.end is not None)
        ):
            raise ValueError(tr("Uzupełnij pola wybranego rodzaju daty."))
        if self.end and self.end.bound(True) < self.start.bound():
            raise ValueError(tr("Koniec przedziału poprzedza początek."))

    def __str__(self):
        if self.kind == "unknown":
            return ""
        if self.end:
            return tr("między {start} a {end}").format(
                start=self.start.format("before"), end=self.end.format("before"),
            )
        value = self.start.format(self.kind)
        if self.kind == "before":
            return tr("przed {date}").format(date=value)
        if self.kind == "after":
            return tr("po {date}").format(date=value)
        if self.kind == "about":
            return tr("około {date}").format(date=value)
        return value

    def sort_key(self):
        order = ["before", "about", "exact", "between", "after", "unknown"]
        return (
            self.start is None,
            self.start.bound() if self.start else date.max,
            order.index(self.kind),
        )

    def fields(self):
        def parts(p):
            return (p.year, p.month, p.day) if p else (None, None, None)

        return (self.kind, *parts(self.start), *parts(self.end))

    @classmethod
    def from_row(cls, row):
        def point(prefix):
            y, m, d = (row[prefix + key] for key in ("year", "month", "day"))
            return Point(y, m, d) if y is not None else None

        return cls(row["kind"], point(""), point("end_"))


def possible_parent_age(parent, child):
    """Whether the recorded dates allow a parent aged 15–70 at birth."""
    def bounds(value):
        if value is None or value.start is None:
            return None, None
        lower = value.start.bound()
        upper = (value.end or value.start).bound(True)
        if value.kind == "before":
            return None, lower - timedelta(days=lower > date.min)
        if value.kind == "after":
            return upper + timedelta(days=upper < date.max), None
        return lower, upper

    def age(older, younger):
        return younger.year - older.year - (
            (younger.month, younger.day) < (older.month, older.day)
        )

    parent_first, parent_last = bounds(parent)
    child_first, child_last = bounds(child)
    too_young = parent_first and child_last and age(parent_first, child_last) < 15
    too_old = parent_last and child_first and age(parent_last, child_first) > 70
    return not (too_young or too_old)
