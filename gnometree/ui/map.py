from collections import defaultdict
from itertools import product
from math import floor, log2

from ..dates import GeneDate
from ..family import TYPES
from ..i18n import gettext as tr
from ..places import Place
from .details import person_link
from .gtk import Adw, Gdk, Gtk, Pango
from .map_picker import MapPicker, Shumate, street_map
from .widgets import Dialog, box, button, confirm, entry, label, scroll

FILTERS = {
    "birth": "Narodziny", "baptism": "Chrzty", "marriage": "Małżeństwa",
    "death": "Zgony", "custom": "Inne",
}


def clusters(points, source, zoom):
    """Group points within one marker width, including across the date line."""
    radius = 44
    world = source.get_tile_size() * 2 ** zoom
    cells = defaultdict(list)
    groups = []
    for point in points:
        x = source.get_x(zoom, point["longitude"])
        y = source.get_y(zoom, point["latitude"])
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
        group.append(point)
    return groups


class EventMap(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.win = win
        self.events = []
        self.empty_places = []
        self.positioned = False
        bar = box(False, 8, 12)
        title = label(tr("Mapa wydarzeń"), "title-2")
        title.set_ellipsize(Pango.EllipsizeMode.END)
        bar.append(title)
        self.search = Gtk.SearchEntry(placeholder_text=tr("Szukaj miejsca…"), hexpand=True)
        self.search.connect("search-changed", self.refresh_search)
        self.search.connect("activate", self.activate_search)
        bar.append(self.search)
        filters = box(margin=8)
        self.filters = {}
        for kind, caption in FILTERS.items():
            check = Gtk.CheckButton(label=tr(caption), active=True)
            self.filters[kind] = check
            check.connect("toggled", lambda *_: self.render())
            filters.append(check)
        menu = Gtk.MenuButton(label=tr("Rodzaje wydarzeń"), popover=Gtk.Popover(child=filters))
        bar.append(menu)
        bar.append(button(tr("Dopasuj mapę"), self.fit, "flat", "zoom-fit-best-symbolic"))
        self.append(bar)
        self.search_results = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.search_results.add_css_class("boxed-list")
        self.search_results.connect("row-activated", self.select_search_result)
        self.search_results.set_placeholder(label(tr("Brak pasujących miejsc na mapie"), "dim-label"))
        self.search_panel = scroll(self.search_results)
        self.search_panel.set_vexpand(False)
        self.search_panel.set_propagate_natural_height(True)
        self.search_panel.set_max_content_height(220)
        self.search_panel.set_margin_start(12)
        self.search_panel.set_margin_end(12)
        self.search_panel.set_margin_bottom(8)
        self.search_panel.set_visible(False)
        self.append(self.search_panel)
        self.notice = label("", "dim-label", True)
        self.notice.set_halign(Gtk.Align.CENTER)
        self.append(self.notice)
        self.map = None

    def refresh_search(self, *_):
        query = self.search.get_text().strip()
        while (row := self.search_results.get_row_at_index(0)) is not None:
            self.search_results.remove(row)
        self.search_panel.set_visible(bool(query))
        if not query:
            return
        for place in self.win.store.suggest_places(query, mapped_only=True):
            row = Adw.ActionRow(activatable=True, use_markup=False)
            row.set_title(place["name"])
            row.set_subtitle(f'{place["latitude"]}°, {place["longitude"]}°')
            row.place = place
            self.search_results.append(row)

    def activate_search(self, *_):
        self.refresh_search()
        first = self.search_results.get_row_at_index(0)
        if first is None:
            return
        if self.search_results.get_row_at_index(1) is None:
            self.select_search_result(self.search_results, first)
        else:
            first.grab_focus()

    def select_search_result(self, _results, row):
        self.focus_place(row.place)
        self.search.set_text("")
        self.refresh_search()
        self.search.grab_focus()

    def focus_place(self, place):
        events = [event for event in self.events if event["place_id"] == place["id"]]
        if events and not any(self.filters[event["type"]].get_active() for event in events):
            self.focus(events[0])
        else:
            self.center_on(place)

    def build_map(self):
        self.map = street_map()
        self.source = self.map.get_map_source()
        surface = self.map.get_map()
        context_click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        context_click.connect("released", self.open_context_menu, surface)
        surface.add_controller(context_click)
        self.viewport = self.map.get_viewport()
        self.layer = Shumate.MarkerLayer.new(self.viewport)
        self.map.add_overlay_layer(self.layer)
        self.cluster_zoom = None
        self.viewport.connect("notify::zoom-level", self.zoom_changed)
        self.append(self.map)
        # Map loading status is available starting with libshumate 1.4.
        if hasattr(self.map, "get_base_map_layer"):
            status = label(tr("Nie udało się wczytać podkładu OpenStreetMap."), "dim-label")
            status.set_visible(False)
            status.set_halign(Gtk.Align.CENTER)
            self.append(status)
            base = self.map.get_base_map_layer()
            base.connect("tile-error", lambda *_: status.set_visible(True))
            base.connect("map-loaded", lambda _, failed: status.set_visible(failed))

    def open_context_menu(self, gesture, _count, x, y, surface):
        coordinates = self.viewport.widget_coords_to_location(surface, x, y)
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        menu = Gtk.Popover()
        menu.set_parent(surface)
        rect = Gdk.Rectangle()
        rect.x, rect.y = int(x), int(y)
        rect.width = rect.height = 1
        menu.set_pointing_to(rect)
        menu.connect("closed", lambda popover: popover.unparent())

        def add():
            menu.popdown()
            self.add_point(coordinates)

        menu.set_child(button(tr("Dodaj punkt"), add, "flat"))
        menu.popup()

    def add_point(self, coordinates):
        dialog = Dialog(self.win, tr("Dodaj punkt na mapie"), 380, 180)
        field = entry(dialog.body, tr("Nazwa miejsca"))
        latitude, longitude = (round(value, 7) for value in coordinates)
        dialog.body.append(label(f"{latitude:.6f}°, {longitude:.6f}°", "dim-label"))

        def save():
            if not field.get_text().strip():
                raise ValueError(tr("Podaj nazwę miejsca."))
            with self.win.store.atomic():
                Place(field.get_text(), (latitude, longitude)).resolve(self.win.store)
            self.positioned = True
            self.win.changed()

        save_button = dialog.save(save)
        field.connect("activate", lambda *_: save_button.emit("clicked"))
        dialog.open()
        field.grab_focus()

    def refresh(self):
        if self.map is None:
            self.build_map()
        self.events = self.win.store.mapped_events()
        self.empty_places = self.win.store.mapped_places_without_events()
        if not self.positioned:
            self.fit()
        self.render()
        self.refresh_search()

    def visible_points(self):
        events = [event for event in self.events if self.filters[event["type"]].get_active()]
        return events + self.empty_places

    def fit(self):
        points = self.visible_points()
        if not points:
            return
        # Find the shortest longitude interval on the circular world map.
        size = self.source.get_tile_size()
        xs = sorted(self.source.get_x(0, e["longitude"]) for e in points)
        gaps = [(b - a, b % size) for a, b in zip(xs, xs[1:] + [xs[0] + size])]
        gap, start = max(gaps)
        width = size - gap
        ys = [self.source.get_y(0, e["latitude"]) for e in points]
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
        self.center_on(event)

    def center_on(self, place):
        self.viewport.set_zoom_level(14)
        self.viewport.set_location(place["latitude"], place["longitude"])
        self.positioned = True

    def zoom_changed(self, *_):
        if round(self.viewport.get_zoom_level() * 2) / 2 != self.cluster_zoom:
            self.render()

    def render(self):
        if self.map is None:
            return
        self.layer.remove_all()
        points = self.visible_points()
        if not points:
            self.notice.set_label(
                tr("Brak wydarzeń dla wybranych rodzajów.") if self.events else
                tr("Kliknij mapę prawym przyciskiem, aby dodać punkt.")
            )
        self.notice.set_visible(not points)
        self.cluster_zoom = round(self.viewport.get_zoom_level() * 2) / 2
        for group in clusters(points, self.source, self.cluster_zoom):
            first = group[0]
            count = sum(point["type"] is not None for point in group)
            pin = Gtk.MenuButton(has_frame=False)
            pin.add_css_class("map-pin")
            if len(group) == 1 and count == 1:
                pin.add_css_class(first["type"])
                pin.set_child(Gtk.Image(icon_name="mark-location-symbolic"))
                caption = first["title"] or tr(TYPES[first["type"]])
            else:
                pin.add_css_class("group" if count else "empty-place")
                pin.set_child(Gtk.Label(label=str(count)))
                caption = tr("Wydarzenia: {count}").format(count=count) if len(group) > 1 else first["place"]
            pin.set_tooltip_text(caption)
            pin.update_property([Gtk.AccessibleProperty.LABEL], [caption])
            pin.set_create_popup_func(lambda b, *_, g=group: self.open_popup(b, g))
            marker = Shumate.Marker()
            marker.set_child(pin)
            marker.set_location(first["latitude"], first["longitude"])
            self.layer.add_marker(marker)

    def update_place(self, point, coordinates):
        self.win.store.set_place_coordinates(point["place_id"], coordinates)
        self.win.changed()
        if coordinates[0] is not None:
            self.viewport.set_location(*coordinates)

    def move_place(self, point):
        MapPicker(
            self.win, tr("Zmień położenie · {place}").format(place=point["place"]),
            (point["latitude"], point["longitude"]),
            lambda coordinates: self.update_place(point, coordinates),
            shared=point["type"] is not None,
        ).open()

    def remove_point(self, point):
        if point["type"] is None:
            message = tr("Współrzędne miejsca „{place}” zostaną usunięte. Nazwa miejsca pozostanie w archiwum.")
        else:
            message = tr("Współrzędne miejsca „{place}” zostaną usunięte ze wszystkich powiązanych wydarzeń. "
                        "Nazwa miejsca pozostanie w archiwum.")
        confirm(
            self.win, tr("Usunąć punkt z mapy?"),
            message.format(place=point["place"]),
            tr("Usuń punkt"),
            lambda: self.update_place(point, (None, None)),
        )

    def open_popup(self, pin, group):
        popup = Gtk.Popover()
        pin.set_popover(popup)
        popup.connect("closed", lambda *_: pin.set_popover(None))

        def content(body):
            available_width = max(1, self.map.get_width() - 48)
            pane = Gtk.ScrolledWindow(
                child=body,
                min_content_width=min(460, available_width),
                max_content_width=available_width,
                max_content_height=290,
                propagate_natural_width=True,
                propagate_natural_height=True,
            )
            popup.set_child(pane)

        def place_action(action, point):
            pin.popdown()
            action(point)

        def add_place_actions(body, point):
            row = box(False)
            row.append(button(tr("Zmień położenie"), lambda: place_action(self.move_place, point), "flat"))
            row.append(button(tr("Usuń punkt"), lambda: place_action(self.remove_point, point), "flat"))
            body.append(row)

        def show_point(point):
            body = box(margin=8)
            if len(group) > 1:
                body.append(button(tr("Wróć do listy"), show_group, "flat"))
            if point["type"] is None:
                body.append(label(point["place"], "heading", True))
                add_place_actions(body, point)
                body.append(label(tr("Brak powiązanych wydarzeń"), "dim-label"))
            else:
                body.append(label(point["title"] or tr(TYPES[point["type"]]), "heading", True))
                body.append(label(str(GeneDate.from_row(point)) or tr("Data nieznana"), wrap=True))
                body.append(label(point["place"], wrap=True))
                if len(group) == 1:
                    add_place_actions(body, point)
                if point["description"]:
                    body.append(label(point["description"], wrap=True))
                for pid in self.win.store.participants(point["id"]):
                    body.append(person_link(self.win, pid, open_person))
            content(body)

        def open_person(pid):
            pin.popdown()
            self.win.inspect(pid)

        def show_group():
            body = box(margin=8)
            places = defaultdict(list)
            for point in group:
                places[point["place_id"]].append(point)
            for points in places.values():
                place = points[0]
                body.append(label(place["place"], "heading", True))
                if len(places) > 1:
                    body.append(label(f'{place["latitude"]}°, {place["longitude"]}°', "dim-label"))
                add_place_actions(body, place)
                if place["type"] is None:
                    body.append(label(tr("Brak powiązanych wydarzeń"), "dim-label"))
                    continue
                for point in points:
                    caption = self.win.event_caption(point["id"])
                    item = button(caption, lambda p=point: show_point(p), "flat")
                    text = item.get_child()
                    text.set_wrap(True)
                    text.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
                    text.set_xalign(0)
                    body.append(item)
            content(body)

        if len(group) > 1:
            show_group()
        else:
            show_point(group[0])
