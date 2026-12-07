from collections import defaultdict
from itertools import product
from math import floor, log2

from ..dates import GeneDate
from ..family import TYPES
from .details import person_link
from .gtk import Gtk
from .map_picker import MapPicker, Shumate, street_map
from .widgets import box, button, confirm, label, scroll

FILTERS = {
    "birth": "Narodziny", "baptism": "Chrzty", "marriage": "Małżeństwa",
    "death": "Zgony", "custom": "Inne",
}


def clusters(events, source, zoom):
    """Group events within one marker width, including across the date line."""
    radius = 44
    world = source.get_tile_size() * 2 ** zoom
    cells = defaultdict(list)
    groups = []
    for event in events:
        x = source.get_x(zoom, event["longitude"])
        y = source.get_y(zoom, event["latitude"])
        cy = floor(y / radius)
        group = None
        for px in (x, x - world, x + world):
            cx = floor(px / radius)
            for dx, dy in product((-1, 0, 1), repeat=2):
                neighbors = cells.get((cx + dx, cy + dy), ())
                group = next((members for ax, ay, members in neighbors
                              if (px - ax) ** 2 + (y - ay) ** 2 <= radius ** 2), None)
                if group is not None:
                    break
            if group is not None:
                break
        if group is None:
            group = []
            cells[floor(x / radius), cy].append((x, y, group))
            groups.append(group)
        group.append(event)
    return groups


