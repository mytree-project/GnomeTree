from dataclasses import dataclass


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
        if (lat is None) != (lon is None):
            raise ValueError("Podaj obie współrzędne lub pozostaw obie puste.")
        if lat is not None:
            if not name:
                raise ValueError("Podaj nazwę miejsca dla tych współrzędnych.")
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError("Szerokość musi być od −90 do 90°, a długość od −180 do 180°.")
        if not name:
            return None
        if self.id is not None:
            if self.coordinates is not None:
                store.db.execute("UPDATE place SET latitude=?, longitude=? WHERE id=?", (lat, lon, self.id))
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
