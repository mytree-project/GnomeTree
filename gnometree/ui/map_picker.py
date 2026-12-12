import gi

gi.require_version("Shumate", "1.0")
from gi.repository import Shumate

from ..i18n import gettext as tr
from .gtk import Gtk
from .widgets import Dialog, label


def street_map():
    Shumate.set_user_agent("GnomeTree (+https://github.com/mytree-project/GnomeTree)")
    widget = Shumate.SimpleMap(vexpand=True)
    registry = Shumate.MapSourceRegistry.new_with_defaults()
    widget.set_map_source(registry.get_by_id(Shumate.MAP_SOURCE_OSM_MAPNIK))
    widget.set_show_zoom_buttons(True)
    return widget


class MapPicker(Dialog):
    def __init__(self, win, title, initial, picked, *, shared=False):
        super().__init__(win, title, 1040, 920)
        self.coordinates = initial
        self.map = street_map()
        self.viewport = self.map.get_viewport()
        layer = Shumate.MarkerLayer.new(self.viewport)
        self.map.add_overlay_layer(layer)
        self.marker = Shumate.Marker(selectable=False, can_target=False)
        self.marker.set_child(Gtk.Image(icon_name="mark-location-symbolic", pixel_size=32))
        self.marker.add_css_class("accent")
        layer.add_marker(self.marker)
        self.body.append(label(tr("Kliknij miejsce na mapie, a potem zatwierdź wybór."), wrap=True))
        if shared:
            self.body.append(label(tr("Zmiana dotyczy wszystkich wydarzeń w tym miejscu."), "dim-label", True))
        self.caption = label("")
        self.body.append(self.caption)
        self.body.append(self.map)
        surface = self.map.get_map()
        surface.set_size_request(-1, 340)
        surface.set_zoom_on_double_click(False)
        click = Gtk.GestureClick(button=1, propagation_phase=Gtk.PropagationPhase.CAPTURE)
        self.press = None
        click.connect("pressed", self.start_pick)
        click.connect("released", self.pick, surface)
        surface.add_controller(click)
        self.save_button = self.save(lambda: picked(self.coordinates), tr("Użyj tego położenia"))
        if initial is None:
            self.viewport.set_location(52.0, 19.0)
            self.viewport.set_zoom_level(5)
            self.marker.set_visible(False)
            self.save_button.set_sensitive(False)
        else:
            self.viewport.set_location(*initial)
            self.viewport.set_zoom_level(14)
            self.select(*initial)

    def start_pick(self, _gesture, _count, x, y):
        self.press = (int(x), int(y))

    def pick(self, _gesture, _count, x, y, surface):
        if self.press is not None and not surface.drag_check_threshold(*self.press, int(x), int(y)):
            self.select(*self.viewport.widget_coords_to_location(surface, x, y))
        self.press = None

    def select(self, latitude, longitude):
        self.coordinates = (round(latitude, 7), round(longitude, 7))
        self.marker.set_location(*self.coordinates)
        self.marker.set_visible(True)
        self.caption.set_label(f"{latitude:.6f}°, {longitude:.6f}°")
        self.save_button.set_sensitive(True)
