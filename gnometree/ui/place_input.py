from ..i18n import gettext as tr
from ..places import Place, parse_coordinate, validate_coordinates
from .gtk import Gtk
from .map_picker import MapPicker
from .widgets import box, button, clear, entry, label


class PlaceInput(Gtk.Entry):
    def __init__(self, parent, win, caption, event=None):
        super().__init__(text=event["place"] if event else "")
        self.win = win
        self.store = win.store
        self.place_id = event["place_id"] if event else None
        self.original = (event["latitude"], event["longitude"]) if event else (None, None)
        parent.append(label(caption, "caption-heading"))
        parent.append(self)
        self.suggestions = box(spacing=1)
        parent.append(self.suggestions)
        parent.append(button(tr("Wybierz na mapie"), self.pick_on_map, "flat"))
        self.expander = Gtk.Expander(label=tr("Współrzędne geograficzne"))
        fields = box()
        self.expander.set_child(fields)
        self.latitude = entry(fields, tr("Szerokość geograficzna (−90 do 90°)"))
        self.longitude = entry(fields, tr("Długość geograficzna (−180 do 180°)"))
        self.shared_hint = label(tr("Zmiana współrzędnych dotyczy wszystkich wydarzeń w tym miejscu."), "dim-label", True)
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
                coords = tr("bez współrzędnych") if row["latitude"] is None else f'{row["latitude"]}°, {row["longitude"]}°'
                item = button(f'{row["name"]} · {coords}', lambda r=row: self.select(r), "flat")
                item.get_child().set_xalign(0)
                self.suggestions.append(item)

    def select(self, row):
        self.set_text(row["name"])
        clear(self.suggestions)
        self.place_id = row["id"]
        self.original = (row["latitude"], row["longitude"])
        self.fill_coordinates()

    def coordinates(self):
        coordinates = (
            parse_coordinate(self.latitude.get_text(), "NS"),
            parse_coordinate(self.longitude.get_text(), "EW"),
        )
        validate_coordinates(*coordinates)
        return coordinates

    def pick_on_map(self):
        try:
            latitude, longitude = self.coordinates()
            initial = (latitude, longitude) if latitude is not None else None
        except ValueError:
            initial = None

        def picked(coordinates):
            for field, value in zip((self.latitude, self.longitude), coordinates):
                field.set_text(str(value))
            self.expander.set_expanded(True)

        MapPicker(
            self.win, tr("Wybierz położenie miejsca"), initial, picked, shared=self.place_id is not None
        ).open()

    def value(self):
        coordinates = self.coordinates()
        return Place(self.get_text(), None if coordinates == self.original else coordinates, self.place_id)
