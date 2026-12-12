from bisect import bisect_left
from datetime import date
from math import log1p, tau

from ..calendar_scale import bin_bounds, date_at, density, period_bounds, scale_bounds
from ..dates import format_numeric_date
from ..i18n import gettext as tr
from .gtk import Adw, Gdk, Gtk, PangoCairo
from .widgets import box, label


PADDING = 8
TRACK_HEIGHT = 18
HISTOGRAM_HEIGHT = 46
DETAIL_HEIGHT = 64
DETAIL_WIDTH = 340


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
        self.detail_bin = None
        self.bounds = scale_bounds(self.selected, self.events)
        self.histogram_key = None
        self.histogram = ()
        self.detail_ticks_key = None
        self.detail_ticks = ()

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
        self.detail_ticks_key = None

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

    def main_histogram(self, span):
        count = max(1, min(160, span // 5))
        key = self.bounds, count
        if key != self.histogram_key:
            self.detail_bin = None
            self.histogram = density(self.events, self.bounds, count)
            self.histogram_key = key
        return self.histogram

    def detail_geometry(self, span, count):
        width = min(span, DETAIL_WIDTH)
        anchor = PADDING + (self.detail_bin + 0.5) * span / count
        left = min(PADDING + span - width, max(PADDING, anchor - width / 2))
        bounds = bin_bounds(self.bounds, self.detail_bin, count)
        return left, width, bounds

    def preview_at(self, x, y):
        span = max(1, self.track.get_width() - 2 * PADDING)
        histogram = self.main_histogram(span)
        fraction = (x - PADDING) / span
        if y >= DETAIL_HEIGHT or self.detail_bin is None:
            index = int(fraction * len(histogram)) if 0 <= fraction < 1 else None
            self.detail_bin = index if index is not None and histogram[index] else None
            self.preview = date_at(fraction, self.bounds)
        else:
            left, width, bounds = self.detail_geometry(span, len(histogram))
            fraction = (x - left) / width
            selected = date_at(fraction, bounds)
            # Snap to a recorded day only near its tick on the enlarged track.
            start, stop = bounds
            i = bisect_left(self.events, selected.toordinal())
            nearest = min(
                (day for day in self.events[max(0, i - 1):i + 1] if start <= day < stop),
                key=lambda day: abs((day + 0.5 - start) * width / (stop - start) + left - x),
                default=None,
            )
            if nearest is not None and abs((nearest + 0.5 - start) * width / (stop - start) + left - x) <= 5:
                selected = date.fromordinal(nearest)
            self.preview = selected
        self.update_caption()

    def drag_begin(self, _gesture, x, y):
        self.track.grab_focus()
        self.drag_origin = x, y
        self.track.set_content_height(TRACK_HEIGHT + HISTOGRAM_HEIGHT + DETAIL_HEIGHT)
        self.preview_at(x, DETAIL_HEIGHT)

    def drag_update(self, gesture, dx, dy):
        if self.preview is None:
            return
        x, y = self.drag_origin
        if gesture is not None:
            # Drag offsets can include a layout shift when the lower panel expands.
            event = gesture.get_current_event()
            if event is not None:
                valid, surface_x, surface_y = event.get_position()
                if valid:
                    point = self.track.get_native().translate_coordinates(self.track, surface_x, surface_y)
                    if point is not None:
                        self.preview_at(*point)
                        return
        self.preview_at(x + dx, y + HISTOGRAM_HEIGHT + DETAIL_HEIGHT + dy)

    def drag_end(self, gesture, dx, dy):
        if self.preview is None:
            return
        self.drag_update(gesture, dx, dy)
        selected = self.preview
        self.drag_cancel()
        self.select(selected)

    def drag_cancel(self, *_):
        self.preview = None
        self.detail_bin = None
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
            histogram = self.main_histogram(span)
            peak = log1p(max(histogram, default=0))
            if peak:
                bin_width = span / len(histogram)
                for index, value in enumerate(histogram):
                    if value:
                        cr.set_source_rgba(*accent, 1 if index == self.detail_bin else 0.60)
                        bar_height = (HISTOGRAM_HEIGHT - 7) * log1p(value) / peak
                        cr.rectangle(PADDING + index * bin_width, track_y - 4 - bar_height,
                                     max(1, bin_width - 1), bar_height)
                        cr.fill()
            if self.detail_bin is not None:
                self.draw_detail(cr, span, len(histogram), fg, accent)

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

    def draw_detail(self, cr, span, count, fg, accent):
        left, width, (start, stop) = self.detail_geometry(span, count)
        anchor = PADDING + (self.detail_bin + 0.5) * span / count
        cr.set_source_rgba(*accent, 0.22)
        cr.move_to(anchor, DETAIL_HEIGHT - 6)
        cr.line_to(anchor, DETAIL_HEIGHT + 5)
        cr.stroke()
        cr.set_source_rgba(*accent, 0.10)
        cr.rectangle(left, 1, width, DETAIL_HEIGHT - 7)
        cr.fill()

        track_y = 32
        cr.set_source_rgba(*accent, 0.47)
        cr.move_to(left, track_y)
        cr.line_to(left + width, track_y)
        key = start, stop, width
        if key != self.detail_ticks_key:
            first = bisect_left(self.events, start)
            last = bisect_left(self.events, stop)
            self.detail_ticks = sorted({
                round((day + 0.5 - start) * width / (stop - start)) for day in self.events[first:last]
            })
            self.detail_ticks_key = key
        for offset in self.detail_ticks:
            x = left + offset
            cr.move_to(x, track_y - 7)
            cr.line_to(x, track_y + 7)
        cr.stroke()

        ordinal = self.preview.toordinal()
        if start <= ordinal < stop:
            x = left + (ordinal + 0.5 - start) * width / (stop - start)
            cr.set_source_rgb(*accent)
            cr.arc(x, track_y, 4, 0, tau)
            cr.fill()
            self.detail_text(cr, format_numeric_date(self.preview), left + width / 2, 4, fg, 0.5)

        if width >= 176:
            self.detail_text(cr, format_numeric_date(date.fromordinal(start)), left + 6, 40, fg, 0)
            self.detail_text(cr, format_numeric_date(date.fromordinal(stop - 1)), left + width - 6, 40, fg, 1)

    def detail_text(self, cr, text, x, y, color, alignment):
        layout = self.track.create_pango_layout(text)
        cr.set_source_rgb(color.red, color.green, color.blue)
        cr.move_to(x - alignment * layout.get_pixel_size()[0], y)
        PangoCairo.show_layout(cr, layout)
