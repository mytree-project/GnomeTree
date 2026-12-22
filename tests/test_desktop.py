"""Exercise real GTK widgets under GNOME or dbus-run-session + Xvfb."""

import io
import math
import sys
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path
from threading import get_ident
from unittest.mock import Mock, patch

from gnometree import backup
from gnometree.dates import GeneDate, Point
from gnometree.demo import populate
from gnometree.family import Family, TYPES, name
from gnometree.i18n import get_language, set_language
from gnometree.lifespan import MORE_WIDTH, ROW_HEIGHT, selection_lines
from gnometree.places import Place
from gnometree.preferences import Preferences
from gnometree.tree import ANCESTORS, DESCENDANTS, MAX_ROSETTE_DEPTH, rosette_ring_radius

try:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    gi.require_version("Poppler", "0.18")
    gi.require_version("Shumate", "1.0")
    import cairo
except (ValueError, ImportError):
    DISPLAY = False
else:
    from gnometree.ui.calendar_scale import DETAIL_HEIGHT, HISTOGRAM_HEIGHT, PADDING
    from gnometree.ui.canvas import (
        DEFAULT_SCALE, MORE_MARKER_X, MORE_MARKER_Y, TOOLS_HEIGHT, TreeView, card_label, rosette_caption,
        rosette_center_caption, rosette_radial_caption,
    )
    from gnometree.ui.forms import EventForm
    from gnometree.ui.gtk import Adw, Gdk, Gio, GLib, Gtk, Poppler
    from gnometree.ui.library import MediaDialog, Preview, Thumbnail
    from gnometree.ui.lifespan import AXIS_HEIGHT
    from gnometree.ui.map_picker import Shumate
    from gnometree.ui.portrait import portrait_pixbuf
    from gnometree.ui.window import Window

    Adw.init()
    DISPLAY = Gdk.Display.get_default() is not None


def pump(duration=0.06):
    context = GLib.MainContext.default()
    end = time.monotonic() + duration
    while time.monotonic() < end:
        while context.pending():
            context.iteration(False)
        time.sleep(0.002)


def descendants(w):
    yield w
    child = w.get_first_child()
    while child:
        yield from descendants(child)
        child = child.get_next_sibling()


def click(w, title):
    for child in descendants(w):
        if isinstance(child, Gtk.Button) and title in (child.get_label(), child.get_tooltip_text()):
            child.emit("clicked")
            pump()
            return child
    raise AssertionError(f"Brak przycisku {title}")