class EventMap(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.win = win
        self.events = []
        self.positioned = False
        bar = box(False, 8, 12)
        title = label("Mapa wydarzeń", "title-2")
        title.set_hexpand(True)
        bar.append(title)
        filters = box(margin=8)
        self.filters = {}
        for kind, caption in FILTERS.items():
            check = Gtk.CheckButton(label=caption, active=True)
            self.filters[kind] = check
            check.connect("toggled", lambda *_: self.render())
            filters.append(check)
        menu = Gtk.MenuButton(label="Rodzaje wydarzeń", popover=Gtk.Popover(child=filters))
        bar.append(menu)
        bar.append(button("Dopasuj do wydarzeń", self.fit, "flat", "zoom-fit-best-symbolic"))
        self.append(bar)
        self.notice = label("", "dim-label", True)
        self.notice.set_halign(Gtk.Align.CENTER)
        self.append(self.notice)
        self.map = None

    def build_map(self):
        self.map = street_map()
        self.source = self.map.get_map_source()
        self.viewport = self.map.get_viewport()
        self.layer = Shumate.MarkerLayer.new(self.viewport)
        self.map.add_overlay_layer(self.layer)
        self.cluster_zoom = None
        self.viewport.connect("notify::zoom-level", self.zoom_changed)
        self.append(self.map)
        # Map loading status is available starting with libshumate 1.4.
        if hasattr(self.map, "get_base_map_layer"):
            status = label("Nie udało się wczytać podkładu OpenStreetMap.", "dim-label")
            status.set_visible(False)
            status.set_halign(Gtk.Align.CENTER)
            self.append(status)
            base = self.map.get_base_map_layer()
            base.connect("tile-error", lambda *_: status.set_visible(True))
            base.connect("map-loaded", lambda _, failed: status.set_visible(failed))

    def refresh(self):
        if self.map is None:
            self.build_map()
        self.events = self.win.store.mapped_events()
        if self.events and not self.positioned:
            self.fit()
        self.render()

    def visible_events(self):
        return [event for event in self.events if self.filters[event["type"]].get_active()]

    def fit(self):
        events = self.visible_events()
        if not events:
            return
        # Find the shortest longitude interval on the circular world map.
        size = self.source.get_tile_size()
        xs = sorted(self.source.get_x(0, e["longitude"]) for e in events)
        gaps = [(b - a, b % size) for a, b in zip(xs, xs[1:] + [xs[0] + size])]
        gap, start = max(gaps)
        width = size - gap
        ys = [self.source.get_y(0, e["latitude"]) for e in events]
        top, bottom = min(ys), max(ys)
        w = max(120, (self.get_width() or self.win.stack.get_width()) - 100)
        h = max(100, (self.map.get_height() or self.win.stack.get_height()) - 130)
        zoom = min(13, log2(w / max(0.001, width)), log2(h / max(0.001, bottom - top)))
        self.viewport.set_zoom_level(max(self.viewport.get_min_zoom_level(), zoom))
        self.viewport.set_location(
            self.source.get_latitude(0, (top + bottom) / 2),
            self.source.get_longitude(0, (start + width / 2) % size),
        )
        self.positioned = True

    def focus(self, event):
        self.filters[event["type"]].set_active(True)
        self.viewport.set_zoom_level(14)
        self.viewport.set_location(event["latitude"], event["longitude"])
        self.positioned = True

    def zoom_changed(self, *_):
        if round(self.viewport.get_zoom_level() * 2) / 2 != self.cluster_zoom:
            self.render()

    def render(self):
        if self.map is None:
            return
        self.layer.remove_all()
        events = self.visible_events()
        if not events:
            self.notice.set_label(
                "Brak wydarzeń dla wybranych rodzajów." if self.events else
                "Dodaj współrzędne miejsca w formularzu wydarzenia, aby zobaczyć je na mapie."
            )
        self.notice.set_visible(not events)
        self.cluster_zoom = round(self.viewport.get_zoom_level() * 2) / 2
        for group in clusters(events, self.source, self.cluster_zoom):
            first = group[0]
            many = len(group) > 1
            pin = Gtk.MenuButton(has_frame=False)
            pin.add_css_class("map-pin")
            pin.add_css_class("group" if many else first["type"])
            pin.set_child(Gtk.Label(label=str(len(group))) if many else Gtk.Image(icon_name="mark-location-symbolic"))
            caption = f"Wydarzenia: {len(group)}" if many else first["title"] or TYPES[first["type"]]
            pin.set_tooltip_text(caption)
            pin.update_property([Gtk.AccessibleProperty.LABEL], [caption])
            pin.set_create_popup_func(lambda b, *_, g=group: self.open_popup(b, g))
            marker = Shumate.Marker()
            marker.set_child(pin)
            marker.set_location(first["latitude"], first["longitude"])
            self.layer.add_marker(marker)

    def update_place(self, event, coordinates):
        self.win.store.set_place_coordinates(event["place_id"], coordinates)
        self.win.changed()
        if coordinates[0] is not None:
            self.viewport.set_location(*coordinates)

    def move_place(self, event):
        MapPicker(
            self.win, f'Zmień położenie · {event["place"]}',
            (event["latitude"], event["longitude"]),
            lambda coordinates: self.update_place(event, coordinates),
            shared=True,
        ).open()

    def remove_point(self, event):
        confirm(
            self.win, "Usunąć punkt z mapy?",
            f'Współrzędne miejsca „{event["place"]}” zostaną usunięte ze wszystkich powiązanych wydarzeń. '
            "Nazwa miejsca pozostanie w archiwum.",
            "Usuń punkt",
            lambda: self.update_place(event, (None, None)),
        )

    def open_popup(self, pin, group):
        popup = Gtk.Popover()
        pin.set_popover(popup)
        popup.connect("closed", lambda *_: pin.set_popover(None))

        def content(body):
            pane = scroll(body)
            pane.set_min_content_width(230)
            pane.set_max_content_height(290)
            pane.set_propagate_natural_height(True)
            popup.set_child(pane)

        def show_event(event):
            body = box(margin=8)
            if len(group) > 1:
                body.append(button("Wróć do listy", show_group, "flat"))
            body.append(label(event["title"] or TYPES[event["type"]], "heading", True))
            body.append(label(str(GeneDate.from_row(event)) or "Data nieznana", wrap=True))
            body.append(label(event["place"], wrap=True))
            if event["description"]:
                body.append(label(event["description"], wrap=True))
            for pid in self.win.store.participants(event["id"]):
                body.append(person_link(self.win, pid, open_person))
            body.append(button("Zmień położenie", lambda: place_action(self.move_place, event), "flat"))
            body.append(button("Usuń punkt", lambda: place_action(self.remove_point, event), "flat"))
            content(body)

        def place_action(action, event):
            pin.popdown()
            action(event)

        def open_person(pid):
            pin.popdown()
            self.win.inspect(pid)

        def show_group():
            body = box(margin=8)
            body.append(label(f"Wydarzenia ({len(group)})", "heading"))
            for event in group:
                caption = self.win.event_caption(event["id"])
                item = button(caption, lambda e=event: show_event(e), "flat")
                item.get_child().set_wrap(True)
                item.get_child().set_xalign(0)
                body.append(item)
            content(body)

        if len(group) > 1:
            show_group()
        else:
            show_event(group[0])
