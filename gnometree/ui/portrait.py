import math

from ..i18n import gettext as tr
from .gtk import Gdk, GdkPixbuf, GLib, Gtk
from .widgets import box, choose, label


def choose_image(win, picked):
    choose(
        win,
        tr("Zdjęcie profilowe"),
        lambda q: [(m["id"], m["name"]) for m in win.lib.items(q, "image")],
        picked,
    )


def crop_square(width, height, x, y, zoom):
    side = max(1, round(min(width, height) / zoom))
    return round((width - side) * x), round((height - side) * y), side


def portrait_pixbuf(path, person, size):
    _, width, height = GdkPixbuf.Pixbuf.get_file_info(str(path))
    scale = min(1, size * person["crop_zoom"] / max(1, min(width, height)))
    pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(
        str(path), max(1, round(width * scale)), max(1, round(height * scale)), True
    )
    x, y, side = crop_square(
        pix.get_width(), pix.get_height(), person["crop_x"], person["crop_y"], person["crop_zoom"]
    )
    return pix.new_subpixbuf(x, y, side, side).scale_simple(size, size, GdkPixbuf.InterpType.BILINEAR)


class PortraitCrop(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.preview = Gtk.DrawingArea(height_request=180)
        self.preview.set_draw_func(self.draw)
        self.append(self.preview)
        controls = box(False)
        controls.append(label(tr("Powiększenie")))
        self.zoom = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 1, 6, 0.05)
        self.zoom.set_hexpand(True)
        self.zoom.connect("value-changed", lambda *_: self.preview.queue_draw())
        controls.append(self.zoom)
        self.append(controls)
        self.append(label(tr("Przeciągnij okrąg, aby wybrać kadr."), "dim-label"))
        drag = Gtk.GestureDrag(button=1)
        drag.connect("drag-begin", self.begin)
        drag.connect("drag-update", self.move)
        self.preview.add_controller(drag)
        self.pix = None
        self.x = self.y = 0.5

    def load(self, path, crop):
        self.pix = None
        if path:
            try:
                self.pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), 800, 800, True)
            except GLib.Error:
                pass
        self.x, self.y, zoom = crop
        self.zoom.set_value(zoom)
        self.set_visible(self.pix is not None)
        self.preview.queue_draw()

    def value(self):
        return self.x, self.y, self.zoom.get_value()

    def draw(self, _area, cr, w, h):
        if not self.pix:
            return
        iw, ih = self.pix.get_width(), self.pix.get_height()
        scale = min(w / iw, h / ih)
        cr.translate((w - iw * scale) / 2, (h - ih * scale) / 2)
        cr.scale(scale, scale)
        Gdk.cairo_set_source_pixbuf(cr, self.pix, 0, 0)
        cr.paint()
        x, y, side = crop_square(iw, ih, *self.value())
        cr.rectangle(0, 0, iw, ih)
        cr.new_sub_path()
        cr.arc_negative(x + side / 2, y + side / 2, side / 2, 2 * math.pi, 0)
        cr.set_source_rgba(0, 0, 0, 0.55)
        cr.fill()
        cr.arc(x + side / 2, y + side / 2, side / 2, 0, 2 * math.pi)
        cr.set_source_rgb(1, 1, 1)
        cr.set_line_width(1.5 / scale)
        cr.stroke()

    def begin(self, *_):
        self.origin = self.x, self.y

    def move(self, _drag, dx, dy):
        iw, ih = self.pix.get_width(), self.pix.get_height()
        scale = min(self.preview.get_width() / iw, self.preview.get_height() / ih)
        _, _, side = crop_square(iw, ih, *self.value())
        if iw > side:
            self.x = min(1, max(0, self.origin[0] + dx / ((iw - side) * scale)))
        if ih > side:
            self.y = min(1, max(0, self.origin[1] + dy / ((ih - side) * scale)))
        self.preview.queue_draw()