@unittest.skipUnless(DISPLAY, "Wymaga GTK 4, libadwaita, Popplera i wyświetlacza")
class Desktop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Gtk.Settings.get_default().set_property("gtk-enable-animations", False)
        cls.app = Adw.Application(
            application_id="io.github.saulgajda.GnomeTree.Test", flags=Gio.ApplicationFlags.NON_UNIQUE
        )
        cls.app.register(None)

    def setUp(self):
        self.errors = []
        self.old_hook = sys.excepthook
        sys.excepthook = lambda typ, value, tb: self.errors.append(value)
        self.temp = tempfile.TemporaryDirectory()
        self.s = Family(Path(self.temp.name) / "data")
        self.w = Window(self.app, self.s)
        self.w.present()
        pump()

    def tearDown(self):
        self.w.destroy()
        pump()
        sys.excepthook = self.old_hook
        self.s.close()
        self.temp.cleanup()
        self.assertEqual(self.errors, [])

    def local_map_source(self):
        image = io.BytesIO()
        cairo.ImageSurface(cairo.FORMAT_ARGB32, 256, 256).write_to_png(image)
        tile = GLib.Bytes.new(image.getvalue())

        class LocalTiles(Shumate.DataSource):
            def do_start_request(self, x, y, zoom, _cancellable):
                request = Shumate.DataSourceRequest.new(x, y, zoom)
                request.emit_data(tile, True)
                return request

        return Shumate.RasterRenderer.new_full(
            "test", "Test", "Test", "", 0, 19, 256, Shumate.MapProjection.MERCATOR, LocalTiles()
        )

    def test_mentions_in_person_event_and_document(self):
        pid = self.s.save_person("Jan", "Nowak")
        first = self.s.save_person("Anna", "Żak")
        second = self.s.save_person("Anita", "Żak")
        with self.s.atomic():
            place = Place("Nowy Sącz", (49.62, 20.70)).resolve(self.s)
            Place("Nowy Targ").resolve(self.s)
        place_key = self.s.one("SELECT mention_key FROM place WHERE id=?", (place,))[0]
        person_key = self.s.person(second)["mention_key"]
        self.w.changed(pid)

        def type_text(field, text):
            field.grab_focus()
            field.get_buffer().insert_at_cursor(text)
            pump()
            self.assertTrue(field.popover.get_mapped())
            self.assertTrue(field.has_focus())

        person = self.w.person_form(pid)
        pump()
        type_text(person.notes, "Z @")
        self.assertIsNotNone(person.notes.results.get_row_at_index(2))
        type_text(person.notes, "an żak")
        self.assertIsNone(person.notes.results.get_row_at_index(2))
        self.assertEqual(person.notes.results.get_selected_row().mention[0], person_key)
        self.assertTrue(person.notes.key_pressed(None, Gdk.KEY_Down, 0, 0))
        self.assertEqual(person.notes.results.get_selected_row().mention[0], self.s.person(first)["mention_key"])
        self.assertTrue(person.notes.key_pressed(None, Gdk.KEY_Up, 0, 0))
        self.assertTrue(person.notes.key_pressed(None, Gdk.KEY_Return, 0, 0))
        buf = person.notes.get_buffer()
        self.assertEqual(buf.get_text(*buf.get_bounds(), False), "Z @Anita Żak ")
        self.assertFalse(person.notes.popover.get_mapped())
        click(person.header, "Zapisz")
        self.assertIn(person_key, self.s.person(pid)["notes"])
        note = next(
            w for w in descendants(self.w.details) if isinstance(w, Gtk.Label) and w.get_text() == "Z @Anita Żak "
        )
        self.assertTrue(note.emit("activate-link", f"gnometree:@{person_key}"))
        self.assertEqual(self.w.nav.detail, second)

        event = EventForm(self.w, pid).open()
        pump()
        event.description.load("w  przy rynku")
        buf = event.description.get_buffer()
        buf.place_cursor(buf.get_iter_at_offset(2))
        type_text(event.description, "^nowy są")
        row = event.description.results.get_row_at_index(0)
        self.assertIsNone(event.description.results.get_row_at_index(1))
        event.description.results.emit("row-activated", row)
        self.assertEqual(buf.get_text(*buf.get_bounds(), False), "w ^Nowy Sącz przy rynku")
        click(event.header, "Zapisz")
        self.assertIn(place_key, self.s.one("SELECT description FROM event WHERE type='custom'")[0])

        photo = Path(self.temp.name) / "dokument.png"
        with cairo.ImageSurface(cairo.FORMAT_ARGB32, 24, 24) as surface:
            surface.write_to_png(str(photo))
        mid = self.w.import_validated(str(photo))
        medium = MediaDialog(self.w, mid, editing=True).open()
        pump()
        self.assertEqual(medium.links.get_next_sibling(), medium.document_mark)
        self.assertEqual(medium.document_mark.get_next_sibling(), medium.document_section)
        medium.document_mark.set_active(True)
        type_text(medium.document_field, "^")
        self.assertIsNotNone(medium.document_field.results.get_row_at_index(1))
        self.assertTrue(medium.document_field.key_pressed(None, Gdk.KEY_Escape, 0, 0))
        self.assertFalse(medium.document_field.popover.get_mapped())
        type_text(medium.document_field, "nowy są")
        self.assertTrue(medium.document_field.key_pressed(None, Gdk.KEY_Return, 0, 0))
        medium.document_save.emit("clicked")
        self.assertIn(place_key, self.w.lib.item(mid)["document_text"])
        medium.edit_button.set_active(False)
        pump()
        self.assertEqual(medium.document_preview.get_text(), "^Nowy Sącz ")
        with patch.object(self.w, "show_place") as show:
            self.assertTrue(medium.document_preview.emit("activate-link", f"gnometree:^{place_key}"))
            self.assertEqual(show.call_args.args[0]["id"], place)

        self.s.delete_person(second)
        self.assertEqual(self.s.save_person("Inna osoba"), second)
        self.w.changed(pid)
        note = next(
            w for w in descendants(self.w.details) if isinstance(w, Gtk.Label) and w.get_text() == "Z @Anita Żak "
        )
        self.assertEqual(note.get_label(), note.get_text())

    def test_calendar_anniversary_navigation_and_event_details(self):
        self.w.stack.set_visible_child_name("calendar")
        page = self.w.calendar_page
        self.assertEqual(page.mode, "month")
        self.assertEqual(page.selected, date.today())
        self.assertEqual(sum(w.has_css_class("calendar-today") for w in descendants(page.body)), 1)
        page.mode_buttons["day"].set_active(True)
        self.assertEqual(page.body.get_first_child().get_title(), "Brak wydarzeń tego dnia")

        pid = self.s.save_person("Jan", "Kowalski")
        for year in (1850, 1920):
            self.s.save_event(
                "custom", {pid: "participant"}, GeneDate("exact", Point(year, 12, 10)),
                title="Podróż", description="Wyjazd",
            )
        self.s.save_event(
            "custom", {pid: "participant"}, GeneDate("exact", Point(2020, 2, 29)),
            title="Rocznica", description="Wyjazd",
        )
        self.w.changed()

        page.date_entry.set_text("31.02.2024")
        page.jump()
        self.assertTrue(page.date_error.get_visible())
        page.date_entry.set_text("10.12.2024")
        page.jump()
        self.assertEqual(page.selected, date(2024, 12, 10))
        rows = list(page.body.get_first_child().observe_children())
        self.assertEqual([row.get_subtitle() for row in rows], ["10.12.1850", "10.12.1920"])
        self.assertEqual([row.get_title() for row in rows], ["Podróż Jan Kowalski"] * 2)
        rows[1].emit("activated")
        pump()
        self.assertEqual(self.w.get_visible_dialog().get_title(), "Podróż")
        click(self.w.get_visible_dialog(), "Zamknij")

        page.mode_buttons["week"].set_active(True)
        page.step(1)
        self.assertEqual(page.selected, date(2024, 12, 17))
        page.mode_buttons["month"].set_active(True)
        page.step(1)
        self.assertEqual(page.selected, date(2025, 1, 1))
        page.step(-1)
        self.assertEqual(page.selected, date(2024, 12, 1))
        click(page.body, "1920 · Podróż Jan Kowalski")
        self.assertEqual(self.w.get_visible_dialog().get_title(), "Podróż")
        click(self.w.get_visible_dialog(), "Zamknij")

        page.select(date(2024, 2, 1))
        self.assertTrue(any(
            isinstance(w, Gtk.Button) and w.get_label() == "2020 · Rocznica Jan Kowalski"
            for w in descendants(page.body)
        ))
        page.mode_buttons["year"].set_active(True)
        self.assertEqual(page.body.get_first_child().observe_children().get_n_items(), 12)
        page.step(1)
        self.assertEqual(page.selected.year, 2025)
        page.mode_buttons["month"].set_active(True)
        page.select(date(2025, 2, 1))
        self.assertFalse(any(
            isinstance(w, Gtk.Button) and w.get_label() == "2020 · Rocznica Jan Kowalski"
            for w in descendants(page.body)
        ))
        click(page, "Dziś")
        self.assertEqual(page.selected, date.today())

    def test_historical_scale_previews_and_commits_shared_events_only_once(self):
        first = self.s.save_person("Jan")
        second = self.s.save_person("Maria")
        shared = {first: "participant", second: "participant"}
        for label, when in (
            ("Early", GeneDate("exact", Point(1789, 7, 14))),
            ("Late", GeneDate("exact", Point(1918, 11, 11))),
            ("Partial", GeneDate("exact", Point(1900, 5))),
            ("Approximate", GeneDate("about", Point(1850, 2, 10))),
            ("Unknown", GeneDate()),
        ):
            self.s.save_event("custom", shared, when, title=label, description=label)
        self.w.stack.set_visible_child_name("calendar")
        page = self.w.calendar_page
        scale = page.time_scale
        self.assertFalse(scale.get_visible())
        click(page, "Historia")
        page.date_entry.set_text("31.12.1950")
        page.jump()
        self.assertTrue(scale.get_visible())
        self.assertEqual(scale.last.get_label(), "1950")
        self.assertEqual(scale.events, (date(1789, 7, 14).toordinal(), date(1918, 11, 11).toordinal()))
        self.assertEqual(scale.current.get_label(), "01.12.1950 – 31.12.1950")

        page.select(date(1789, 7, 14))
        self.assertTrue(any(isinstance(w, Gtk.Button) and w.get_label() == "1789 · Early Jan, Maria"
                            for w in descendants(page.body)))
        page.select(date(1950, 12, 31))

        scale.drag_begin(None, 0, 0)
        pump()
        self.assertEqual(page.selected, date(1950, 12, 31))
        self.assertEqual(scale.preview, date(1789, 1, 1))
        self.assertEqual(sum(scale.histogram), 2)
        scale.drag_end(None, 0, 0)
        self.assertEqual(page.selected, date(1789, 1, 1))
        self.assertIsNone(scale.preview)
        page.mode_buttons["year"].set_active(True)
        self.assertEqual(scale.current.get_label(), "01.01.1789 – 31.12.1789")
        self.assertTrue(scale.key_pressed(None, Gdk.KEY_Right, 0, 0))
        self.assertEqual(page.selected, date(1790, 1, 1))
        self.assertTrue(scale.key_pressed(None, Gdk.KEY_End, 0, 0))
        self.assertEqual(page.selected, date(1918, 12, 31))
        scale.drag_begin(None, 0, 0)
        self.assertTrue(scale.key_pressed(None, Gdk.KEY_Escape, 0, 0))
        self.assertEqual(page.selected, date(1918, 12, 31))
        self.assertIsNone(scale.preview)
        click(page, "Rocznice")
        self.assertFalse(scale.get_visible())

    def test_historical_scale_can_follow_a_precise_day_inside_an_expanded_bin(self):
        person = self.s.save_person("Jan")
        dates = [date(1800, 1, 1), date(1922, 6, 12), date(1922, 6, 18), date(2050, 1, 1)]
        for selected in dates:
            self.s.save_event("custom", {person: "participant"},
                              GeneDate("exact", Point(selected.year, selected.month, selected.day)),
                              title="Wpis", description="Wpis")
        self.w.stack.set_visible_child_name("calendar")
        page = self.w.calendar_page
        click(page, "Historia")
        page.mode_buttons["day"].set_active(True)
        scale = page.time_scale
        begin, end = scale.bounds
        span = scale.track.get_width() - 2 * PADDING
        target = dates[2]
        coarse_x = PADDING + (target.toordinal() + 0.5 - begin) * span / (end - begin)
        scale.drag_begin(None, coarse_x, 0)
        self.assertIsNotNone(scale.detail_bin)
        left, width, (start, stop) = scale.detail_geometry(span, len(scale.histogram))
        self.assertLess(stop - start, end - begin)
        detail_x = left + (target.toordinal() + 0.5 - start) * width / (stop - start)
        dy = 32 - HISTOGRAM_HEIGHT - DETAIL_HEIGHT
        scale.drag_update(None, detail_x - coarse_x, dy)
        self.assertEqual(scale.preview, target)
        self.assertNotEqual(page.selected, target)
        scale.drag_end(None, detail_x - coarse_x, dy)
        self.assertEqual(page.selected, target)
        self.assertIsNone(scale.detail_bin)

        page.mode_buttons["year"].set_active(True)
        days = [widget for widget in descendants(page.body) if widget.has_css_class("calendar-date")]
        self.assertEqual(sum(widget.has_css_class("calendar-anniversary") for widget in days), 2)

    def test_historical_calendar_matches_the_year_in_every_view(self):
        pid = self.s.save_person("Jan")
        for title, when in (
            ("Podróż", GeneDate("exact", Point(1850, 12, 31))),
            ("Powrót", GeneDate("exact", Point(1851, 1, 1))),
            ("Spotkanie", GeneDate("exact", Point(1920, 12, 31))),
            ("Dzień przestępny", GeneDate("exact", Point(1848, 2, 29))),
            ("Około", GeneDate("about", Point(1850, 12, 31))),
            ("Bez dnia", GeneDate("exact", Point(1850, 12))),
        ):
            self.s.save_event("custom", {pid: "participant"}, when, title=title, description=title)
        self.w.stack.set_visible_child_name("calendar")
        page = self.w.calendar_page

        def jump(text):
            page.date_entry.set_text(text)
            page.jump()
            self.assertFalse(page.date_error.get_visible())

        def titles():
            return {w.get_label() for w in descendants(page.body) if isinstance(w, Gtk.Button)}

        jump("31.12.1850")
        self.assertTrue({"1850 · Podróż Jan", "1920 · Spotkanie Jan"} <= titles())
        click(page, "Historia")
        self.assertEqual(page.selected, date(1850, 12, 31))
        self.assertEqual(page.mode, "month")
        self.assertIn("1850 · Podróż Jan", titles())
        self.assertNotIn("1920 · Spotkanie Jan", titles())

        page.mode_buttons["week"].set_active(True)
        self.assertTrue({"1850 · Podróż Jan", "1851 · Powrót Jan"} <= titles())
        page.mode_buttons["day"].set_active(True)
        rows = list(page.body.get_first_child().observe_children())
        self.assertEqual([row.get_title() for row in rows], ["Podróż Jan"])
        page.step(1)
        self.assertEqual(page.selected, date(1851, 1, 1))
        self.assertEqual(page.body.get_first_child().get_first_child().get_title(), "Powrót Jan")

        jump("29.02.1848")
        self.assertEqual(page.body.get_first_child().get_first_child().get_title(), "Dzień przestępny Jan")
        page.mode_buttons["year"].set_active(True)

        def marked_days():
            return [
                w.get_tooltip_text().split(" · ")[0] for w in descendants(page.body)
                if w.has_css_class("calendar-anniversary")
            ]

        self.assertEqual(marked_days(), ["29.02.1848"])
        page.step(1)
        self.assertEqual(marked_days(), [])
        page.step(1)
        self.assertEqual(marked_days(), ["31.12.1850"])
        click(page, "Rocznice")
        self.assertTrue({"01.01.1850", "31.12.1850"} <= set(marked_days()))

        click(page, "Historia")
        for value, expected, direction in (
            ("01.01.0001", date.min, -1), ("31.12.9999", date.max, 1),
        ):
            jump(value)
            self.assertEqual(page.selected, expected)
            page.mode_buttons["day"].set_active(True)
            page.step(direction)
            self.assertEqual(page.selected, expected)
            self.assertEqual(page.body.get_first_child().get_title(), "Brak wydarzeń tego dnia")

    def test_add_point_from_map_and_reuse_in_event(self):
        with patch.object(Shumate.MapSourceRegistry, "get_by_id", return_value=self.local_map_source()):
            self.w.stack.set_visible_child_name("map")
        pump()
        page = self.w.map_page
        surface = page.map.get_map()
        page.viewport.set_location(50, 20)
        page.viewport.set_zoom_level(10)
        x, y = page.viewport.location_to_widget_coords(surface, 50.1, 20.1)
        context_click = next(
            c for c in surface.observe_controllers()
            if isinstance(c, Gtk.GestureClick) and c.get_button() == Gdk.BUTTON_SECONDARY
        )
        context_click.emit("released", 1, x, y)
        popup = next(w for w in descendants(surface) if isinstance(w, Gtk.Popover))
        click(popup, "Dodaj punkt")
        dialog = self.w.get_visible_dialog()
        field = next(w for w in descendants(dialog) if isinstance(w, Gtk.Entry))
        field.set_text("Bochnia")
        click(dialog, "Zapisz")
        marker, = page.layer.get_markers()
        pin = marker.get_child()
        self.assertTrue(pin.has_css_class("empty-place"))
        self.assertEqual(pin.get_child().get_label(), "0")
        place, = self.s.suggest_places("boch")
        self.assertAlmostEqual(place["latitude"], 50.1, places=5)
        self.assertAlmostEqual(place["longitude"], 20.1, places=5)
        pin.popup()
        pump()
        self.assertTrue(any(
            isinstance(w, Gtk.Label) and w.get_label() == "Brak powiązanych wydarzeń"
            for w in descendants(pin.get_popover())
        ))
        pin.popdown()
        pid = self.s.save_person("Jan")
        self.s.set_vital(pid, "birth", GeneDate(), Place("Bochnia", id=place["id"]))
        self.w.changed(pid)
        marker, = page.layer.get_markers()
        self.assertTrue(marker.get_child().has_css_class("birth"))
        page.filters["birth"].set_active(False)
        self.assertFalse(page.layer.get_markers())

    def test_map_search_only_suggests_places_with_coordinates(self):
        pid = self.s.save_person("Jan")
        self.s.set_vital(pid, "birth", GeneDate(), Place("Łowicz", (52.1, 19.94)))
        with self.s.atomic():
            Place("Łowicz", (51.1, 18.94)).resolve(self.s)
            Place("Łowicz bez współrzędnych").resolve(self.s)
            Place("Bochnia", (49.97, 20.43)).resolve(self.s)
        with patch.object(Shumate.MapSourceRegistry, "get_by_id", return_value=self.local_map_source()):
            self.w.stack.set_visible_child_name("map")
        page = self.w.map_page
        page.filters["birth"].set_active(False)
        page.viewport.set_location(50, 20)
        page.search.set_text("  ŁOW  ")
        pump(0.25)
        results = page.search_results
        first = results.get_row_at_index(0)
        second = results.get_row_at_index(1)
        self.assertEqual((first.get_title(), second.get_title()), ("Łowicz", "Łowicz"))
        self.assertEqual(first.get_subtitle(), "52.1°, 19.94°")
        self.assertEqual(second.get_subtitle(), "51.1°, 18.94°")
        self.assertIsNone(results.get_row_at_index(2))
        self.assertAlmostEqual(page.viewport.get_latitude(), 50)

        results.emit("row-activated", second)
        self.assertAlmostEqual(page.viewport.get_latitude(), 51.1)
        self.assertAlmostEqual(page.viewport.get_longitude(), 18.94)
        self.assertFalse(page.filters["birth"].get_active())
        self.assertFalse(page.search_panel.get_visible())

        page.search.set_text("bez współrzędnych")
        page.search.emit("activate")
        self.assertIsNone(results.get_row_at_index(0))
        self.assertAlmostEqual(page.viewport.get_latitude(), 51.1)

        page.search.set_text("Łowicz")
        page.search.emit("activate")
        self.assertAlmostEqual(page.viewport.get_latitude(), 51.1)
        results.emit("row-activated", results.get_row_at_index(0))
        self.assertAlmostEqual(page.viewport.get_latitude(), 52.1)
        self.assertAlmostEqual(page.viewport.get_longitude(), 19.94)
        self.assertEqual(page.viewport.get_zoom_level(), 14)
        self.assertTrue(page.filters["birth"].get_active())
        self.assertFalse(page.search_panel.get_visible())

        page.search.set_text("Boch")
        page.search.emit("activate")
        self.assertAlmostEqual(page.viewport.get_latitude(), 49.97)
        self.assertAlmostEqual(page.viewport.get_longitude(), 20.43)
        self.assertFalse(page.search_panel.get_visible())

    def test_map_clusters_filters_and_profile_navigation(self):
        pid = self.s.save_person("Jan")
        self.s.set_vital(pid, "birth", GeneDate(), Place("Łowicz", (52.1, 19.94)))
        witness = self.s.save_person("Ewa")
        event = self.s.save_event("baptism", {pid: "subject", witness: "participant"},
                                  place=Place("Łowicz", (52.12, 19.96)))
        self.w.changed(pid)
        source = self.local_map_source()
        with patch.object(Shumate.MapSourceRegistry, "get_by_id", return_value=source):
            click(self.w.details, "Łowicz")
        self.assertEqual(self.w.view, "map")
        page = self.w.map_page
        self.assertAlmostEqual(page.viewport.get_latitude(), 52.1)
        self.assertEqual(len(page.layer.get_markers()), 2)
        page.viewport.set_zoom_level(6)
        pump()
        group, = page.layer.get_markers()
        pin = group.get_child()
        pin.popup()
        pump()
        popup = pin.get_popover()
        map_labels = [w.get_label() for w in descendants(popup) if isinstance(w, Gtk.Label)]
        self.assertIn("52.1°, 19.94°", map_labels)
        self.assertIn("52.12°, 19.96°", map_labels)
        move_buttons = [
            w for w in descendants(popup) if isinstance(w, Gtk.Button) and w.get_label() == "Zmień położenie"
        ]
        self.assertEqual(len(move_buttons), 2)
        self.assertEqual(map_labels.count("Usuń punkt"), 2)
        with patch.object(Shumate.MapSourceRegistry, "get_by_id", return_value=source):
            move_buttons[1].emit("clicked")
            pump()
        picker = self.w.get_visible_dialog()
        surface = next(w for w in descendants(picker) if isinstance(w, Shumate.Map))
        self.choose_map_point(surface, 52.13, 19.97)
        click(picker, "Użyj tego położenia")
        self.assertAlmostEqual(self.s.event(event)["latitude"], 52.13, places=5)
        self.assertAlmostEqual(self.s.vital(pid, "birth")["latitude"], 52.1, places=5)

        group, = page.layer.get_markers()
        pin = group.get_child()
        pin.popup()
        pump()
        click(pin.get_popover(), self.w.event_caption(event))
        click(pin.get_popover(), "Ewa")
        self.assertEqual((self.w.view, self.w.nav.detail), ("map", witness))
        page.filters["birth"].set_active(False)
        marker, = page.layer.get_markers()
        self.assertEqual(marker.get_child().get_tooltip_text(), "Chrzest")
        marker.get_child().popup()
        pump()
        click(marker.get_child().get_popover(), "Jan")
        click(self.w.details, "Pokaż na drzewie")
        self.assertEqual((self.w.view, self.w.nav.center), ("tree", pid))

        self.w.stack.set_visible_child_name("map")
        pin = page.layer.get_markers()[0].get_child()
        pin.popup()
        pump()
        click(pin.get_popover(), "Usuń punkt")
        click(self.w.get_visible_dialog(), "Usuń punkt")
        self.assertIsNone(self.s.event(event)["latitude"])
        self.assertEqual(self.s.event(event)["place"], "Łowicz")

        form = self.w.person_form(pid)
        form.deceased.set_active(True)
        place = form.places["death"]
        place.set_text("Gdynia")
        with patch.object(Shumate.MapSourceRegistry, "get_by_id", return_value=source):
            place.pick_on_map()
        picker = self.w.get_visible_dialog()
        pump()
        surface = next(w for w in descendants(picker) if isinstance(w, Shumate.Map))
        self.choose_map_point(surface, 54.52, 18.53)
        click(picker, "Użyj tego położenia")
        self.assertIsNone(self.s.vital(pid, "death"))
        click(form.dialog, "Zapisz")
        self.assertAlmostEqual(self.s.vital(pid, "death")["latitude"], 54.52, places=5)

    def test_shared_map_pin_fits_event_caption_and_edits_place_from_list(self):
        pid = self.s.save_person("Jan Kowalski")
        self.s.set_vital(pid, "birth", GeneDate(), Place("Łowicz", (52.1, 19.94)))
        birth = self.s.vital(pid, "birth")
        event = self.s.save_event(
            "custom", {pid: "participant"},
            title="Uroczyste rodzinne spotkanie z krewnymi z Warszawy, Gdańska i Wrocławia",
            place=Place("Łowicz", id=birth["place_id"]),
            description="Spotkanie rodzinne",
        )
        source = self.local_map_source()
        with patch.object(Shumate.MapSourceRegistry, "get_by_id", return_value=source):
            self.w.stack.set_visible_child_name("map")
        pump()
        page = self.w.map_page
        marker, = page.layer.get_markers()
        pin = marker.get_child()
        pin.popup()
        pump()
        popup = pin.get_popover()
        caption = self.w.event_caption(event)
        event_label = next(
            w for w in descendants(popup) if isinstance(w, Gtk.Label) and w.get_label() == caption
        )
        self.assertEqual(event_label.get_layout().get_line_count(), 1)
        actions = [w.get_label() for w in descendants(popup) if isinstance(w, Gtk.Button)]
        self.assertEqual(actions.count("Zmień położenie"), 1)
        self.assertEqual(actions.count("Usuń punkt"), 1)
        click(popup, caption)
        self.assertFalse(any(
            isinstance(w, Gtk.Button) and w.get_label() in ("Zmień położenie", "Usuń punkt")
            for w in descendants(popup)
        ))
        click(popup, "Wróć do listy")
        with patch.object(Shumate.MapSourceRegistry, "get_by_id", return_value=source):
            click(popup, "Zmień położenie")
        picker = self.w.get_visible_dialog()
        surface = next(w for w in descendants(picker) if isinstance(w, Shumate.Map))
        self.choose_map_point(surface, 52.13, 19.97)
        click(picker, "Użyj tego położenia")
        for eid in (birth["id"], event):
            self.assertAlmostEqual(self.s.event(eid)["latitude"], 52.13, places=5)

        marker, = page.layer.get_markers()
        pin = marker.get_child()
        pin.popup()
        pump()
        click(pin.get_popover(), "Usuń punkt")
        click(self.w.get_visible_dialog(), "Usuń punkt")
        for eid in (birth["id"], event):
            self.assertIsNone(self.s.event(eid)["latitude"])
            self.assertEqual(self.s.event(eid)["place"], "Łowicz")

    def choose_map_point(self, surface, latitude, longitude):
        x, y = surface.get_viewport().location_to_widget_coords(surface, latitude, longitude)
        gesture = next(
            c for c in surface.observe_controllers() if isinstance(c, Gtk.GestureClick)
            and c.get_propagation_phase() == Gtk.PropagationPhase.CAPTURE
        )
        gesture.emit("pressed", 1, x, y)
        gesture.emit("released", 1, x, y)

    def test_place_suggestion_and_shared_coordinates_from_forms(self):
        pid = self.s.save_person("Anna")
        self.s.set_vital(pid, "birth", GeneDate(), "Łódź")
        form = EventForm(self.w, pid).open()
        form.kind.set_selected(list(TYPES).index("baptism"))
        form.place.set_text("łó")
        click(form.place.suggestions, "Łódź · bez współrzędnych")
        form.place.latitude.set_text("""59,43'8" N""")
        form.place.longitude.set_text("19° 27′ 36″ W")
        click(form.dialog, "Zapisz")
        self.assertEqual(len(self.s.mapped_events()), 2)
        birth = self.s.vital(pid, "birth")
        self.assertAlmostEqual(birth["latitude"], 59 + 43 / 60 + 8 / 3600)
        self.assertAlmostEqual(birth["longitude"], -19.46)

    def test_person_dialog_grows_with_main_window(self):
        self.w.set_default_size(700, 500)
        pump()
        form = self.w.person_form()
        pump()
        frame = form.dialog.get_child()
        scroller = form.body.get_ancestor(Gtk.ScrolledWindow)
        adjustment = scroller.get_vadjustment()
        self.assertLessEqual(frame.get_width(), self.w.get_width())
        self.assertLessEqual(frame.get_height(), self.w.get_height())
        self.assertGreater(adjustment.get_upper(), adjustment.get_page_size())

        self.w.set_default_size(1140, 900)
        pump()
        self.assertGreater(frame.get_width(), 500)
        self.assertGreater(adjustment.get_page_size(), 610)
        click(form.dialog, "Anuluj")

    def test_first_person_edit_modal_and_cancel(self):
        self.assertTrue(self.w.get_mapped())
        self.assertTrue(self.w.empty.get_mapped())
        self.assertEqual(self.w.view, "tree")
        click(self.w.empty, "Dodaj pierwszą osobę")
        dialog = self.w.get_visible_dialog()
        self.assertIsInstance(dialog, Adw.Dialog)
        fields = [x for x in descendants(dialog) if isinstance(x, Gtk.Entry)]
        fields[0].set_text("Helena")
        fields[1].set_text("Próbna")
        click(dialog, "Zapisz")
        self.assertFalse(self.w.empty.get_visible())
        self.assertEqual(set(self.w.canvas.scene.nodes), {self.s.home})
        self.assertTrue(self.w.details.get_mapped())
        click(self.w.details, "Edytuj osobę")
        dialog = self.w.get_visible_dialog()
        next(x for x in descendants(dialog) if isinstance(x, Gtk.Entry)).set_text("Anulowana")
        click(dialog, "Anuluj")
        self.assertEqual(self.s.person(self.s.home)["given"], "Helena")
        form = self.w.person_form(self.s.home)
        form.given.set_text("Ewa")
        form.dates["birth"].mode.set_selected(1)
        form.dates["birth"].fields[0][0].set_text("1890")
        form.dates["birth"].fields[0][1].set_text("2")
        form.dates["birth"].fields[0][2].set_text("30")
        click(form.dialog, "Zapisz")
        self.assertTrue(form.error.get_visible())
        self.assertEqual(self.s.person(self.s.home)["given"], "Helena")
        form.dates["birth"].fields[0][2].set_text("")
        click(form.dialog, "Zapisz")
        self.assertEqual(self.w.canvas.card(self.s.home)[:2], ("Ewa Próbna", ["ur. luty 1890"]))

    def test_language_preference_is_applied_after_restart_without_editing_archive(self):
        self.addCleanup(set_language, get_language())
        self.w.preferences = Preferences(Path(self.temp.name) / "preferences.json")
        pid = self.s.save_person("Drzewo", "Nazwisko", "Notatki")
        self.s.set_vital(pid, "birth", GeneDate("exact", Point(1850, 5, 12)), "Miejsce")
        archive = list(self.s.db.iterdump())

        self.w.lookup_action("preferences").activate(None)
        pump()
        dialog = self.w.preferences_dialog
        self.assertEqual(dialog.get_title(), "Ustawienia")
        dialog.language.set_selected(1)
        self.assertEqual(Preferences(self.w.preferences.path).values["language"], "en")
        self.assertEqual(dialog.get_title(), "Ustawienia")
        dialog.close()
        pump()

        # Initialize another application view with the language read on startup.
        set_language(Preferences(self.w.preferences.path).values["language"])
        window = Window(self.app, self.s)
        self.addCleanup(window.destroy)
        window.preferences = Preferences(self.w.preferences.path)
        window.present()
        pump()
        self.assertEqual(window.stack.get_page(window.stack.get_child_by_name("tree")).get_title(), "Tree")
        self.assertEqual(window.canvas.card(pid)[:2], ("Drzewo Nazwisko", ["b. May 12, 1850"]))
        window.person_form(pid)
        form = window.get_visible_dialog()
        self.assertEqual(form.get_title(), "Edit person")
        self.assertTrue(any(isinstance(widget, Gtk.Entry) and widget.get_text() == "Drzewo"
                            for widget in descendants(form)))
        form.close()
        window.stack.set_visible_child_name("calendar")
        page = window.calendar_page
        page.date_entry.set_text("05/12/1850")
        page.jump()
        self.assertEqual(page.selected, date(1850, 5, 12))
        self.assertEqual(page.period.get_label(), "May 1850")
        self.assertTrue(any(isinstance(widget, Gtk.Button) and widget.get_label() == "1850 · Birth Drzewo Nazwisko"
                            for widget in descendants(page.body)))
        window.lookup_action("preferences").activate(None)
        self.assertEqual(window.preferences_dialog.get_title(), "Preferences")
        self.assertEqual(window.preferences_dialog.language.get_selected(), 1)
        window.preferences_dialog.language.set_selected(0)
        self.assertEqual(Preferences(self.w.preferences.path).values["language"], "pl")
        self.assertEqual(window.preferences_dialog.get_title(), "Preferences")
        self.assertEqual(list(self.s.db.iterdump()), archive)

    def test_tree_preferences_apply_to_colors_and_next_focus_without_editing_archive(self):
        people = [self.s.save_person(f"Osoba {index}", sex="male") for index in range(7)]
        for parent, child in zip(people, people[1:]):
            self.s.relate(child, "father", parent)
        self.s.set_vital(people[3], "death", GeneDate(), "", deceased=True)
        self.w.preferences = Preferences(Path(self.temp.name) / "preferences.json")
        self.w.changed()
        self.w.focus_person(people[2])
        canvas = self.w.canvas
        canvas.set_tree_view(TreeView.HOURGLASS)
        canvas.change_generation_depth(DESCENDANTS, -1)
        manual_depths = self.w.nav.hourglass_depths.copy()
        archive = list(self.s.db.iterdump())

        self.w.lookup_action("preferences").activate(None)
        pump()
        dialog = self.w.preferences_dialog
        rows = {key: row for key, (row, _) in dialog.rows.items()}
        living_color = canvas.person_fill(people[2], False)
        deceased_color = canvas.person_fill(people[3], False)
        self.assertNotEqual(living_color, deceased_color)
        rows["shade_deceased"].set_active(False)
        self.assertEqual(canvas.person_fill(people[3], False), living_color)
        rows["color_by_sex"].set_active(False)
        self.assertNotEqual(canvas.person_fill(people[2], False), living_color)
        self.assertEqual(canvas.person_fill(people[3], False), canvas.person_fill(people[2], False))
        rows["shade_deceased"].set_active(True)
        self.assertNotEqual(canvas.person_fill(people[3], False), canvas.person_fill(people[2], False))
        for key, value in {
            "vertical_depth": 0, "hourglass_ancestors": 1, "hourglass_descendants": 2,
            "ancestor_rings": 2, "descendant_rings": 1,
        }.items():
            rows[key].set_value(value)
        self.assertEqual(self.w.nav.hourglass_depths, manual_depths)
        self.assertEqual(self.w.nav.vertical_depth, 3)

        self.w.focus_person(people[3])
        self.assertEqual({side: depth for side, (depth, _) in canvas.scene.generations.items()},
                         {ANCESTORS: 1, DESCENDANTS: 2})
        for mode, rings in ((TreeView.ROSETTE, 2), (TreeView.DESCENDANT_ROSETTE, 1)):
            canvas.set_tree_view(mode)
            self.assertEqual(len(canvas.rosette.rings), rings)
        canvas.set_tree_view(TreeView.VERTICAL)
        canvas.draw(canvas, cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 800, 600)), 800, 600)
        self.assertEqual(set(canvas.scene.nodes), {people[3]})
        click(dialog, "Przywróć ustawienia domyślne")
        self.assertEqual(rows["vertical_depth"].get_value(), 3)
        self.assertTrue(rows["color_by_sex"].get_active())
        self.assertEqual(list(self.s.db.iterdump()), archive)

    def test_tree_palette_refreshes_when_gnome_accent_changes(self):
        style = Adw.StyleManager.get_default()
        if not hasattr(style, "get_accent_color_rgba"):
            self.skipTest("Akcent systemowy wymaga libadwaita 1.6")
        male = self.s.save_person("Jan", sex="male")
        female = self.s.save_person("Ewa", sex="female")
        unknown = self.s.save_person("Alex")
        self.w.changed()
        canvas = self.w.canvas
        palettes = []

        try:
            for accent in ("#3a944a", "#9141ac"):
                color = Gdk.RGBA()
                self.assertTrue(color.parse(accent))
                with patch.object(Adw.StyleManager, "get_accent_color_rgba", return_value=color):
                    style.notify("accent-color-rgba")
                palettes.append([
                    tuple(canvas.person_fill(pid, dark) for pid in (male, female, unknown))
                    for dark in (False, True)
                ])
        finally:
            style.notify("accent-color-rgba")

        for green, purple in zip(*palettes):
            self.assertEqual(len(set(green)), 3)
            self.assertEqual(len(set(purple)), 3)
            self.assertNotEqual(green[0], purple[0])
            self.assertNotEqual(green[1], purple[1])
            self.assertEqual(green[2], purple[2])

    def test_tree_person_colors_follow_sex_and_death_edits_in_every_view(self):
        father = self.s.save_person("Jan", sex="male")
        mother = self.s.save_person("Maria", sex="female")
        center = self.s.save_person("Alex")
        self.s.relate(center, "father", father)
        self.s.relate(center, "mother", mother)
        self.w.focus_person(center)
        self.w.changed()
        canvas = self.w.canvas
        for dark in (False, True):
            with self.subTest(dark=dark):
                base = {canvas.person_fill(pid, dark) for pid in (father, mother, center)}
                self.assertEqual(len(base), 3)

        form = self.w.person_form(center)
        form.sex.set_selected(1)
        form.deceased.set_active(True)
        click(form.dialog, "Zapisz")
        self.assertIsNone(self.s.vital(center, "death")["year"])
        for dark in (False, True):
            self.assertNotEqual(canvas.person_fill(center, dark), canvas.person_fill(mother, dark))

        self.s.set_vital(center, "birth", GeneDate("exact", Point(1900, 1, 1)), "")
        self.w.changed()

        for mode in TreeView:
            with self.subTest(mode=mode):
                canvas.set_tree_view(mode)
                surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 800, 600)
                with (
                    patch.object(canvas, "person_fill", wraps=canvas.person_fill) as person_fill,
                    patch("gnometree.ui.canvas.card_label", wraps=card_label) as card_text,
                    patch("gnometree.ui.canvas.rosette_center_caption", wraps=rosette_center_caption) as center_text,
                ):
                    canvas.draw(canvas, cairo.Context(surface), 800, 600)
                person_fill.assert_any_call(center, Adw.StyleManager.get_default().get_dark())
                if mode in (TreeView.VERTICAL, TreeView.HOURGLASS, TreeView.LIFESPAN):
                    expected = "Alex"
                    self.assertIn(expected, [call.args[1] for call in card_text.call_args_list])
                else:
                    self.assertEqual(center_text.call_args.args[1], "Alex")

        form = self.w.person_form(center)
        form.deceased.set_active(False)
        click(form.dialog, "Zapisz")
        for dark in (False, True):
            self.assertEqual(canvas.person_fill(center, dark), canvas.person_fill(mother, dark))

    def test_double_save_creates_one_person_after_validation_error(self):
        form = self.w.person_form()
        with patch.object(self.s, "save_person", side_effect=ValueError("validation")):
            save = click(form.dialog, "Zapisz")
        self.assertTrue(form.error.get_visible())
        self.assertTrue(save.get_sensitive())
        form.given.set_text("Anna")
        save.emit("clicked")
        save.emit("clicked")
        pump()
        self.assertEqual(len(self.s.people()), 1)

    def test_person_deceased_without_date(self):
        form = self.w.person_form()
        form.given.set_text("Anna")
        self.assertFalse(form.deceased.get_active())
        self.assertFalse(form.death_fields.get_visible())
        form.deceased.set_active(True)
        self.assertTrue(form.death_fields.get_visible())
        form.deceased.set_active(False)
        self.assertFalse(form.death_fields.get_visible())
        form.deceased.set_active(True)
        click(form.dialog, "Zapisz")
        pid = self.s.home
        death = self.s.vital(pid, "death")
        self.assertIsNotNone(death)
        self.assertIsNone(death["year"])
        self.assertIn("zm. data nieznana", self.w.canvas.card(pid)[1])
        self.assertIn("zm. data nieznana", self.w.person_caption(self.s.person(pid)))
        self.assertTrue(any(
            isinstance(w, Gtk.Label) and w.get_label() == "Śmierć"
            for w in descendants(self.w.details)
        ))
        form = self.w.person_form(pid)
        self.assertTrue(form.deceased.get_active())
        self.assertTrue(form.death_fields.get_visible())
        form.deceased.set_active(False)
        self.assertFalse(form.death_fields.get_visible())
        click(form.dialog, "Anuluj")
        self.assertIsNotNone(self.s.vital(pid, "death"))
        form = self.w.person_form(pid)
        form.deceased.set_active(False)
        click(form.dialog, "Zapisz")
        self.assertIsNone(self.s.vital(pid, "death"))
        self.assertNotIn("zm. data nieznana", self.w.canvas.card(pid)[1])

    def test_unchecked_death_ignores_hidden_fields(self):
        pid = self.s.save_person("Jan")
        self.s.set_vital(pid, "death", GeneDate("exact", Point(1900)), "Gdynia")
        self.w.changed(pid)
        form = self.w.person_form(pid)
        self.assertTrue(form.death_fields.get_visible())
        form.deceased.set_active(False)
        self.assertFalse(form.death_fields.get_visible())
        form.deceased.set_active(True)
        self.assertEqual(form.dates["death"].value(), GeneDate("exact", Point(1900)))
        self.assertEqual(form.places["death"].get_text(), "Gdynia")
        form.dates["death"].fields[0][0].set_text("invalid")
        form.deceased.set_active(False)
        click(form.dialog, "Zapisz")
        self.assertIsNone(self.s.vital(pid, "death"))

    def test_tree_starts_at_default_scale_and_fits_on_request(self):
        populate(self.s)
        self.w.changed()
        pump()
        canvas = self.w.canvas
        self.assertEqual(canvas.scale, DEFAULT_SCALE)
        self.assertTrue(any(canvas.oy + y * canvas.scale < 0 for _, y in canvas.scene.nodes.values()))

        click(self.w.tools, "Dopasuj drzewo")
        self.assertLess(canvas.scale, DEFAULT_SCALE)
        for x, y in canvas.scene.nodes.values():
            sx, sy = canvas.ox + x * canvas.scale, canvas.oy + y * canvas.scale
            self.assertGreater(sx - 90 * canvas.scale, 0)
            self.assertLess(sx + 90 * canvas.scale, canvas.get_width())
            self.assertGreater(sy - 38 * canvas.scale, 0)
            self.assertLess(sy + 54 * canvas.scale, canvas.get_height() - TOOLS_HEIGHT)

    def test_hourglass_view_controls_each_side_and_opens_person_cards(self):
        center = self.s.save_person("Ewa")
        ancestors = [self.s.save_person(f"Przodek {i}") for i in range(4)]
        for child, parent in zip([center, *ancestors], ancestors):
            self.s.relate(child, "father", parent)
        child = self.s.save_person("Anna")
        self.s.relate(center, "daughter", child)
        self.w.changed()
        pump()

        left, expand_left, collapse_left = self.w.generation_controls[DESCENDANTS]
        right, expand_right, collapse_right = self.w.generation_controls[ANCESTORS]
        canvas = self.w.canvas
        vertical = canvas.scene
        self.assertFalse(left.get_visible())
        self.assertFalse(right.get_visible())
        self.assertIs(self.w.tree_view.get_parent().get_child(), canvas)
        self.assertEqual(self.w.tree_view.get_halign(), Gtk.Align.END)
        self.assertEqual(self.w.tree_view.get_valign(), Gtk.Align.START)

        self.choose_tree_view("Pozioma klepsydra")
        self.assertIs(canvas.mode, TreeView.HOURGLASS)
        self.assertTrue(left.get_visible())
        self.assertTrue(right.get_visible())
        self.assertFalse(expand_left.get_sensitive())
        self.assertTrue(collapse_left.get_sensitive())
        self.assertTrue(expand_right.get_sensitive())
        self.assertNotIn((ancestors[-1], -4), canvas.scene.nodes)

        click(right, "Pokaż kolejne pokolenie przodków")
        self.assertIn((ancestors[-1], -4), canvas.scene.nodes)
        self.assertFalse(expand_right.get_sensitive())
        self.assertIn((child, 1), canvas.scene.nodes)
        click(left, "Ukryj ostatnie pokolenie potomków")
        self.assertNotIn((child, 1), canvas.scene.nodes)
        self.assertIn((ancestors[-1], -4), canvas.scene.nodes)
        self.assertFalse(collapse_left.get_sensitive())
        self.assertTrue(expand_left.get_sensitive())
        click(right, "Ukryj ostatnie pokolenie przodków")
        self.assertNotIn((ancestors[-1], -4), canvas.scene.nodes)

        x, y = canvas.scene.nodes[ancestors[0], -1]
        canvas.hit(canvas.click, 1, canvas.ox + x * canvas.scale, canvas.oy + y * canvas.scale)
        pump()
        self.assertEqual(self.w.nav.detail, ancestors[0])
        self.assertEqual(self.w.nav.center, center)

        self.choose_tree_view("Drzewo pionowe")
        self.assertIs(canvas.mode, TreeView.VERTICAL)
        self.assertEqual(canvas.scene, vertical)
        self.assertFalse(left.get_visible())
        self.assertFalse(right.get_visible())

    def test_primary_tree_click_opens_profile_and_double_click_shows_person_details(self):
        center = self.s.save_person("Jan")
        person = self.s.save_person("Anna")
        self.s.relate(center, "mother", person)
        self.w.changed()
        pump()
        canvas = self.w.canvas
        gesture = Mock()
        gesture.get_current_button.return_value = Gdk.BUTTON_PRIMARY

        for title in ("Drzewo pionowe", "Pozioma klepsydra", "Rozeta przodków", "Rozeta potomków"):
            with self.subTest(view=title):
                if title == "Rozeta potomków":
                    self.w.focus_person(person)
                    target = center
                else:
                    target = person
                self.choose_tree_view(title)
                self.w.inspect(None)
                pump()
                if canvas.rosette:
                    sector = next(s for s in canvas.rosette.rings[0] if s.person == target)
                    angle = math.tau * (sector.start + sector.end) / 2
                    x, y = 100 * math.cos(angle), 100 * math.sin(angle)
                else:
                    node = next(n for n in canvas.scene.nodes if canvas.scene.person_id(n) == target)
                    x, y = canvas.scene.nodes[node]
                coords = canvas.ox + x * canvas.scale, canvas.oy + y * canvas.scale
                self.assertEqual(canvas.target(*coords)[1], "card")
                focus, home = self.w.nav.center, self.s.home
                canvas.hit(gesture, 1, *coords)
                self.assertIsNone(self.w.get_visible_dialog())
                with patch.object(self.w, "person_detail", wraps=self.w.person_detail) as opening:
                    canvas.hit(gesture, 2, *coords)
                    canvas.hit(gesture, 3, *coords)
                    opening.assert_called_once_with(target)
                dialog = self.w.get_visible_dialog()
                self.assertEqual(dialog.get_title(), name(self.s.person(target)))
                click(dialog, "Zamknij")
                self.assertEqual(self.w.nav.detail, target)
                self.assertEqual((self.w.nav.center, self.s.home), (focus, home))

        canvas.hit(gesture, 1, canvas.ox, canvas.oy)
        pump(canvas.get_settings().get_property("gtk-double-click-time") / 1000 + 0.06)
        self.assertEqual(self.w.nav.detail, person)
        self.assertIsNone(self.w.get_visible_dialog())

        self.choose_tree_view("Drzewo pionowe")
        x, y = canvas.ox, canvas.oy
        canvas.hit(gesture, 1, x, y)
        canvas.drag_begin()
        canvas.drag_move(None, 30, 0)
        canvas.hit(gesture, 2, x, y)
        self.assertIsNone(self.w.get_visible_dialog())

    def choose_tree_view(self, title):
        self.w.tree_view_button.popup()
        pump()
        self.assertTrue(self.w.tree_view_menu.get_mapped())
        click(self.w.tree_view_menu, title)
        self.assertFalse(self.w.tree_view_menu.get_mapped())
        self.assertEqual(self.w.tree_view_button.get_tooltip_text(), f"Układ drzewa · {title}")

    def test_lifespan_view_expands_family_and_refocuses_without_editing_archive(self):
        center = self.s.save_person("Jan")
        self.s.set_vital(center, "birth", GeneDate("exact", Point(1880, 5, 1)), "")
        self.s.set_vital(center, "death", GeneDate(), "", deceased=True)
        kids = [self.s.save_person(f"Dziecko {index:02}") for index in range(10)]
        for index, person in enumerate(kids):
            self.s.relate(center, "daughter", person)
            self.s.set_vital(person, "birth", GeneDate("exact", Point(1905 + index, 5, 1)), "")
        stranger = self.s.save_person("Niespokrewniona osoba")
        self.w.changed()
        pump()
        canvas = self.w.canvas
        initial = set(canvas.scene.nodes)
        archive = tuple(self.s.db.iterdump())

        self.choose_tree_view("Oś życia osób")
        self.assertIs(canvas.mode, TreeView.LIFESPAN)
        self.assertIsNone(canvas.scene)
        self.assertEqual(set(canvas.lifespan_family.people), initial)
        self.assertNotIn(stranger, canvas.lifespan_family.people)

        def draw(width, height):
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
            canvas.draw(canvas, cairo.Context(surface), width, height)

        def coordinates(person, more=False):
            bar = next(bar for bar in canvas.lifespan_layout.bars if bar.person.person == person)
            offset, scroll = canvas.lifespan_offset
            x = bar.more_start + MORE_WIDTH / 2 if more else (bar.left + bar.right) / 2
            return offset + x, AXIS_HEIGHT + (bar.row + 0.5) * ROW_HEIGHT - scroll

        draw(900, 600)
        chart = canvas.lifespan_layout
        center_bar = next(bar for bar in chart.bars if bar.person.person == center)
        self.assertAlmostEqual(center_bar.right - center_bar.death_fade,
                               max(canvas.lifespan_people[center].evidence) * canvas.lifespan_year_width)
        draw(1100, 720)
        self.assertEqual(canvas.lifespan_layout, chart)
        primary = Mock()
        primary.get_current_button.return_value = Gdk.BUTTON_PRIMARY
        secondary = Mock()
        secondary.get_current_button.return_value = Gdk.BUTTON_SECONDARY
        sx, sy = coordinates(center, more=True)
        self.assertEqual(canvas.target(sx, sy), (center, "lifespan-more"))
        added = set(canvas.lifespan_family.hidden[center])
        canvas.hit(primary, 1, sx, sy)
        self.assertEqual(set(canvas.lifespan_family.people), initial | added)
        self.assertEqual(self.w.nav.center, center)
        self.assertTrue(self.w.nav.lifespan_revealed)

        draw(1100, 720)
        self.assertEqual(canvas.target(*coordinates(kids[0])), (kids[0], "card"))
        with patch.object(self.w, "person_detail") as profile:
            canvas.hit(primary, 1, *coordinates(kids[0]))
            pump(duration=0.55)
            profile.assert_not_called()
        self.assertEqual(self.w.nav.detail, kids[0])
        self.assertTrue(self.w.details.get_visible())
        with patch("gnometree.ui.lifespan.selection_lines", wraps=selection_lines) as lines:
            draw(1100, 720)
            self.assertEqual(lines.call_args.args[1], kids[0])
        canvas.hit(secondary, 1, *coordinates(kids[0]))
        click(canvas.pop, "Pokaż na drzewie")
        self.assertEqual(self.w.nav.center, kids[0])
        self.assertEqual(self.w.nav.lifespan_revealed, ())
        self.assertIn(center, canvas.lifespan_family.people)
        self.assertNotIn(stranger, canvas.lifespan_family.people)
        self.assertEqual(tuple(self.s.db.iterdump()), archive)

    def test_chronological_rosette_labels_use_both_sides_of_the_first_divider(self):
        center, father, grandfather, great, older = [
            self.s.save_person(person) for person in ("Anna", "Piotr", "Jan", "Michał", "Marcin")
        ]
        for person, year in zip((center, father, grandfather, great, older), (1990, 1960, 1935, 1910, 1885)):
            self.s.set_vital(person, "birth", GeneDate("exact", Point(year)), "")
        for child, parent in ((center, father), (father, grandfather), (grandfather, great), (great, older)):
            self.s.relate(child, "father", parent)
        self.w.changed()
        archive = tuple(self.s.db.iterdump())

        canvas = self.w.canvas
        self.choose_tree_view("Chronologiczna rozeta przodków")
        self.assertIs(canvas.mode, TreeView.CHRONOLOGICAL_ROSETTE)
        self.assertEqual(len(canvas.rosette.rings), 3)
        context = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1100, 850))
        with patch("gnometree.ui.canvas.centered_text") as label:
            canvas.fit()
            canvas.draw(canvas, context, 1100, 850)
        years = [(text, x, y) for _, text, x, y, *_ in [c.args for c in label.call_args_list]]
        first_decade = [(x, y) for text, x, y in years if text == "1980"]
        self.assertEqual(len(first_decade), 2)
        self.assertEqual(first_decade[0], (-first_decade[1][0], 0))
        for _, x, y in years:
            self.assertEqual(canvas.target(canvas.ox + x * canvas.scale, canvas.oy + y), (None, None))
        self.assertEqual(canvas.target(canvas.ox, canvas.oy), (center, "card"))
        click(self.w, "Pokaż kolejne pokolenie przodków")
        self.assertEqual(len(canvas.rosette.rings), 4)
        self.choose_tree_view("Rozeta przodków")
        self.assertEqual(len(canvas.rosette.rings), 3)
        self.choose_tree_view("Chronologiczna rozeta przodków")
        self.assertEqual(len(canvas.rosette.rings), 4)
        self.assertEqual(tuple(self.s.db.iterdump()), archive)

    def test_rosette_menu_and_ring_controls_open_ancestors_and_preserve_the_center(self):
        center = self.s.save_person("Ewa")
        father = self.s.save_person("Tomasz")
        ancestors = [self.s.save_person(f"Przodek {i}") for i in range(4)]
        self.s.relate(center, "father", father)
        for child, parent in zip([center, *ancestors], ancestors):
            self.s.relate(child, "mother", parent)
        self.s.set_vital(center, "birth", GeneDate("exact", Point(1901, 4, 17)), "")
        self.s.set_vital(center, "death", GeneDate("exact", Point(1980, 5, 9)), "")
        self.s.set_vital(ancestors[0], "birth", GeneDate("exact", Point(1880)), "")
        self.w.changed()
        pump()

        canvas = self.w.canvas
        self.assertEqual(self.w.tree_view_button.get_tooltip_text(), "Układ drzewa · Drzewo pionowe")
        self.choose_tree_view("Rozeta przodków")
        self.assertIs(canvas.mode, TreeView.ROSETTE)
        self.assertTrue(self.w.tree_view_choices[TreeView.ROSETTE].has_css_class("suggested-action"))
        self.assertEqual(
            [[sector.person for sector in ring if sector.person is not None] for ring in canvas.rosette.rings],
            [[father, ancestors[0]], [ancestors[1]], [ancestors[2]]],
        )
        self.assertEqual(canvas.date_lines(center), ["ur. 17 kwietnia 1901", "zm. 9 maja 1980"])
        self.assertEqual(canvas.date_lines(ancestors[0]), ["ur. 1880"])
        with (
            patch.object(canvas, "card", wraps=canvas.card) as load_card,
            patch("gnometree.ui.canvas.rosette_caption", wraps=rosette_caption) as arc,
            patch("gnometree.ui.canvas.rosette_center_caption", wraps=rosette_center_caption) as plain,
        ):
            canvas.queue_draw()
            pump()
        load_card.assert_not_called()
        self.assertEqual(plain.call_args.args[1:], ("Ewa", canvas.date_lines(center)))
        orientations = {args[1]: (args[5], kwargs["outward"]) for args, kwargs in arc.call_args_list}
        self.assertEqual(orientations["Tomasz"], (math.pi / 2, True))
        self.assertEqual(orientations["Przodek 0"], (3 * math.pi / 2, False))
        self.assertNotIn("Ewa", orientations)
        self.assertEqual(canvas.target(canvas.ox, canvas.oy), (center, "card"))
        self.assertFalse(self.w.generation_controls[DESCENDANTS][0].get_visible())
        right, expand, collapse = self.w.generation_controls[ANCESTORS]
        self.assertTrue(right.get_visible())
        self.assertTrue(expand.get_sensitive())

        click(right, "Pokaż kolejne pokolenie przodków")
        self.assertEqual(canvas.rosette.rings[-1][15].person, ancestors[3])
        self.assertFalse(expand.get_sensitive())
        self.assertEqual(canvas.target(canvas.ox, canvas.oy + 100 * canvas.scale), (father, "card"))
        y = canvas.oy - 100 * canvas.scale
        canvas.hit(canvas.click, 1, canvas.ox, y)
        pump()
        self.assertEqual(self.w.nav.detail, ancestors[0])
        self.assertEqual(self.w.nav.center, center)

        for depth in (3, 2, 1, 0):
            click(right, "Ukryj ostatnie pokolenie przodków")
            self.assertEqual(len(canvas.rosette.rings), depth)
        self.assertFalse(collapse.get_sensitive())
        self.assertTrue(expand.get_sensitive())
        self.assertEqual(canvas.target(canvas.ox, canvas.oy), (center, "card"))

        click(self.w.details, "Pokaż na drzewie")
        self.assertEqual(canvas.rosette.center, ancestors[0])
        self.assertEqual(len(canvas.rosette.rings), 3)
        self.assertFalse(expand.get_sensitive())

    def test_descendant_rosette_menu_generation_controls_and_profiles(self):
        center = self.s.save_person("Ewa")
        partners = [self.s.save_person(name) for name in ("Adam", "Marek")]
        children = [self.s.save_person(name) for name in ("Anna", "Beata", "Celina", "Dorota")]
        for partner, daughters in zip(partners, (children[:2], children[2:])):
            self.s.relate(center, "spouse", partner)
            for child in daughters:
                self.s.relate(center, "daughter", child)
                self.s.relate(partner, "daughter", child)
        person = children[0]
        for name in ("Eliza", "Franciszka", "Grażyna"):
            child = self.s.save_person(name)
            self.s.relate(person, "daughter", child)
            person = child
        self.w.changed()
        pump()

        self.choose_tree_view("Rozeta przodków")
        right, *_ = self.w.generation_controls[ANCESTORS]
        click(right, "Ukryj ostatnie pokolenie przodków")
        self.choose_tree_view("Rozeta potomków")
        canvas = self.w.canvas
        left, expand, collapse = self.w.generation_controls[DESCENDANTS]
        self.assertIs(canvas.mode, TreeView.DESCENDANT_ROSETTE)
        self.assertTrue(self.w.tree_view_choices[TreeView.DESCENDANT_ROSETTE].has_css_class("suggested-action"))
        self.assertTrue(left.get_visible())
        self.assertFalse(right.get_visible())
        self.assertEqual(len(canvas.rosette.rings), 3)
        self.assertEqual([sector.person for sector in canvas.rosette.rings[0]], children)
        self.assertEqual(canvas.target(canvas.ox, canvas.oy), (center, "card"))

        click(left, "Pokaż kolejne pokolenie potomków")
        self.assertEqual(len(canvas.rosette.rings), 4)
        self.assertEqual(canvas.rosette.rings[-1][0].person, person)
        self.assertFalse(expand.get_sensitive())
        self.assertTrue(collapse.get_sensitive())
        offset = 100 * canvas.scale / math.sqrt(2)
        canvas.hit(canvas.click, 1, canvas.ox + offset, canvas.oy + offset)
        pump()
        self.assertEqual(self.w.nav.detail, children[0])
        self.assertEqual(self.w.nav.center, center)

        click(left, "Ukryj ostatnie pokolenie potomków")
        self.assertEqual(len(canvas.rosette.rings), 3)
        self.assertTrue(expand.get_sensitive())
        self.choose_tree_view("Rozeta przodków")
        self.assertEqual(len(canvas.rosette.rings), 2)

    def test_rosette_wraps_names_and_dates_in_both_reading_directions(self):
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 800, 800)
        cr = cairo.Context(surface)
        title = "Władysława Aleksandra Żółkiewska"
        dates = ["ur. między 15 listopada 1831 a 22 grudnia 1833", "zm. 1912"]
        radii = []
        lines_by_text = {}

        def capture(_cr, line, spans, radius, angle, *, outward):
            self.assertEqual(angle, math.pi / 4)
            self.assertTrue(spans)
            text = line.layout.get_text()
            first = line.start_index
            words = text.encode()[first:first + line.length].decode()
            lines_by_text.setdefault(text, []).append(words)
            radii.append(radius)

        for outward in (False, True):
            with self.subTest(outward=outward):
                radii.clear()
                lines_by_text.clear()
                with patch("gnometree.ui.canvas.draw_arc_line", side_effect=capture):
                    self.assertTrue(rosette_caption(cr, title, dates, 296, 400, math.pi / 4, math.pi / 8,
                                                    outward=outward))

                self.assertEqual(list(lines_by_text), [title, *dates])
                self.assertGreater(len(lines_by_text[title]), 1)
                self.assertGreater(len(lines_by_text[dates[0]]), 1)
                self.assertEqual(["".join(lines) for lines in lines_by_text.values()], [title, *dates])
                self.assertGreater(min(radii), 296)
                self.assertLess(max(radii), 400)
                self.assertEqual(radii, sorted(radii, reverse=not outward))

    def test_rosette_renders_ellipsized_and_combining_unicode_labels(self):
        dates = ["ur. między 15 listopada 1831 a 22 grudnia 1833", "zm. 1912"]
        for title in ("Ż" * 200, "שָׁלוֹם 123" * 20, "Władyslaw e\u0301fi Żółkiewska"):
            with self.subTest(title=title[:24]):
                surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 800, 800)
                cr = cairo.Context(surface)
                cr.translate(400, 400)
                self.assertTrue(rosette_caption(cr, title, dates, 296, 400, math.pi / 4, math.pi / 8))
                surface.flush()
                self.assertTrue(any(surface.get_data()))

    def test_rosette_radial_labels_fit_both_dates_and_keep_the_baseline_down(self):
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 800, 800)
        cr = cairo.Context(surface)
        title = "Władysława Aleksandra Żółkiewska"
        dates = ["ur. 25 listopada 1884", "zm. 2 sierpnia 1967"]
        inner = rosette_ring_radius(MAX_ROSETTE_DEPTH - 1)
        outer = rosette_ring_radius(MAX_ROSETTE_DEPTH)
        sweep = math.tau / (1 << MAX_ROSETTE_DEPTH)

        def check_orientation(context, labels, heights, width, gap):
            matrix = context.get_matrix()
            self.assertGreater(matrix.yy, 0)
            self.assertAlmostEqual(matrix.xx * math.sin(angle), matrix.yx * math.cos(angle))
            self.assertEqual([label.get_text() for label in labels], [title, " · ".join(dates)])
            self.assertFalse(any(label.is_ellipsized() for label in labels))

        for angle in (-math.pi / 4, 3 * math.pi / 4):
            with self.subTest(angle=angle):
                with patch("gnometree.ui.canvas.draw_rosette_caption_block", side_effect=check_orientation) as draw:
                    rosette_radial_caption(cr, title, dates, inner, outer, angle, sweep)
                    draw.assert_called_once()

    def test_rosette_disables_expansion_at_the_generation_limit(self):
        person = self.s.save_person("Ewa")
        for generation in range(MAX_ROSETTE_DEPTH + 1):
            parent = self.s.save_person(f"Przodek {generation + 1}")
            self.s.relate(person, "mother", parent)
            person = parent
        self.w.changed()
        pump()
        self.choose_tree_view("Rozeta przodków")
        right, expand, collapse = self.w.generation_controls[ANCESTORS]
        initial = len(self.w.canvas.rosette.rings)
        for depth in range(initial + 1, MAX_ROSETTE_DEPTH + 1):
            self.assertTrue(expand.get_sensitive())
            click(right, "Pokaż kolejne pokolenie przodków")
            self.assertEqual(len(self.w.canvas.rosette.rings), depth)
        self.assertFalse(expand.get_sensitive())
        self.assertIn(str(MAX_ROSETTE_DEPTH), expand.get_tooltip_text())
        self.assertTrue(collapse.get_sensitive())
        click(right, "Ukryj ostatnie pokolenie przodków")
        self.assertTrue(expand.get_sensitive())

    def test_return_to_featured_person_centers_the_card_without_resetting_scale(self):
        populate(self.s)
        self.w.changed()
        parent = self.s.relatives(self.s.home)["Rodzice"][0]
        self.w.focus_person(parent)
        click(self.w.tools, "Dopasuj drzewo")
        click(self.w.tools, "Przybliż")
        canvas = self.w.canvas
        scale = canvas.scale
        self.assertNotEqual(scale, DEFAULT_SCALE)
        canvas.drag_begin()
        canvas.drag_move(None, 75, 50)
        pump()

        click(self.w.tools, "Powrót do osoby wyróżnionej")
        self.assertEqual(self.w.nav.center, self.s.home)
        self.assertEqual(canvas.scale, scale)
        self.assertEqual(
            canvas.target(canvas.get_width() / 2, (canvas.get_height() - TOOLS_HEIGHT) / 2),
            (self.s.home, "card"),
        )

    def test_tree_card_wraps_a_long_name_to_two_lines(self):
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 180, 76)
        cr = cairo.Context(surface)
        title = card_label(cr, "Katarzyna Kopycińska", 13, bold=True, lines=2)
        self.assertEqual(title.get_line_count(), 2)
        self.assertFalse(title.is_ellipsized())
        dates = [card_label(cr, date, 11) for date in ("ur. 25 listopada 1884", "zm. 2 sierpnia 1967")]
        self.assertLess(sum(label.get_pixel_size()[1] for label in (title, *dates)) + 4, 76)

    def test_tree_marker_click_panel_and_people(self):
        populate(self.s)
        self.w.changed()
        pump()
        canvas = self.w.canvas
        home = self.s.home
        family_markers = canvas.scene.hidden_siblings.keys() | canvas.scene.hidden_children.keys()
        pid = next(iter(canvas.scene.hidden - family_markers))
        x, y = canvas.scene.nodes[pid]
        sx = canvas.ox + (x + MORE_MARKER_X) * canvas.scale
        sy = canvas.oy + (y + MORE_MARKER_Y) * canvas.scale
        tooltip = Mock()
        self.assertTrue(canvas.tooltip(canvas, sx, sy, False, tooltip))
        tooltip.set_text.assert_called_once_with("Pokaż dalsze powiązania")
        canvas.hit(canvas.click, 1, sx, sy)
        pump()
        self.assertEqual(self.w.nav.center, pid)
        self.assertEqual(self.s.home, home)
        self.assertIsNone(self.w.nav.detail)
        self.w.inspect(home)
        pump()
        before = canvas.scene
        parent = self.s.relatives(home)["Rodzice"][0]
        from gnometree.family import name

        click(self.w.details, name(self.s.person(parent)))
        self.assertEqual(self.w.nav.detail, parent)
        self.assertIs(canvas.scene, before)
        self.assertEqual(self.w.nav.center, pid)
        if parent == pid:
            self.w.inspect(home)
            parent = home
        click(self.w.details, "Pokaż na drzewie")
        self.assertEqual(self.w.nav.center, parent)
        self.w.stack.set_visible_child_name("people")
        self.w.query.set_search_delay(0)
        self.w.query.set_text("1900")
        pump()
        self.assertEqual(self.w.people_list.get_row_at_index(0).person_id, home)

    def test_collapse_and_reopen_branch_without_changing_center(self):
        center, sibling, parent, child = [self.s.save_person(name) for name in ("Jan", "Ewa", "Anna", "Ola")]
        self.s.relate(center, "sister", sibling)
        self.s.relate(center, "mother", parent)
        self.s.relate(sibling, "mother", parent)
        self.s.relate(sibling, "daughter", child)
        self.w.changed()
        pump()
        canvas = self.w.canvas
        self.assertIn(child, canvas.scene.nodes)

        class RightClick:
            def get_current_button(self):
                return 3

        x, y = canvas.scene.nodes[sibling]
        canvas.hit(RightClick(), 1, canvas.ox + x * canvas.scale, canvas.oy + y * canvas.scale)
        click(canvas.pop, "Zwiń gałąź")
        self.assertEqual(set(canvas.scene.nodes), {center, sibling, parent})
        x, y = canvas.scene.nodes[sibling]
        sx = canvas.ox + (x + MORE_MARKER_X) * canvas.scale
        sy = canvas.oy + (y + MORE_MARKER_Y) * canvas.scale
        self.assertEqual(canvas.target(sx, sy), (sibling, "expand"))
        canvas.hit(canvas.click, 1, sx, sy)
        pump()
        self.assertIn(child, canvas.scene.nodes)
        self.assertEqual(self.w.nav.center, center)

    def test_show_on_tree_redefines_the_protected_line_for_branch_actions(self):
        center, partner, parent, child = [self.s.save_person(name) for name in ("Jan", "Ewa", "Anna", "Ola")]
        self.s.relate(center, "spouse", partner)
        self.s.relate(partner, "mother", parent)
        self.s.relate(center, "daughter", child)
        self.s.relate(partner, "daughter", child)
        self.w.changed()
        pump()
        canvas = self.w.canvas
        right = Mock()
        right.get_current_button.return_value = 3

        def menu(pid):
            x, y = canvas.scene.nodes[pid]
            canvas.hit(right, 1, canvas.ox + x * canvas.scale, canvas.oy + y * canvas.scale)

        self.w.inspect(partner)
        pump()
        menu(center)
        click(canvas.pop, "Zwiń boczne gałęzie")
        self.assertEqual(set(canvas.scene.nodes), {center, partner, child})
        self.assertEqual(canvas.branch_label(center), "Rozwiń boczne gałęzie")
        click(self.w.details, "Pokaż na drzewie")
        self.assertEqual(self.w.nav.center, partner)
        self.assertEqual(set(canvas.scene.nodes), {center, partner, parent, child})
        self.assertFalse(canvas.scene.collapsed)
        with patch.object(canvas, "show_menu") as show:
            menu(partner)
            menu(center)
            show.assert_not_called()

    def test_one_marker_combines_siblings_and_other_hidden_relatives(self):
        center, ancestor, sibling, grandfather, cousin = [
            self.s.save_person(name) for name in ("Anna", "Józef", "Wiktoria", "Bernard", "Edmund")
        ]
        self.s.relate(center, "father", ancestor)
        self.s.relate(ancestor, "father", grandfather)
        self.s.relate(sibling, "father", grandfather)
        self.s.relate(sibling, "son", cousin)
        self.w.changed()
        pump()
        canvas = self.w.canvas
        self.assertEqual(canvas.scene.hidden_siblings, {ancestor: {sibling}})
        self.assertEqual(canvas.scene.hidden_children, {grandfather: {sibling}})
        self.assertNotIn(sibling, canvas.scene.nodes)
        self.assertNotIn(cousin, canvas.scene.nodes)

        x, y = canvas.scene.nodes[ancestor]
        sx = canvas.ox + (x + MORE_MARKER_X) * canvas.scale
        sy = canvas.oy + (y + MORE_MARKER_Y) * canvas.scale
        tooltip = Mock()
        self.assertTrue(canvas.tooltip(canvas, sx, sy, False, tooltip))
        tooltip.set_text.assert_called_once_with("Pokaż rodzeństwo (1)")

        for index in range(7):
            child = self.s.save_person(f"Dziecko {index}")
            self.s.relate(ancestor, "son", child)
        self.w.changed()
        pump()
        self.assertEqual(len(canvas.scene.hidden_children[ancestor]), 1)
        x, y = canvas.scene.nodes[ancestor]
        sx = canvas.ox + (x + MORE_MARKER_X) * canvas.scale
        sy = canvas.oy + (y + MORE_MARKER_Y) * canvas.scale
        tooltip.reset_mock()
        self.assertTrue(canvas.tooltip(canvas, sx, sy, False, tooltip))
        tooltip.set_text.assert_called_once_with("Pokaż rodzeństwo (1) i dzieci (1)")
        before = set(canvas.scene.nodes)
        canvas.hit(canvas.click, 1, sx, sy)
        pump()
        self.assertEqual(self.w.nav.center, center)
        self.assertIn(sibling, canvas.scene.nodes)
        self.assertTrue(before < set(canvas.scene.nodes))
        self.assertNotIn(ancestor, canvas.scene.hidden_children)

        scene = canvas.scene
        smaller = cairo.ImageSurface(cairo.FORMAT_ARGB32, 600, 450)
        canvas.draw(canvas, cairo.Context(smaller), 600, 450)
        self.assertIs(canvas.scene, scene)
        canvas.queue_draw()
        pump()
        x, y = canvas.scene.nodes[ancestor]
        right_click = Mock()
        right_click.get_current_button.return_value = 3
        canvas.hit(right_click, 1, canvas.ox + x * canvas.scale, canvas.oy + y * canvas.scale)
        click(canvas.pop, "Ukryj dodane karty")
        self.assertEqual(set(canvas.scene.nodes), before)

    def test_person_editor_only_offers_unassigned_parent_roles(self):
        person = self.s.save_person("Jan")
        father = self.s.save_person("Adam", sex="male")
        mother = self.s.save_person("Ewa")
        replacement = self.s.save_person("Paweł")
        self.s.relate(father, "son", person)
        self.s.relate(person, "mother", mother)
        self.w.changed()
        form = self.w.person_form(pid=person)

        def choices():
            return {item.get_string() for item in form.action.get_model()}

        self.assertNotIn("Dodaj ojca", choices())
        self.assertNotIn("Dodaj matkę", choices())
        detach = next(
            w for w in descendants(form.related)
            if isinstance(w, Gtk.Button) and w.get_tooltip_text() == "Odłącz relację"
        )
        detach.emit("clicked")
        self.assertIn("Dodaj ojca", choices())
        self.assertNotIn("Dodaj matkę", choices())
        form.action.set_selected(form.available_actions.index("father"))
        click(form.dialog, "Wybierz osobę")
        click(self.w.get_visible_dialog(), "Paweł")
        self.assertNotIn("Dodaj ojca", choices())
        click(form.dialog, "Zapisz")
        self.assertEqual(self.s.parent_roles(person), {replacement: "father", mother: "mother"})

    def test_parent_chooser_filters_by_age_at_childbirth(self):
        child = self.s.save_person("Jan")
        self.s.set_vital(child, "birth", GeneDate("exact", Point(1950, 6, 10)), "")
        for name, day in (
            ("Za młody", Point(1935, 6, 11)),
            ("Ma 15 lat", Point(1935, 6, 10)),
            ("Ma 70 lat", Point(1879, 6, 11)),
            ("Za stary", Point(1879, 6, 10)),
        ):
            person = self.s.save_person(name, sex="male")
            self.s.set_vital(person, "birth", GeneDate("exact", day), "")
        self.s.save_person("Nieznany wiek")
        self.w.changed()

        def verify_chooser():
            chooser = self.w.get_visible_dialog()
            labels = {
                (w.get_label() or "").split(" · ", 1)[0]
                for w in descendants(chooser) if isinstance(w, Gtk.Button)
            }
            self.assertTrue({"Ma 15 lat", "Ma 70 lat", "Nieznany wiek"} <= labels)
            self.assertFalse({"Za młody", "Za stary"} & labels)
            click(chooser, "Anuluj")

        form = self.w.person_form(relation=(child, "father"))
        click(form.dialog, "Wybierz istniejącą osobę")
        verify_chooser()
        click(form.dialog, "Anuluj")
        form = self.w.person_form(pid=child)
        click(form.dialog, "Wybierz osobę")
        verify_chooser()

    def test_uncles_and_aunts_flank_the_parents_of_the_center(self):
        center = self.s.save_person("Dziecko")

        def add(anchor, relation, given, surname):
            pid = self.s.save_person(given, surname)
            self.s.relate(anchor, relation, pid)
            return pid

        father = add(center, "father", "Włodzimierz", "Gajda")
        mother = add(center, "mother", "Danuta", "Wiśniewska")
        add(father, "father", "Eugeniusz", "Gajda")
        add(father, "mother", "Alfreda", "Gajda")
        add(mother, "father", "Tadeusz", "Wiśniewski")
        add(mother, "mother", "Wanda", "Wiśniewska")
        maria = add(mother, "sister", "Maria", "Wiśniewska")
        andrzej = add(father, "brother", "Andrzej", "Gajda")
        piotr = add(mother, "brother", "Piotr", "Wiśniewski")
        for given in ("Krzysztof", "Leszek"):
            child = add(father, "son", given, "Gajda")
            self.s.relate(mother, "son", child)
        self.s.set_vital(maria, "birth", GeneDate("exact", Point(1953)), "")
        self.s.set_vital(piotr, "birth", GeneDate("exact", Point(1955)), "")
        self.w.changed()
        pump()
        nodes = self.w.canvas.scene.nodes
        row = sorted((p for p in nodes if nodes[p][1] == nodes[father][1]), key=nodes.get)
        self.assertEqual(row, [andrzej, father, mother, piotr, maria])
        self.assertEqual(self.s.spouse_pairs(), set())

    def test_existing_relation_and_shared_event_form(self):
        a, b = self.s.save_person("Jan"), self.s.save_person("Anna")
        self.w.changed(a)
        form = self.w.person_form(relation=(a, "spouse"))
        form.wedding.date.mode.set_selected(1)
        form.wedding.date.fields[0][0].set_text("1978")
        form.wedding.place.set_text("Kraków")
        form.married_surname.set_text("Nowak")
        click(form.dialog, "Wybierz istniejącą osobę")
        click(self.w.get_visible_dialog(), "Anna")
        self.assertEqual(len(self.s.people()), 2)
        self.assertEqual(self.s.relatives(a)["Małżonkowie"], [b])
        wedding = self.s.event(self.s.one("SELECT event_id FROM spouses WHERE a=?", (a,))[0])
        self.assertEqual((wedding["year"], wedding["place"]), (1978, "Kraków"))
        self.assertEqual([p["id"] for p in self.s.people("Nowak")], [b])
        f = EventForm(self.w, a).open()
        self.assertFalse(f.show_on_timeline.get_active())
        f.kind.set_selected(1)
        self.assertTrue(f.show_on_timeline.get_active())
        f.kind.set_selected(4)
        self.assertFalse(f.show_on_timeline.get_active())
        f.title.set_text("Podróż")
        f.description.get_buffer().set_text("Wspólny wyjazd do Krakowa.")
        click(f.dialog, "Dodaj uczestnika")
        click(self.w.get_visible_dialog(), "Anna")
        click(f.dialog, "Zapisz")
        eid = self.s.one("SELECT id FROM event WHERE title='Podróż'")[0]
        self.assertEqual(set(self.s.participants(eid)), {a, b})
        panel = self.w.details
        hidden = next(
            w for w in descendants(panel)
            if isinstance(w, Gtk.Label) and w.get_label() == "Wydarzenia poza linią życia"
        )
        entry = hidden.get_parent().get_next_sibling()
        click(entry, "Podróż")
        details = self.w.get_visible_dialog()
        click(details, "Edytuj wydarzenie")
        editor = self.w.get_visible_dialog()
        visibility = next(
            w for w in descendants(editor)
            if isinstance(w, Gtk.CheckButton) and w.get_label() == "Pokaż na linii życia"
        )
        self.assertFalse(visibility.get_active())
        visibility.set_active(True)
        click(editor, "Zapisz")
        self.assertTrue(self.s.event(eid)["show_on_timeline"])
        heading = next(
            w for w in descendants(panel) if isinstance(w, Gtk.Label) and w.get_label() == "Linia życia"
        )
        click(heading.get_parent().get_next_sibling(), "Podróż")
        click(self.w.get_visible_dialog(), "Anna")
        self.assertEqual(self.w.nav.detail, b)
        self.assertEqual(self.w.nav.center, a)

    def test_add_relative_buttons_follow_person_and_known_parents(self):
        root = self.s.save_person("Jan", sex="male")
        father = self.s.save_person("Tomasz", sex="male")
        self.s.relate(father, "son", root)
        self.w.changed()
        pump()
        canvas = self.w.canvas

        def press(pid, dx, dy):
            x, y = canvas.scene.nodes[pid]
            canvas.hit(canvas.click, 1, canvas.ox + (x + dx) * canvas.scale, canvas.oy + (y + dy) * canvas.scale)
            pump()

        press(root, 0, 42)
        self.assertEqual(set(canvas.relation_buttons), {
            "mother", "spouse", "brother", "sister", "son", "daughter",
        })
        self.assertGreater(canvas.relation_buttons["spouse"][0], 0)
        self.assertEqual(canvas.relation_buttons["brother"], (-109, -18))
        self.assertEqual(canvas.relation_buttons["sister"], (-109, 18))
        press(root, *canvas.relation_buttons["spouse"])
        dialog = self.w.get_visible_dialog()
        fields = [w for w in descendants(dialog) if isinstance(w, Gtk.Entry)]
        fields[0].set_text("Anna")
        click(dialog, "Zapisz")
        spouse, = self.s.relatives(root)["Małżonkowie"]
        self.assertEqual(self.s.person(spouse)["sex"], "female")

        press(spouse, 0, 42)
        self.assertLess(canvas.relation_buttons["spouse"][0], 0)
        self.assertEqual(canvas.relation_buttons["brother"], (109, -18))
        self.assertEqual(canvas.relation_buttons["sister"], (109, 18))
        for action, title in (("brother", "Dodaj brata"), ("sister", "Dodaj siostrę")):
            press(spouse, *canvas.relation_buttons[action])
            dialog = self.w.get_visible_dialog()
            self.assertEqual(dialog.get_title(), title)
            click(dialog, "Anuluj")
            press(spouse, 0, 42)

    def test_profile_orders_relatives_by_role_and_date(self):
        pid = self.s.save_person("Osoba")
        mother = self.s.save_person("Matka")
        father = self.s.save_person("Ojciec", sex="male")
        self.s.relate(pid, "mother", mother)
        self.s.relate(father, "son", pid)

        for given, when in (
            ("Bez daty ślubu", GeneDate()),
            ("Późniejsze małżeństwo", GeneDate("exact", Point(1952))),
            ("Wcześniejsze małżeństwo", GeneDate("about", Point(1950))),
        ):
            spouse = self.s.save_person(given)
            self.s.save_event("marriage", {pid: "spouse", spouse: "spouse"}, when)

        for given, when in (
            ("Bez daty narodzin", GeneDate()),
            ("Młodsze dziecko", GeneDate("exact", Point(1955, 6))),
            ("Starsze dziecko", GeneDate("exact", Point(1955, 2))),
        ):
            child = self.s.save_person(given)
            self.s.relate(pid, "daughter", child)
            self.s.set_vital(child, "birth", when, "")

        self.w.changed(pid)
        self.w.inspect(pid)
        profile = self.w.details.scroller.get_child().get_child()
        links = [
            w.get_child().get_label() for w in descendants(profile)
            if w.get_parent() == profile and w.has_css_class("person-link")
        ]
        self.assertEqual(links, [
            "Ojciec", "Matka",
            "Wcześniejsze małżeństwo", "Późniejsze małżeństwo", "Bez daty ślubu",
            "Starsze dziecko", "Młodsze dziecko", "Bez daty narodzin",
        ])

    def test_initials_use_first_given_name_and_last_part_of_birth_surname(self):
        pid = self.s.save_person("Łucja Maria", "Nowak–Żak", married_surname="Kowalska")
        self.w.changed(pid)
        pump()
        self.assertEqual(self.w.canvas.card(pid)[3], "ŁŻ")
        avatar = next(w for w in descendants(self.w.details) if isinstance(w, Adw.Avatar))
        self.assertEqual(avatar.get_text(), "Ł Ż")

    def test_profile_avatar_menu_sets_and_detaches_portrait(self):
        pid = self.s.save_person("Teresa")
        self.w.changed(pid)
        library_image = Path(self.temp.name) / "biblioteka.png"
        file_image = Path(self.temp.name) / "plik.png"
        for size, path in ((32, library_image), (24, file_image)):
            with cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size) as surface:
                surface.write_to_png(str(path))
        library_id = self.w.import_validated(str(library_image))

        def menu():
            portrait = next(
                w for w in descendants(self.w.details)
                if isinstance(w, Gtk.MenuButton) and w.get_tooltip_text() == "Zdjęcie profilowe"
            )
            portrait.popup()
            pump()
            return portrait.get_popover()

        popup = menu()
        self.assertNotIn("Odłącz", [
            w.get_label() for w in descendants(popup) if isinstance(w, Gtk.Button)
        ])
        click(popup, "Z biblioteki")
        click(self.w.get_visible_dialog(), library_image.name)
        click(self.w.get_visible_dialog(), "Zapisz")
        self.assertEqual(self.s.person(pid)["portrait"], library_id)

        click(menu(), "Odłącz")
        self.assertIsNone(self.s.person(pid)["portrait"])
        self.assertTrue(
            self.s.one("SELECT 1 FROM person_media WHERE person_id=? AND media_id=?", (pid, library_id))
        )

        with patch(
            "gnometree.ui.details.choose_file", side_effect=lambda _w, _t, picked: picked(str(file_image))
        ):
            click(menu(), "Z pliku")
        click(self.w.get_visible_dialog(), "Zapisz")
        self.assertEqual(self.w.lib.item(self.s.person(pid)["portrait"])["name"], file_image.name)

    def test_compact_profile_shows_vital_places_and_timeline_without_siblings_or_media(self):
        pid = self.s.save_person("Teresa", "Nowak")
        sibling = self.s.save_person("Jej brat")
        self.s.relate(pid, "brother", sibling)
        self.s.set_vital(pid, "birth", GeneDate("exact", Point(1940)), "Kraków")
        self.s.set_vital(pid, "death", GeneDate("exact", Point(2020)), "Gdańsk")
        self.s.save_event("baptism", {pid: "subject"}, place="Bochnia")
        spouse = self.s.save_person("Jan", "Nowak")
        witness = self.s.save_person("Świadek")
        self.s.save_event(
            "marriage", {pid: "spouse", spouse: "spouse", witness: "participant"},
            GeneDate("exact", Point(1958)), "Kraków",
        )
        child = self.s.save_person("Anna", "Nowak")
        self.s.relate(pid, "daughter", child)
        self.s.set_vital(child, "birth", GeneDate("exact", Point(1960)), "Kraków")
        self.s.save_event(
            "custom", {pid: "participant", spouse: "participant"}, GeneDate("exact", Point(1970)),
            "Gdańsk", "Przeprowadzka", "Przeprowadzka nad morze.",
            show_on_timeline=True,
        )
        photo = Path(self.temp.name) / "zdjęcie.png"
        with cairo.ImageSurface(cairo.FORMAT_ARGB32, 24, 24) as surface:
            surface.write_to_png(str(photo))
        self.w.lib.assign(self.w.import_validated(str(photo)), "person", pid)
        self.w.changed(pid)
        pump()
        panel = self.w.details
        texts = {
            w.get_label() for w in descendants(panel) if isinstance(w, (Gtk.Label, Gtk.Button))
        }
        self.assertFalse({"Profil osoby", "Rodzeństwo", "Jej brat", photo.name} & texts)
        pencil = next(
            w for w in descendants(panel)
            if isinstance(w, Gtk.Button) and w.get_tooltip_text() == "Edytuj osobę"
        )
        self.assertEqual(pencil.get_icon_name(), "document-edit-symbolic")
        actions = pencil.get_parent()
        self.assertEqual(actions.get_prev_sibling().get_label(), "Teresa Nowak")
        more, edit, focus, home = actions.observe_children()
        self.assertEqual(more.get_tooltip_text(), "Pokaż więcej")
        self.assertEqual(more.get_icon_name(), "system-search-symbolic")
        self.assertIs(edit, pencil)
        self.assertEqual(focus.get_tooltip_text(), "Pokaż na drzewie")
        self.assertIsInstance(focus.get_child(), Gtk.DrawingArea)
        self.assertEqual(home.get_tooltip_text(), "Ustaw jako osobę wyróżnioną")
        self.assertEqual(home.get_icon_name(), "user-home-symbolic")
        self.assertFalse(home.get_sensitive())
        for date, place in (("1940", "Kraków"), ("2020", "Gdańsk"), ("Data nieznana", "Bochnia")):
            self.assertTrue(any(
                isinstance(w, Gtk.Label) and w.get_label() == date
                and isinstance(w.get_next_sibling(), Gtk.Label) and w.get_next_sibling().get_label() == place
                for w in descendants(panel)
            ))
        anchor = next(
            w for w in descendants(panel) if isinstance(w, Gtk.Label) and w.get_label() == "Linia życia"
        )
        separator = anchor.get_next_sibling()
        self.assertIsInstance(separator, Gtk.Separator)
        add = separator.get_next_sibling()
        self.assertIsInstance(add, Gtk.Button)
        self.assertEqual(add.get_icon_name(), "list-add-symbolic")
        self.assertEqual(add.get_tooltip_text(), "Dodaj wydarzenie")
        self.assertIsNone(add.get_next_sibling())
        timeline = anchor.get_parent().get_next_sibling()
        expected = (
            (["1940", "Kraków"], ["Narodziny"]),
            (["1958", "Kraków"], ["Zawarcie małżeństwa", "Jan Nowak"]),
            (["1960", "Kraków"], ["Narodziny dziecka", "Anna Nowak"]),
            (["1970", "Gdańsk"], ["Przeprowadzka"]),
            (["Data nieznana", "Bochnia"], ["Chrzest", "Teresa Nowak"]),
            (["2020", "Gdańsk"], ["Śmierć"]),
        )
        for row, (date_place, caption) in zip(timeline.observe_children(), expected, strict=True):
            marker, card = row.observe_children()
            self.assertIsInstance(marker, Gtk.DrawingArea)
            metadata, title = card.observe_children()
            self.assertEqual(title.get_orientation(), Gtk.Orientation.VERTICAL)
            self.assertEqual([w.get_label() for w in metadata.observe_children()], date_place)
            self.assertEqual([w.get_label() for w in title.observe_children()], caption)
        click(timeline, "Chrzest")
        self.assertEqual(self.w.get_visible_dialog().get_title(), "Chrzest")

    def test_person_profile_header_actions(self):
        home = self.s.save_person("Jan")
        viewed = self.s.save_person("Anna")
        shared = self.s.save_event(
            "custom", {home: "participant", viewed: "participant"}, description="Wspólny wyjazd.",
        )
        self.w.changed(viewed)
        panel = self.w.details
        actions = [w for w in descendants(panel) if isinstance(w, Gtk.Button)]
        self.assertFalse(any("Usuń osobę" in (w.get_label(), w.get_tooltip_text()) for w in actions))
        plus, = [w for w in actions if w.get_tooltip_text() == "Dodaj wydarzenie"]
        self.assertIsNone(plus.get_label())
        self.assertEqual(plus.get_parent().get_first_child().get_label(), "Linia życia")
        style = Adw.StyleManager.get_default()
        previous_scheme = style.get_color_scheme()
        try:
            for theme in (Adw.ColorScheme.FORCE_LIGHT, Adw.ColorScheme.FORCE_DARK):
                style.set_color_scheme(theme)
                pump()
                self.assertTrue(plus.get_mapped())
                self.assertTrue(plus.grab_focus())
            self.assertTrue(plus.activate())
            pump(0.35)
            event = self.w.get_visible_dialog()
            self.assertEqual(event.get_title(), "Dodaj wydarzenie")
            title_label = next(w for w in descendants(event) if isinstance(w, Gtk.Label)
                               and w.get_label() == "Nazwa wydarzenia")
            title_label.get_next_sibling().set_text("Wycieczka")
            description, = [w for w in descendants(event) if isinstance(w, Gtk.TextView)]
            description.get_buffer().set_text("Wycieczka do Łodzi.")
            click(event, "Zapisz")
            saved = self.s.one("SELECT id FROM event WHERE title='Wycieczka'")[0]
            self.assertEqual(self.s.participants(saved), {viewed: "participant"})
        finally:
            style.set_color_scheme(previous_scheme)

        click(panel, "Pokaż na drzewie")
        self.assertEqual(self.w.nav.center, viewed)
        click(panel, "Ustaw jako osobę wyróżnioną")
        self.assertEqual(self.s.home, viewed)

        click(panel, "Edytuj osobę")
        editor = self.w.get_visible_dialog()
        delete = click(editor, "Usuń osobę")
        alert = self.w.get_visible_dialog()
        delete.emit("clicked")
        pump()
        self.assertEqual(self.w.get_visible_dialog(), alert)
        self.assertEqual(alert.get_heading(), "Usunąć osobę?")
        self.assertEqual(alert.get_default_response(), "cancel")
        self.assertEqual(alert.get_response_appearance("ok"), Adw.ResponseAppearance.DESTRUCTIVE)
        click(alert, "Anuluj")
        self.assertIsNotNone(self.s.person(viewed))
        self.assertEqual(self.w.get_visible_dialog(), editor)
        click(editor, "Usuń osobę")
        click(self.w.get_visible_dialog(), "Usuń")
        self.assertIsNone(self.s.person(viewed))
        self.assertEqual(self.s.participants(shared), {home: "participant"})
        self.assertIsNone(self.w.get_visible_dialog())
        self.assertIsNone(self.w.nav.detail)

    def test_person_details_gallery_timeline_and_editing(self):
        other = self.s.save_person("Jan")
        pid = self.s.save_person("Anna", notes="Notatka o Annie", sex="female")
        self.s.relate(pid, "father", other)
        self.s.save_event("baptism", {pid: "subject"}, place="Kraków")
        for i in range(12):
            self.s.save_event("custom", {pid: "participant"}, title=f"Podróż {i}", description="Wyjazd.")

        source = Path(self.temp.name)
        photo = source / "Zdjęcie.png"
        with cairo.ImageSurface(cairo.FORMAT_ARGB32, 90, 60) as surface:
            surface.write_to_png(str(photo))
        pdf = source / "Akt.pdf"
        with cairo.PDFSurface(str(pdf), 100, 200) as surface:
            cairo.Context(surface).show_page()
        for path in (photo, pdf):
            self.w.lib.assign(self.w.import_validated(str(path)), "person", pid)

        self.w.changed(pid)
        click(self.w.details, "Pokaż więcej")
        detail = self.w.person_details
        self.assertEqual(detail.pid, pid)
        self.assertEqual(detail.dialog.get_title(), "Anna")
        labels = {w.get_label() for w in descendants(detail.body) if isinstance(w, Gtk.Label)}
        self.assertTrue({"Notatka o Annie", "Relacje rodzinne", "Linia życia"} <= labels)
        tiles = {w.kind: w for w in descendants(detail.body) if isinstance(w, Thumbnail)}
        self.assertEqual(set(tiles), {"image", "pdf"})
        until = time.monotonic() + 3
        while time.monotonic() < until and any(tile.pix is None for tile in tiles.values()):
            pump()
        self.assertTrue(all(tile.pix is not None for tile in tiles.values()))
        for path in (photo, pdf):
            click(detail.body, path.name)
            preview = self.w.get_visible_dialog()
            self.assertEqual(preview.get_title(), path.name)
            click(preview, "Zamknij")
            self.assertIs(self.w.get_visible_dialog(), detail.dialog)

        click(detail.body, "Chrzest")
        event = self.w.get_visible_dialog()
        self.assertEqual(event.get_title(), "Chrzest")
        click(event, "Zamknij")
        self.assertIs(self.w.get_visible_dialog(), detail.dialog)

        self.w.set_default_size(480, 520)
        pump()
        scroller = detail.body.get_ancestor(Gtk.ScrolledWindow)
        vertical = scroller.get_vadjustment()
        horizontal = scroller.get_hadjustment()
        self.assertGreater(vertical.get_upper(), vertical.get_page_size())
        self.assertLessEqual(horizontal.get_upper(), horizontal.get_page_size())
        vertical.set_value(120)
        pump()

        for commit in (False, True):
            click(detail.header, "Edytuj osobę")
            editor = self.w.get_visible_dialog()
            given_label = next(
                w for w in descendants(editor) if isinstance(w, Gtk.Label) and w.get_label() == "Imię lub imiona"
            )
            given_label.get_next_sibling().set_text("Maria")
            click(editor, "Zapisz" if commit else "Anuluj")
            self.assertIs(self.w.get_visible_dialog(), detail.dialog)
            expected = "Maria" if commit else "Anna"
            self.assertEqual(self.s.person(pid)["given"], expected)
            self.assertEqual(detail.dialog.get_title(), expected)
            self.assertAlmostEqual(vertical.get_value(), 120, delta=1)
            for view in (detail.body, self.w.details):
                self.assertTrue(any(
                    isinstance(w, Gtk.Label) and w.get_label() == expected for w in descendants(view)
                ))

        click(detail.body, "Jan")
        self.assertIs(self.w.get_visible_dialog(), detail.dialog)
        self.assertEqual(detail.dialog.get_title(), "Jan")
        self.assertEqual(self.w.nav.detail, other)
        click(detail.header, "Zamknij")
        self.assertIsNone(self.w.person_details)

    def test_select_profile_photo_from_file(self):
        pid = self.s.save_person("Teresa")
        self.w.changed(pid)
        form = self.w.person_form(pid)
        path = Path(self.temp.name) / "portret.png"
        with cairo.ImageSurface(cairo.FORMAT_ARGB32, 32, 32) as surface:
            surface.write_to_png(str(path))

        def open_chooser():
            click(form.dialog, "Z pliku")
            chooser = next(
                w for w in Gtk.Window.list_toplevels() if isinstance(w, Gtk.FileChooserDialog)
            )
            self.assertTrue(chooser.get_mapped())
            return chooser

        open_chooser().close()
        pump()
        self.assertIsNone(form.portrait)
        chooser = open_chooser()
        selected = Gio.File.new_for_path(str(path))
        chooser.set_file(selected)
        for _ in range(20):
            pump()
            file = chooser.get_file()
            if file and file.equal(selected):
                break
        chooser.emit("response", Gtk.ResponseType.ACCEPT)
        pump()
        self.assertEqual(form.portrait, str(path))
        click(form.dialog, "Zapisz")
        mid = self.s.person(pid)["portrait"]
        self.assertEqual(self.w.lib.item(mid)["name"], path.name)

    def test_wedding_fields_in_person_relationship_editor(self):
        a = self.s.save_person("Jan")
        b = self.s.save_person("Anna")
        self.w.changed(a)
        form = self.w.person_form(a)
        form.action.set_selected(form.available_actions.index("spouse"))
        click(form.dialog, "Wybierz osobę")
        click(self.w.get_visible_dialog(), "Anna")
        wedding = form.pending_weddings[b]
        wedding.date.mode.set_selected(1)
        wedding.date.fields[0][0].set_text("1950")
        wedding.place.set_text("Opole")
        click(form.dialog, "Zapisz")
        event = self.s.event(self.s.one("SELECT event_id FROM spouses WHERE a=?", (a,))[0])
        self.assertEqual((event["year"], event["place"]), (1950, "Opole"))

    def test_crop_and_thumbnail_use_the_selected_source_pixels(self):
        pid = self.s.save_person("Anna")
        path = Path(self.temp.name) / "panorama.png"
        with cairo.ImageSurface(cairo.FORMAT_ARGB32, 800, 200) as surface:
            cr = cairo.Context(surface)
            cr.set_source_rgb(1, 0, 0)
            cr.paint()
            cr.rectangle(600, 0, 200, 200)
            cr.set_source_rgb(0, 1, 0)
            cr.fill()
            surface.write_to_png(str(path))
        original = path.read_bytes()
        self.w.changed(pid)
        form = self.w.person_form(pid)
        form.set_image(str(path))
        form.crop.zoom.set_value(2)
        pump()
        form.crop.begin()
        form.crop.move(None, 1000, 0)
        click(form.dialog, "Zapisz")
        person = self.s.person(pid)
        self.assertEqual((person["crop_x"], person["crop_zoom"]), (1, 2))
        stored = self.w.lib.path(person["portrait"])
        self.assertEqual(stored.read_bytes(), original)
        self.assertEqual(portrait_pixbuf(stored, person, 24).get_pixels()[:3], bytes([0, 255, 0]))

        self.w.stack.set_visible_child_name("media")
        pump()
        tile = next(w for w in descendants(self.w.media_page) if isinstance(w, Thumbnail))
        until = time.monotonic() + 2
        while tile.pending is not None and time.monotonic() < until:
            pump()
        self.assertIsNotNone(tile.pix)
        factor = tile.get_scale_factor()
        expected = min(tile.get_width() * factor, tile.get_height() * factor * 4)
        self.assertAlmostEqual(tile.pix.get_width(), expected, delta=1)
        cache = stored.parent / ".thumbnails" / stored.name
        self.assertEqual(len(list(cache.glob("*.png"))), 1)
        self.w.stack.set_visible_child_name("tree")
        self.w.stack.set_visible_child_name("media")
        pump()
        self.assertIs(tile, next(w for w in descendants(self.w.media_page) if isinstance(w, Thumbnail)))

    def media_thumbnails(self):
        self.w.stack.set_visible_child_name("media")
        pump()
        tiles = [w for w in descendants(self.w.media_page) if isinstance(w, Thumbnail)]
        until = time.monotonic() + 3
        while time.monotonic() < until and any(
            tile.resolution is None or tile.pending is not None for tile in tiles
        ):
            pump()
        self.assertTrue(all(tile.resolution is not None and tile.pending is None for tile in tiles))
        return {tile.path() if callable(tile.path) else tile.path: tile for tile in tiles}

    def test_pdf_thumbnails_render_first_pages_and_repair_the_cache_after_reopening(self):
        documents = {}
        for filename, size, color, pages in (
            ("pionowy.pdf", (140, 280), (1, 0, 0), 1),
            ("poziomy.pdf", (280, 140), (0, 0, 1), 2),
        ):
            source = Path(self.temp.name) / filename
            width, height = size
            with cairo.PDFSurface(str(source), width, height) as surface:
                cr = cairo.Context(surface)
                cr.set_source_rgb(*color)
                cr.rectangle(width / 4, height / 4, width / 2, height / 2)
                cr.fill()
                cr.show_page()
                if pages == 2:
                    cr.set_source_rgb(0, 1, 0)
                    cr.paint()
                    cr.show_page()
            path = self.w.lib.path(self.w.import_validated(str(source)))
            documents[path] = width / height, bytes(round(value * 255) for value in color)

        def verify_thumbnails(tiles):
            self.assertEqual(tiles.keys(), documents.keys())
            for path, (aspect, color) in documents.items():
                pix = tiles[path].pix
                self.assertIsNotNone(pix)
                width, height = pix.get_width(), pix.get_height()
                self.assertAlmostEqual(width / height, aspect, delta=0.02)
                pixels = pix.get_pixels()
                center = (height // 2) * pix.get_rowstride() + (width // 2) * pix.get_n_channels()
                self.assertEqual(pixels[center:center + 3], color)
                self.assertEqual(pixels[:3], b"\xff\xff\xff")

        initial = self.media_thumbnails()
        verify_thumbnails(initial)
        damaged = next(iter(documents))
        w, h = initial[damaged].resolution
        cache = damaged.parent / ".thumbnails" / damaged.name / f"{w}x{h}.png"
        self.assertTrue(cache.is_file())
        cache.write_bytes(b"not a PNG")

        root = self.s.root
        self.w.destroy()
        pump()
        self.s.close()
        self.s = Family(root)
        self.w = Window(self.app, self.s)
        self.w.present()
        open_pdf = Poppler.Document.new_from_file
        reads = []

        def track_open(uri, password):
            reads.append((uri, get_ident()))
            return open_pdf(uri, password)

        with patch.object(Poppler.Document, "new_from_file", side_effect=track_open):
            verify_thumbnails(self.media_thumbnails())
        self.assertEqual([uri for uri, _ in reads], [damaged.as_uri()])
        self.assertNotEqual(reads[0][1], get_ident())
        self.assertTrue(cache.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))

    def test_unreadable_pdf_in_the_library_displays_a_placeholder(self):
        source = Path(self.temp.name) / "uszkodzony.pdf"
        source.write_bytes(b"%PDF-1.7\ntruncated")
        path = self.w.lib.path(self.w.lib.import_file(source))

        tile = self.media_thumbnails()[path]
        self.assertIsNone(tile.pix)
        self.assertTrue(tile.placeholder.get_mapped())
        self.assertEqual(tile.placeholder.get_icon_name(), "image-missing-symbolic")

    def test_import_from_person_and_event_opens_linked_editor(self):
        pid = self.s.save_person("Jan")
        eid = self.s.vital(pid, "birth")["id"]
        for event in (False, True):
            source = Path(self.temp.name) / ("Akt.pdf" if event else "List.pdf")
            with cairo.PDFSurface(str(source), 100, 200 if event else 100) as surface:
                cairo.Context(surface).show_page()

            detail = self.w.event_detail(eid) if event else self.w.person_detail(pid)
            pump()
            click(detail.dialog, "Powiąż medium")
            with patch("gnometree.ui.details.choose_file", side_effect=lambda w, t, fn: fn(str(source))):
                click(self.w.get_visible_dialog(), "Z pliku")

            editor = self.w.get_visible_dialog()
            self.assertEqual(editor.get_title(), source.name)
            self.assertTrue(any(
                isinstance(w, Gtk.ToggleButton) and w.get_tooltip_text() == "Zakończ edycję" and w.get_active()
                for w in descendants(editor)
            ))
            mid = self.w.lib.items(source.name)[0]["id"]
            self.assertEqual(self.s.one("SELECT person_id FROM person_media WHERE media_id=?", (mid,))[0], pid)
            if event:
                self.assertEqual(self.s.one("SELECT event_id FROM event_media WHERE media_id=?", (mid,))[0], eid)
            click(editor, "Zamknij")
            click(self.w.get_visible_dialog(), "Zamknij")

    def test_event_import_links_selected_people(self):
        anna = self.s.save_person("Anna")
        jan = self.s.save_person("Jan")
        ewa = self.s.save_person("Ewa")
        eid = self.s.save_event(
            "custom", {jan: "participant", ewa: "participant"}, title="Wyjazd", description="Wakacje"
        )
        photo = Path(self.temp.name) / "Wyjazd.png"
        with cairo.ImageSurface(cairo.FORMAT_ARGB32, 200, 150) as surface:
            surface.write_to_png(str(photo))

        click(self.w.event_detail(eid).dialog, "Powiąż medium")
        click(self.w.get_visible_dialog(), "Z pliku")
        self.assertFalse(self.w.lib.items())
        dialog = self.w.get_visible_dialog()

        def checks():
            return {w.get_label(): w for w in descendants(dialog) if isinstance(w, Gtk.CheckButton)}

        people = checks()
        self.assertEqual(set(people), {"Jan", "Ewa"})
        self.assertTrue(all(check.get_active() for check in people.values()))
        people["Jan"].set_active(False)
        click(dialog, "Dodaj osobę")
        click(self.w.get_visible_dialog(), "Anna")
        self.assertTrue(checks()["Anna"].get_active())
        self.assertFalse(people["Jan"].get_active())
        browse = next(w for w in descendants(dialog) if isinstance(w, Gtk.Button) and w.get_label() == "Wybierz plik")
        people["Ewa"].set_active(False)
        self.assertFalse(browse.get_sensitive())
        people["Ewa"].set_active(True)
        self.assertTrue(browse.get_sensitive())
        with patch("gnometree.ui.details.choose_file", side_effect=lambda w, t, fn: fn(str(photo))):
            click(dialog, "Wybierz plik")

        mid = self.w.lib.items(event_id=eid)[0]["id"]
        links = self.s.rows("SELECT person_id FROM person_media WHERE media_id=?", (mid,))
        self.assertEqual({r[0] for r in links}, {ewa, anna})
        self.assertEqual(set(self.s.participants(eid)), {jan, ewa})

    def test_event_details_icon_actions(self):
        pid = self.s.save_person("Jan")
        eid = self.s.save_event(
            "custom", {pid: "participant"}, title="Przeprowadzka", description="Przeprowadzka do Łodzi."
        )
        detail = self.w.event_detail(eid)
        pump()
        add = click(detail.body, "Powiąż medium")
        self.assertEqual(add.get_icon_name(), "list-add-symbolic")
        self.assertEqual(add.get_prev_sibling().get_label(), "Fotografie i dokumenty")
        click(self.w.get_visible_dialog(), "Anuluj")

        edit = click(detail.header, "Edytuj wydarzenie")
        self.assertEqual(edit.get_icon_name(), "document-edit-symbolic")
        form = self.w.get_visible_dialog()
        self.assertEqual(form.get_title(), "Edytuj wydarzenie")
        click(form, "Anuluj")

        detail = self.w.event_detail(eid)
        delete = click(detail.header, "Usuń wydarzenie")
        self.assertEqual(delete.get_icon_name(), "edit-delete-symbolic")
        alert = self.w.get_visible_dialog()
        self.assertEqual(alert.get_heading(), "Usunąć wydarzenie?")
        self.assertEqual(alert.get_response_appearance("ok"), Adw.ResponseAppearance.DESTRUCTIVE)
        click(alert, "Anuluj")
        self.assertIsNotNone(self.s.event(eid))
        click(detail.header, "Usuń wydarzenie")
        click(self.w.get_visible_dialog(), "Usuń")
        self.assertIsNone(self.s.event(eid))

    def test_event_media_tiles_open_previews_and_reflect_link_changes(self):
        source = Path(self.temp.name)
        photo = source / "Rodzina.png"
        with cairo.ImageSurface(cairo.FORMAT_ARGB32, 200, 150) as surface:
            surface.write_to_png(str(photo))
        pdf = source / "Akt.pdf"
        with cairo.PDFSurface(str(pdf), 100, 200) as surface:
            cairo.Context(surface).show_page()

        pid = self.s.save_person("Jan")
        eid = self.s.vital(pid, "birth")["id"]
        photo_id = self.w.import_validated(str(photo))
        pdf_id = self.w.import_validated(str(pdf))
        for mid in (photo_id, pdf_id):
            self.w.lib.assign(mid, "person", pid)

        detail = self.w.event_detail(eid).dialog
        self.assertTrue(any(
            isinstance(w, Gtk.Label) and w.get_label() == "Brak powiązanych mediów"
            for w in descendants(detail)
        ))
        self.w.lib.assign(pdf_id, "event", eid)
        click(detail, "Zamknij")
        click(self.w.event_detail(eid).dialog, "Powiąż medium")
        click(self.w.get_visible_dialog(), photo.name)
        detail = self.w.get_visible_dialog()

        tiles = {w.kind: w for w in descendants(detail) if isinstance(w, Thumbnail)}
        self.assertEqual(set(tiles), {"image", "pdf"})
        until = time.monotonic() + 3
        while time.monotonic() < until and any(tile.pix is None for tile in tiles.values()):
            pump()
        for kind, title in (("image", photo.name), ("pdf", pdf.name)):
            self.assertIsNotNone(tiles[kind].pix)
            tile = tiles[kind].get_ancestor(Gtk.Button)
            self.assertTrue(any(
                isinstance(w, Gtk.Label) and w.get_label() == title for w in descendants(tile)
            ))
        click(detail, pdf.name)
        preview = self.w.get_visible_dialog()
        self.assertEqual(preview.get_title(), pdf.name)
        click(preview, "Edytuj medium")
        event_link = next(
            w for w in descendants(preview)
            if isinstance(w, Gtk.Button) and w.get_label() == self.w.event_caption(eid)
        )
        click(event_link.get_parent(), "Odłącz powiązanie")
        click(preview, "Zamknij")

        with patch("gnometree.ui.library.load_thumbnail", return_value=None):
            detail = self.w.event_detail(eid).dialog
            tiles = [w for w in descendants(detail) if isinstance(w, Thumbnail)]
            self.assertEqual([tile.kind for tile in tiles], ["image"])
            until = time.monotonic() + 3
            while time.monotonic() < until and not tiles[0].placeholder.get_visible():
                pump()
            self.assertTrue(tiles[0].placeholder.get_visible())
            click(detail, photo.name)
            self.assertEqual(self.w.get_visible_dialog().get_title(), photo.name)

    def test_event_media_grid_wraps_and_scrolls(self):
        pid = self.s.save_person("Jan")
        eid = self.s.vital(pid, "birth")["id"]
        source = Path(self.temp.name) / "Rodzina.png"
        for i in range(24):
            with cairo.ImageSurface(cairo.FORMAT_ARGB32, 24, 24) as surface:
                context = cairo.Context(surface)
                context.set_source_rgb(i / 24, 0, 0)
                context.paint()
                surface.write_to_png(str(source))
            mid = self.w.import_validated(str(source))
            self.w.lib.assign(mid, "person", pid)
            self.w.lib.assign(mid, "event", eid)

        self.w.set_default_size(1100, 700)
        detail = self.w.event_detail(eid).dialog
        pump()
        grid = next(w for w in descendants(detail) if isinstance(w, Gtk.FlowBox))
        scroll = grid.get_ancestor(Gtk.ScrolledWindow)
        self.assertIsNotNone(scroll)
        self.assertEqual(len([w for w in descendants(grid) if isinstance(w, Thumbnail)]), 24)

        def columns():
            return len({
                w.compute_bounds(grid)[1].get_x()
                for w in descendants(grid) if isinstance(w, Gtk.FlowBoxChild)
            })

        wide = columns()
        self.w.set_default_size(450, 550)
        pump()
        self.assertGreater(wide, columns())
        vertical = scroll.get_vadjustment()
        self.assertGreater(vertical.get_upper(), vertical.get_page_size())
        horizontal = scroll.get_hadjustment()
        self.assertLessEqual(horizontal.get_upper(), horizontal.get_page_size())

    def test_assign_media_to_events_with_linked_participants(self):
        source = Path(self.temp.name) / "akt.pdf"
        with cairo.PDFSurface(str(source), 200, 100) as surface:
            cairo.Context(surface).show_page()
        mid = self.w.import_validated(str(source))
        jan = self.s.save_person("Jan")
        ewa = self.s.save_person("Ewa")
        baptism = self.s.save_event("baptism", {ewa: "subject", jan: "participant"})
        ewa_birth = self.s.vital(ewa, "birth")["id"]
        jan_birth = self.s.vital(jan, "birth")["id"]
        medium = self.w.medium(mid).dialog
        pump()
        click(medium, "Edytuj medium")
        assign_event = next(
            w for w in descendants(medium)
            if isinstance(w, Gtk.Button) and w.get_label() == "Przypisz do wydarzenia"
        )
        self.assertFalse(assign_event.get_sensitive())

        click(medium, "Przypisz do osoby")
        click(self.w.get_visible_dialog(), "Jan")
        assign_event = click(medium, "Przypisz do wydarzenia")
        self.assertTrue(assign_event.get_sensitive())
        chooser = self.w.get_visible_dialog()
        captions = [w.get_label() for w in descendants(chooser) if isinstance(w, Gtk.Button)]
        self.assertIn(self.w.event_caption(jan_birth), captions)
        self.assertIn(self.w.event_caption(baptism), captions)
        self.assertNotIn(self.w.event_caption(ewa_birth), captions)

        search = next(w for w in descendants(chooser) if isinstance(w, Gtk.SearchEntry))
        search.set_text("Ewa")
        pump(0.25)
        captions = [w.get_label() for w in descendants(chooser) if isinstance(w, Gtk.Button)]
        self.assertNotIn(self.w.event_caption(jan_birth), captions)
        self.assertNotIn(self.w.event_caption(ewa_birth), captions)
        click(chooser, self.w.event_caption(baptism))
        self.assertEqual(
            self.s.one("SELECT event_id FROM event_media WHERE media_id=?", (mid,))[0], baptism
        )
        click(medium, "Zamknij")

        unrelated = self.w.event_detail(ewa_birth).dialog
        click(unrelated, "Powiąż medium")
        chooser = self.w.get_visible_dialog()
        self.assertTrue(any(
            isinstance(w, Gtk.Label) and w.get_label() == "Brak wyników" for w in descendants(chooser)
        ))
        click(chooser, "Anuluj")
        click(unrelated, "Zamknij")

        click(self.w.event_detail(jan_birth).dialog, "Powiąż medium")
        click(self.w.get_visible_dialog(), source.name)
        self.assertEqual(
            {eid for (eid,) in self.s.rows("SELECT event_id FROM event_media WHERE media_id=?", (mid,))},
            {baptism, jan_birth},
        )

    def test_rename_media_from_library(self):
        source = Path(self.temp.name) / "akt.pdf"
        with cairo.PDFSurface(str(source), 200, 100) as surface:
            cairo.Context(surface).show_page()
        mid = self.w.import_validated(str(source))
        pid = self.s.save_person("Teresa")
        eid = self.s.vital(pid, "birth")["id"]
        self.w.lib.assign(mid, "person", pid)
        self.w.lib.assign(mid, "event", eid)
        original_item = dict(self.w.lib.item(mid))
        stored = self.w.lib.path(mid)
        self.w.stack.set_visible_child_name("media")
        tile = next(
            w for w in descendants(self.w.media_page.cards)
            if isinstance(w, Gtk.Button) and w.get_tooltip_text() == source.name
        )
        tile.emit("clicked")
        pump()
        medium = self.w.get_visible_dialog()

        click(medium, "Edytuj medium")
        click(medium, "Zmień nazwę")
        editor = self.w.get_visible_dialog()
        field = next(w for w in descendants(editor) if isinstance(w, Gtk.Entry))
        self.assertEqual(field.get_text(), source.name)
        field.set_text("Anulowana nazwa")
        click(editor, "Anuluj")
        self.assertEqual(dict(self.w.lib.item(mid)), original_item)

        click(medium, "Zmień nazwę")
        editor = self.w.get_visible_dialog()
        field = next(w for w in descendants(editor) if isinstance(w, Gtk.Entry))
        field.set_text("  ")
        click(editor, "Zapisz")
        self.assertEqual(self.w.get_visible_dialog(), editor)
        self.assertEqual(dict(self.w.lib.item(mid)), original_item)

        new_name = "Świadectwo urodzenia Teresy"
        field.set_text(f" {new_name} ")
        field.emit("activate")
        pump()
        self.assertEqual(self.w.get_visible_dialog(), medium)
        self.assertEqual(medium.get_title(), new_name)
        self.assertEqual(dict(self.w.lib.item(mid)), original_item | {"name": new_name})
        self.assertEqual([r["id"] for r in self.w.lib.items("świadectwo")], [mid])
        self.assertEqual(self.w.lib.path(mid), stored)
        self.assertEqual(stored.read_bytes(), source.read_bytes())
        self.assertEqual(self.s.one("SELECT media_id FROM event_media WHERE event_id=?", (eid,))[0], mid)

        click(medium, "Zamknij")
        self.assertTrue(any(
            isinstance(w, Gtk.Button) and w.get_tooltip_text() == new_name
            for w in descendants(self.w.media_page.cards)
        ))

    def test_media_annotation_tooltip_and_person_hover(self):
        source = Path(self.temp.name) / "rodzina.png"
        with cairo.ImageSurface(cairo.FORMAT_ARGB32, 400, 300) as surface:
            surface.write_to_png(str(source))
        mid = self.w.import_validated(str(source))
        first = self.s.save_person("Teresa", "Nowak")
        second = self.s.save_person()
        for pid, x in ((first, 0.25), (first, 0.45), (second, 0.65)):
            self.w.lib.annotate(mid, pid, (x, 0.40, 0.10, 0.20))
        medium = self.w.medium(mid)
        pump()
        preview = medium.preview

        def coords(fraction, row=0.50):
            x, y, w, h = preview.bounds
            return round(x + w * fraction), round(y + h * row)

        def colors():
            w, h = preview.get_width(), preview.get_height()
            with cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h) as surface:
                preview.draw(preview, cairo.Context(surface), w, h)
                surface.flush()
                data = surface.get_data()
                offsets = [y * surface.get_stride() + x * 4 for x, y in map(coords, (0.30, 0.50, 0.70))]
                return [bytes(data[offset:offset + 4]) for offset in offsets]

        def hover_for(pid):
            item = next(
                w for w in descendants(medium.links)
                if isinstance(w, Gtk.Button) and w.get_label() == name(self.s.person(pid))
            )
            return next(
                c for c in item.observe_controllers() if isinstance(c, Gtk.EventControllerMotion)
            )

        normal = colors()
        first_hover = hover_for(first)
        first_hover.emit("enter", 0.0, 0.0)
        highlighted = colors()
        self.assertNotEqual(highlighted[0], normal[0])
        self.assertEqual(highlighted, [highlighted[0], highlighted[0], normal[2]])
        first_hover.emit("leave")
        self.assertEqual(colors(), normal)
        hover_for(second).emit("enter", 0.0, 0.0)
        self.assertEqual(preview.highlighted_person, second)
        self.assertNotEqual(colors()[2], normal[2])
        self.assertEqual(colors()[:2], normal[:2])

        click(medium.dialog, "Edytuj medium")
        self.assertIsNone(preview.highlighted_person)
        preview.scale_by(1.6)
        preview.start_pan()
        preview.pan_by(None, 30, -15)
        pump()
        tooltip = Mock()
        self.assertTrue(preview.annotation_tooltip(preview, *coords(0.70), False, tooltip))
        tooltip.set_text.assert_called_once_with(name(self.s.person(second)))
        self.assertFalse(preview.annotation_tooltip(preview, *coords(0.50, 0.65), False, tooltip))
        hover_for(first).emit("enter", 0.0, 0.0)
        toggle = next(w for w in descendants(medium.dialog) if isinstance(w, Gtk.CheckButton))
        toggle.set_active(False)
        self.assertFalse(preview.annotation_tooltip(preview, *coords(0.50), False, tooltip))
        hidden = colors()
        hover_for(first).emit("leave")
        self.assertEqual(colors(), hidden)

    def test_media_preview_and_editing_with_independent_annotation_visibility(self):
        source = Path(self.temp.name) / "rodzina.png"
        with cairo.ImageSurface(cairo.FORMAT_ARGB32, 200, 150) as surface:
            surface.write_to_png(str(source))
        mid = self.w.import_validated(str(source))
        person = self.s.save_person("Teresa")
        event = self.s.vital(person, "birth")["id"]
        self.w.lib.annotate(mid, person, (0.25, 0.25, 0.5, 0.5))
        self.w.lib.assign(mid, "event", event)
        medium = self.w.medium(mid)
        pump()
        dialog = medium.dialog
        preview = medium.preview
        toggle = next(w for w in descendants(dialog) if isinstance(w, Gtk.CheckButton))
        edit_actions = {
            "Zmień nazwę", "Dodaj oznaczenie", "Zmień oznaczenie", "Usuń oznaczenie",
            "Przypisz do osoby", "Przypisz do wydarzenia", "Odłącz powiązanie", "Usuń medium",
        }

        def visible_actions():
            return {
                w.get_label() or w.get_tooltip_text() for w in descendants(dialog)
                if isinstance(w, Gtk.Button) and w.get_visible()
            }

        def render():
            w, h = preview.get_width(), preview.get_height()
            with cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h) as surface:
                preview.draw(preview, cairo.Context(surface), w, h)
                surface.flush()
                return bytes(surface.get_data())

        self.assertIn("Teresa", visible_actions())
        self.assertIn(self.w.event_caption(event), visible_actions())
        self.assertFalse(edit_actions & visible_actions())
        self.assertTrue(toggle.get_active())
        with_annotations = render()
        toggle.set_active(False)
        self.assertNotEqual(render(), with_annotations)
        x, y, w, h = preview.bounds
        preview.hit(None, 1, x + w / 2, y + h / 2)
        self.assertEqual(self.w.get_visible_dialog(), dialog)

        pencil = click(dialog, "Edytuj medium")
        self.assertEqual(pencil.get_icon_name(), "document-edit-symbolic")
        self.assertTrue(edit_actions <= visible_actions())
        self.assertFalse(toggle.get_active())
        without_annotations = render()
        toggle.set_active(True)
        self.assertNotEqual(render(), without_annotations)
        toggle.set_active(False)
        click(dialog, "Dodaj oznaczenie")
        x, y, w, h = preview.bounds
        preview.begin(None, x + w / 4, y + h / 4)
        preview.update(None, w / 4, h / 4)
        self.assertIsNotNone(preview.draft)

        click(dialog, "Zakończ edycję")
        self.assertFalse(edit_actions & visible_actions())
        self.assertFalse(toggle.get_active())
        self.assertFalse(preview.mode)
        self.assertIsNone(preview.draft)
        self.assertTrue(self.s.one("SELECT 1 FROM annotation WHERE media_id=?", (mid,)))

    def test_media_layout_tracks_pdf_pages_and_available_width(self):
        source = Path(self.temp.name) / "dokument.pdf"
        with cairo.PDFSurface(str(source), 200, 300) as surface:
            surface.show_page()
            surface.set_size(300, 200)
            surface.show_page()
        self.w.set_default_size(1100, 900)
        pump()
        medium = self.w.medium(self.w.import_validated(str(source)), editing=True)
        pump()
        self.assertEqual(medium.body.get_orientation(), Gtk.Orientation.HORIZONTAL)
        click(medium.dialog, "Następna strona")
        self.assertEqual(medium.body.get_orientation(), Gtk.Orientation.VERTICAL)
        click(medium.dialog, "Poprzednia strona")
        self.assertEqual(medium.body.get_orientation(), Gtk.Orientation.HORIZONTAL)
        self.w.set_default_size(650, 900)
        pump()
        self.assertEqual(medium.body.get_orientation(), Gtk.Orientation.VERTICAL)
        self.assertTrue(medium.edit_button.get_active())

    def test_import_opens_image_editor_and_keeps_edits_in_archive(self):
        source = Path(self.temp.name) / "rodzina.png"
        with cairo.ImageSurface(cairo.FORMAT_ARGB32, 200, 100) as surface:
            cr = cairo.Context(surface)
            cr.set_source_rgb(1, 0, 0)
            cr.rectangle(0, 0, 100, 100)
            cr.fill()
            cr.set_source_rgb(0, 0, 1)
            cr.rectangle(100, 0, 100, 100)
            cr.fill()
            surface.write_to_png(str(source))

        self.w.stack.set_visible_child_name("media")
        with patch(
            "gnometree.ui.library.choose_file",
            side_effect=lambda _w, _t, picked: picked(str(source)),
        ):
            click(self.w, "Importuj")
        dialog = self.w.get_visible_dialog()
        mid = self.w.lib.items()[0]["id"]
        original = self.w.lib.path(mid)
        pid = self.s.save_person("Teresa")
        self.w.lib.portrait(pid, mid)
        aid = self.w.lib.annotate(mid, pid, (0.25, 0.125, 0.5, 0.25))
        self.w.lib.annotate(mid, pid, (0.75, 0.75, 0.25, 0.25))

        def rect():
            return tuple(self.s.one("SELECT x,y,w,h FROM annotation WHERE id=?", (aid,)))

        self.assertTrue(any(
            isinstance(w, Gtk.ToggleButton) and w.get_tooltip_text() == "Zakończ edycję"
            and w.get_active() for w in descendants(dialog)
        ))
        preview = next(w for w in descendants(dialog) if isinstance(w, Preview))
        def apply_edit(caption):
            click(dialog, caption)
            until = time.monotonic() + 2
            while not dialog.get_can_close() and time.monotonic() < until:
                pump()
            self.assertTrue(dialog.get_can_close())

        self.w.set_default_size(1100, 900)
        pump()
        layout = preview.get_ancestor(Gtk.Box)
        self.assertEqual(layout.get_orientation(), Gtk.Orientation.VERTICAL)
        apply_edit("Obróć o 90° w prawo")
        self.assertEqual(layout.get_orientation(), Gtk.Orientation.HORIZONTAL)
        self.assertEqual((preview.pic.get_width(), preview.pic.get_height()), (100, 200))
        self.assertEqual(tuple(preview.pic.get_pixels()[:3]), (255, 0, 0))
        self.assertEqual(rect(), (0.625, 0.25, 0.25, 0.5))
        click(dialog, "Kadruj")
        x, y, w, h = preview.bounds
        preview.begin(None, x + w / 4, y + h / 4)
        preview.end(None, w / 2, h / 2)
        draft = preview.draft
        self.assertIsNotNone(draft)
        self.w.set_default_size(650, 900)
        pump()
        self.assertEqual(layout.get_orientation(), Gtk.Orientation.VERTICAL)
        self.assertEqual(preview.draft, draft)
        self.w.set_default_size(1100, 900)
        pump()
        self.assertEqual(layout.get_orientation(), Gtk.Orientation.HORIZONTAL)
        self.assertEqual(preview.draft, draft)
        click(dialog, "Anuluj kadrowanie")
        apply_edit("Obróć o 90° w lewo")
        self.assertEqual(layout.get_orientation(), Gtk.Orientation.VERTICAL)
        self.assertEqual((preview.pic.get_width(), preview.pic.get_height()), (200, 100))
        self.assertEqual(rect(), (0.25, 0.125, 0.5, 0.25))

        def select_left_half():
            x, y, w, h = preview.bounds
            preview.begin(None, x, y)
            preview.end(None, w / 2, h)

        previous = self.w.lib.path(mid)
        click(dialog, "Kadruj")
        select_left_half()
        click(dialog, "Anuluj kadrowanie")
        self.assertEqual(self.w.lib.path(mid), previous)
        click(dialog, "Kadruj")
        select_left_half()
        apply_edit("Zastosuj kadr")
        self.assertEqual((preview.pic.get_width(), preview.pic.get_height()), (100, 100))
        self.assertEqual(rect(), (0.5, 0.125, 0.5, 0.25))
        self.assertEqual(self.s.one("SELECT count(*) FROM annotation")[0], 1)
        self.assertEqual(self.s.person(pid)["portrait"], mid)
        self.assertEqual(self.w.lib.import_file(source), mid)
        self.assertEqual(original.read_bytes(), source.read_bytes())

        click(dialog, "Zamknij")
        archive = Path(self.temp.name) / "archiwum.zip"
        edited = self.w.lib.path(mid)
        edited_bytes = edited.read_bytes()
        backup.backup(self.s, archive)
        self.w.lib.remove(mid)
        self.assertFalse(edited.exists())
        self.assertFalse(original.exists())
        backup.restore(self.s, archive)
        self.assertEqual(self.w.lib.path(mid).read_bytes(), edited_bytes)
        self.assertEqual(original.read_bytes(), source.read_bytes())

    def test_photo_tag_navigation_and_pdf_preview(self):
        pid = self.s.save_person("Teresa")
        self.w.changed()
        self.w.stack.set_visible_child_name("media")
        path = Path(self.temp.name) / "rodzina.png"
        with cairo.ImageSurface(cairo.FORMAT_ARGB32, 200, 100) as surface:
            cr = cairo.Context(surface)
            cr.set_source_rgb(0.5, 0.2, 0.3)
            cr.paint()
            surface.write_to_png(str(path))
        mid = self.w.import_validated(str(path))
        path.unlink()
        d = MediaDialog(self.w, mid).open()
        pump()
        v = d.preview
        fitted_width = v.bounds[2]
        zoom_in = click(d.dialog, "Przybliż")
        self.assertEqual(zoom_in.get_icon_name(), "zoom-in-symbolic")
        controls = zoom_in.get_parent()
        positioned, bounds = controls.compute_bounds(v)
        self.assertTrue(positioned)
        self.assertAlmostEqual(
            bounds.get_x() + bounds.get_width() + controls.get_margin_end(), v.get_width()
        )
        self.assertAlmostEqual(
            bounds.get_y() + bounds.get_height() + controls.get_margin_bottom(), v.get_height()
        )
        x, y, w, h = v.bounds
        self.assertGreater(w, fitted_width)
        click(d.dialog, "Edytuj medium")
        self.assertFalse(any(w.get_tooltip_text() == "Dodaj oznaczenie" for w in descendants(d.links)))
        click(d.dialog, "Przypisz do osoby")
        click(self.w.get_visible_dialog(), "Teresa")
        click(d.dialog, "Dodaj oznaczenie")
        x, y, w, h = v.bounds
        v.begin(None, x + 0.1 * w, y + 0.1 * h)
        v.end(None, 0.3 * w, 0.4 * h)
        pump()
        self.assertEqual(self.w.get_visible_dialog(), d.dialog)
        rect = self.s.one("SELECT * FROM annotation WHERE media_id=?", (mid,))
        for key, n in (("x", 0.1), ("y", 0.1), ("w", 0.3), ("h", 0.4)):
            self.assertAlmostEqual(rect[key], n)

        click(d.dialog, "Zmień oznaczenie")
        self.assertEqual(v.edit_id, rect["id"])
        click(d.dialog, "Przeciągnij prostokąt · Anuluj oznaczanie")

        click(d.dialog, "Przybliż")
        x, y, w, h = v.bounds
        v.begin(None, x + 0.2 * w, y + 0.25 * h)
        v.update(None, 0, 30)
        pump()
        self.assertGreater(v.bounds[1], y)
        x, y, w, h = v.bounds
        v.hit(None, 1, x + 0.2 * w, y + 0.25 * h)
        self.assertEqual(self.w.get_visible_dialog(), d.dialog)

        v.begin(None, x + 0.2 * w, y + 0.2 * h)
        v.hit(None, 1, x + 0.2 * w, y + 0.2 * h)
        pump()
        self.assertEqual(self.w.nav.detail, pid)
        self.assertEqual(self.w.view, "tree")
        doc = Path(self.temp.name) / "akt.pdf"
        with cairo.PDFSurface(str(doc), 200, 100) as surface:
            cr = cairo.Context(surface)
            for _ in range(2):
                cr.show_text("Przyklad")
                cr.show_page()
        pdf = self.w.import_validated(str(doc))
        eid = self.s.vital(pid, "birth")["id"]
        self.w.lib.assign(pdf, "person", pid)
        self.w.lib.assign(pdf, "event", eid)
        details = self.w.event_detail(eid)
        click(details.dialog, "akt.pdf")
        d = self.w.get_visible_dialog()
        self.assertEqual(d.get_title(), "akt.pdf")
        self.assertTrue(
            any(isinstance(w, Gtk.Label) and w.get_label() == "1 / 2" for w in descendants(d))
        )
        v = next(w for w in descendants(d) if isinstance(w, Preview))
        fitted_width = v.bounds[2]
        click(d, "Przybliż")
        self.assertGreater(v.bounds[2], fitted_width)
        click(d, "Następna strona")
        self.assertEqual(v.page, 1)
        self.assertGreater(v.bounds[2], fitted_width)
        fit = click(d, "Dopasuj")
        self.assertEqual(fit.get_icon_name(), "zoom-fit-best-symbolic")
        self.assertAlmostEqual(v.bounds[2], fitted_width)
        zoom_out = click(d, "Oddal")
        self.assertEqual(zoom_out.get_icon_name(), "zoom-out-symbolic")
        self.assertLess(v.bounds[2], fitted_width)

        click(d, "Edytuj medium")
        for start in (0.1, 0.5):
            click(d, "Dodaj oznaczenie")
            x, y, w, h = v.bounds
            v.begin(None, x + start * w, y + 0.1 * h)
            v.end(None, 0.2 * w, 0.3 * h)
            pump()
        self.assertEqual([(a["person_id"], a["page"]) for a in v.page_annotations()], [(pid, 1)] * 2)
        click(d, "Poprzednia strona")
        self.assertEqual(list(v.page_annotations()), [])
        click(d, "Zmień oznaczenie")
        self.assertEqual(v.page, 1)
        self.assertTrue(v.mode)
        click(d, "Usuń oznaczenie")
        self.assertEqual(len(list(v.page_annotations())), 1)
        self.assertFalse(v.mode)
        d.close()

    def test_themes_and_new_relative_on_tree(self):
        a = self.s.save_person("Barbara")
        self.w.changed()
        f = self.w.person_form(relation=(a, "mother"))
        f.given.set_text("Alicja")
        click(f.dialog, "Zapisz")
        parent = self.s.relatives(a)["Rodzice"][0]
        self.assertIn(parent, self.w.canvas.scene.nodes)
        for scheme in (
            Adw.ColorScheme.FORCE_DARK,
            Adw.ColorScheme.FORCE_LIGHT,
            Adw.ColorScheme.DEFAULT,
        ):
            Adw.StyleManager.get_default().set_color_scheme(scheme)
            pump()
