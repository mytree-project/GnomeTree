import re
from dataclasses import dataclass

from .i18n import gettext as tr


DMS = re.compile(
    r"""\s*(\d+)\s*[°,]\s*(\d+)\s*['′]\s*(\d+(?:[.,]\d+)?)\s*["″]\s*([NSEW])\s*""",
    re.IGNORECASE,
)


def parse_coordinate(text, axis):
    if not text.strip():
        return None
    dms = DMS.fullmatch(text)
    if dms:
        degrees, minutes, seconds, direction = dms.groups()
        minutes, seconds = int(minutes), float(seconds.replace(",", "."))
        if minutes >= 60 or seconds >= 60:
            raise ValueError(tr("Minuty i sekundy współrzędnych muszą być mniejsze niż 60."))
        if direction.upper() not in axis:
            raise ValueError(tr("Dla szerokości użyj N lub S, a dla długości E lub W."))
        value = int(degrees) + minutes / 60 + seconds / 3600
        return -value if direction.upper() in "SW" else value
    try:
        return float(text.replace("−", "-").replace(",", "."))
    except ValueError:
        raise ValueError(tr("""Wpisz stopnie dziesiętne lub współrzędne w formacie 59,43'8" N.""")) from None


def validate_coordinates(latitude, longitude):
    if (latitude is None) != (longitude is None):
        raise ValueError(tr("Podaj obie współrzędne lub pozostaw obie puste."))
    if latitude is not None and not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise ValueError(tr("Szerokość musi być od −90 do 90°, a długość od −180 do 180°."))


@dataclass(frozen=True)
class Place:
    name: str
    # None keeps the stored coordinates. An explicit empty pair clears them.
    coordinates: tuple[float | None, float | None] | None = None
    id: int | None = None

    def __bool__(self):
        return bool(self.name.strip() or self.coordinates)

    def resolve(self, store):
        """Called inside the transaction that saves the event."""
        name = self.name.strip()
        lat, lon = self.coordinates or (None, None)
        validate_coordinates(lat, lon)
        if lat is not None and not name:
            raise ValueError(tr("Podaj nazwę miejsca dla tych współrzędnych."))
        if not name:
            return None
        if self.id is not None:
            if self.coordinates is not None:
                store.set_place_coordinates(self.id, (lat, lon))
            return self.id
        match = store.one(
            "SELECT id FROM place WHERE casefold(name)=? AND latitude IS ? AND longitude IS ? ORDER BY id",
            (name.casefold(), lat, lon),
        )
        if match:
            return match["id"]
        return store.db.execute(
            "INSERT INTO place(name, latitude, longitude) VALUES(?,?,?)", (name, lat, lon)
        ).lastrowid
