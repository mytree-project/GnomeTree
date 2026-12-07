from ..places import Place
from .gtk import Gtk
from .widgets import box, button, clear, entry, label


class PlaceInput(Gtk.Entry):
    def __init__(self, parent, store, caption, event=None):
        super().__init__(text=event["place"] if event else "")
        self.store = store
        self.place_id = event["place_id"] if event else None
        self.original = (event["latitude"], event["longitude"]) if event else (None, None)
        parent.append(label(caption, "caption-heading"))
        parent.append(self)
        self.suggestions = box(spacing=1)
        parent.append(self.suggestions)
        self.expander = Gtk.Expander(label="Współrzędne geograficzne")
        fields = box()
        self.expander.set_child(fields)
        self.latitude = entry(fields, "Szerokość geograficzna (−90 do 90°)")
        self.longitude = entry(fields, "Długość geograficzna (−180 do 180°)")
        self.shared_hint = label("Zmiana współrzędnych dotyczy wszystkich wydarzeń w tym miejscu.", "dim-label", True)
        fields.append(self.shared_hint)
        parent.append(self.expander)
        self.fill_coordinates()
        self.connect("changed", self.name_changed)

    def fill_coordinates(self):
        for field, value in zip((self.latitude, self.longitude), self.original):
            field.set_text("" if value is None else str(value))
        self.shared_hint.set_visible(self.place_id is not None)

    def name_changed(self, *_):
        if self.place_id is not None:
            self.place_id = None
            self.original = (None, None)
            self.fill_coordinates()
        clear(self.suggestions)
        query = self.get_text().strip()
        if query:
            for row in self.store.suggest_places(query):
                coords = "bez współrzędnych" if row["latitude"] is None else f'{row["latitude"]}°, {row["longitude"]}°'
                item = button(f'{row["name"]} · {coords}', lambda r=row: self.select(r), "flat")
                item.get_child().set_xalign(0)
                self.suggestions.append(item)

    def select(self, row):
        self.set_text(row["name"])
        clear(self.suggestions)
        self.place_id = row["id"]
        self.original = (row["latitude"], row["longitude"])
        self.fill_coordinates()

    def value(self):
        try:
            coordinates = tuple(
                float(raw.replace(",", ".")) if raw else None
                for raw in (self.latitude.get_text().strip(), self.longitude.get_text().strip())
            )
        except ValueError:
            raise ValueError("Wpisz współrzędne jako liczby w stopniach dziesiętnych.") from None
        return Place(self.get_text(), None if coordinates == self.original else coordinates, self.place_id)
