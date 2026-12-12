from datetime import date
from math import log1p, tau

from ..calendar_scale import date_at, density, period_bounds, scale_bounds
from ..dates import format_numeric_date
from ..i18n import gettext as tr
from .gtk import Adw, Gdk, Gtk
from .widgets import box, label


PADDING = 8
TRACK_HEIGHT = 18
HISTOGRAM_HEIGHT = 46


class CalendarScale(Gtk.Box):
    def __init__(self, select, step):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        self.set_margin_start(16)
        self.set_margin_end(16)
        self.set_margin_bottom(6)
        self.add_css_class("calendar-scale")
        self.select = select
        self.step = step
        self.events = ()
        self.selected = date.today()
        self.mode = "month"
        self.preview = None
        self.bounds = scale_bounds(self.selected, self.events)
        self.histogram_key = None
        self.histogram = ()

        self.track = Gtk.DrawingArea(content_height=TRACK_HEIGHT, focusable=True, accessible_role=Gtk.AccessibleRole.SLIDER)
        self.track.set_draw_func(self.draw)
        self.track.set_cursor_from_name("ew-resize")
        self.track.update_property([Gtk.AccessibleProperty.LABEL], [tr("Skala czasu kalendarza historycznego")])
        drag = Gtk.GestureDrag(button=Gdk.BUTTON_PRIMARY)
        drag.connect("drag-begin", self.drag_begin)
        drag.connect("drag-update", self.drag_update)
        drag.connect("drag-end", self.drag_end)
        drag.connect("cancel", self.drag_cancel)
        self.track.add_controller(drag)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self.key_pressed)
        self.track.add_controller(keys)
        self.append(self.track)

        caption = box(False, 8)
        self.first = label("", "dim-label")
        self.current = label("")
        self.current.set_hexpand(True)
        self.current.set_xalign(0.5)
        self.last = label("", "dim-label")
        self.last.set_xalign(1)
        for widget in (self.first, self.current, self.last):
            widget.add_css_class("caption")
            caption.append(widget)
        self.append(caption)
        style = Adw.StyleManager.get_default()
        style.connect_object("notify::dark", lambda track, *_: track.queue_draw(), self.track)
        self.set_visible(False)

    def set_events(self, events):
        self.events = events
        self.histogram_key = None

    def sync(self, selected, mode, visible):
        self.selected = selected
        self.mode = mode
        self.bounds = scale_bounds(selected, self.events)
        self.set_visible(visible)
        self.update_caption()

    def update_caption(self):
        start, stop = self.bounds
        self.first.set_label(str(date.fromordinal(start).year))
        self.last.set_label(str(date.fromordinal(stop - 1).year))
        selected = self.preview or self.selected
        first, last = period_bounds(selected, self.mode)
        text = format_numeric_date(first)
        if last != first:
            text += " – " + format_numeric_date(last)
        self.current.set_label(text)
        self.track.update_property(
            [Gtk.AccessibleProperty.VALUE_MIN, Gtk.AccessibleProperty.VALUE_MAX,
             Gtk.AccessibleProperty.VALUE_NOW, Gtk.AccessibleProperty.VALUE_TEXT],
            [float(start), float(stop - 1), float(selected.toordinal()), text],
        )
        self.track.queue_draw()

    def preview_at(self, x):
        span = max(1, self.track.get_width() - 2 * PADDING)
        self.preview = date_at((x - PADDING) / span, self.bounds)
        self.update_caption()

    def drag_begin(self, _gesture, x, _y):
        self.track.grab_focus()
        self.drag_origin = x
        self.track.set_content_height(TRACK_HEIGHT + HISTOGRAM_HEIGHT)
        self.preview_at(x)

    def drag_update(self, _gesture, dx, _dy):
        if self.preview is not None:
            self.preview_at(self.drag_origin + dx)

    def drag_end(self, _gesture, dx, _dy):
        if self.preview is None:
            return
        self.preview_at(self.drag_origin + dx)
        selected = self.preview
        self.drag_cancel()
        self.select(selected)

    def drag_cancel(self, *_):
        self.preview = None
        self.track.set_content_height(TRACK_HEIGHT)
        self.update_caption()

    def key_pressed(self, _controller, key, _keycode, _state):
        if key == Gdk.KEY_Escape and self.preview is not None:
            self.drag_cancel()
        elif key in (Gdk.KEY_Left, Gdk.KEY_Right):
            self.step(-1 if key == Gdk.KEY_Left else 1)
        elif key in (Gdk.KEY_Home, Gdk.KEY_End):
            self.select(date_at(0 if key == Gdk.KEY_Home else 1, self.bounds))
        else:
            return False
        return True

    def draw(self, area, cr, width, height):
        span = max(1, width - 2 * PADDING)
        start, stop = self.bounds
        track_y = height - TRACK_HEIGHT / 2
        fg = area.get_color()
        style = Adw.StyleManager.get_default()
        if hasattr(style, "get_accent_color_rgba"):
            color = style.get_accent_color_rgba()
            accent = color.red, color.green, color.blue
        else:
            accent = (0.32, 0.79, 0.51) if style.get_dark() else (0.12, 0.51, 0.30)

        if self.preview is not None:
            count = max(1, min(160, span // 5))
            key = self.bounds, count
            if key != self.histogram_key:
                self.histogram = density(self.events, self.bounds, count)
                self.histogram_key = key
            peak = log1p(max(self.histogram, default=0))
            if peak:
                cr.set_source_rgba(*accent, 0.60)
                bin_width = span / count
                for index, value in enumerate(self.histogram):
                    if value:
                        bar_height = (HISTOGRAM_HEIGHT - 7) * log1p(value) / peak
                        cr.rectangle(PADDING + index * bin_width, track_y - 4 - bar_height,
                                     max(1, bin_width - 1), bar_height)
                cr.fill()

        first, last = period_bounds(self.preview or self.selected, self.mode)
        x = PADDING + (first.toordinal() - start) * span / (stop - start)
        extent = (last.toordinal() + 1 - first.toordinal()) * span / (stop - start)
        # A week may reach outside the displayed years; show its visible intersection.
        left, right = max(PADDING, x), min(PADDING + span, x + extent)
        cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.26)
        cr.rectangle(PADDING, track_y - 1, span, 2)
        cr.fill()
        cr.set_source_rgb(*accent)
        cr.rectangle(left, track_y - 3, max(0, right - left), 6)
        cr.fill()
        if right - left < 8:
            # The round handle stays readable without widening the period segment.
            cr.arc((left + right) / 2, track_y, 4, 0, tau)
            cr.fill()
