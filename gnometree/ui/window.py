import math
import os
from pathlib import Path
from threading import Thread

from ..documents import Documents
from ..dates import GeneDate
from ..family import TYPES, name
from ..i18n import gettext as tr
from ..media import Library, file_type
from ..preferences import Preferences
from ..tree import ANCESTORS, DESCENDANTS, MAX_ROSETTE_DEPTH, Navigation
from ..web_export import export_zip
from .calendar import CalendarPage
from .canvas import TreeCanvas, TreeView, ink, rounded
from .details import Details, EventDetails, PersonDetails
from .forms import PersonForm
from .gtk import Adw, GdkPixbuf, Gio, GLib, Gtk, Pango, Poppler
from .library import MediaDialog, MediaPage
from .map import EventMap
from .patches import ExportDialog, show_patch
from .preferences import PreferencesDialog
from .widgets import ERRORS, box, button, choose_file, clear, label, scroll


TREE_VIEW_LABELS = {
    TreeView.VERTICAL: "Drzewo pionowe",
    TreeView.HOURGLASS: "Pozioma klepsydra",
    TreeView.ROSETTE: "Rozeta przodków",
    TreeView.DESCENDANT_ROSETTE: "Rozeta potomków",
    TreeView.CHRONOLOGICAL_ROSETTE: "Chronologiczna rozeta przodków",
    TreeView.LIFESPAN: "Oś życia osób",
}


def motif(area, cr, w, h):
    dark = Adw.StyleManager.get_default().get_dark()
    green = "98dbb1" if dark else "32734f"
    pale = "344d3e" if dark else "e3eee1"
    cr.translate(w / 2, h / 2)
    cr.set_line_width(2)
    ink(cr, green)
    for x in (-33, 33):
        cr.move_to(x, -23)
        cr.line_to(x, -3)
        cr.line_to(0, -3)
        cr.line_to(0, 20)
        cr.stroke()
    for x, y in ((-33, -25), (33, -25), (0, 23)):
        rounded(cr, x - 21, y - 13, 42, 27, 6)
        ink(cr, pale)
        cr.fill_preserve()
        ink(cr, green)
        cr.stroke()
        cr.arc(x - 9, y, 4, 0, 6.29)
        cr.fill()
        cr.move_to(x, y - 2)
        cr.line_to(x + 12, y - 2)
        cr.move_to(x, y + 3)
        cr.line_to(x + 8, y + 3)
        cr.stroke()


def tree_view_icon(area, cr, width, height, mode):
    color = area.get_color()
    cr.set_source_rgba(color.red, color.green, color.blue, color.alpha)
    cr.translate(width / 2, height / 2)
    cr.set_line_width(1.6)
    if mode is TreeView.LIFESPAN:
        for x, y, length in ((-9, -6, 12), (-3, 0, 12), (-7, 6, 10)):
            cr.move_to(x, y)
            cr.line_to(x + length, y)
        cr.stroke()
        return
    if mode is TreeView.CHRONOLOGICAL_ROSETTE:
        for radius in (6, 10):
            cr.new_sub_path()
            cr.arc(0, 0, radius, 0, math.tau)
        cr.move_to(0, -4)
        cr.line_to(0, 0)
        cr.line_to(3, 1.5)
        cr.stroke()
        return
    if mode in (TreeView.ROSETTE, TreeView.DESCENDANT_ROSETTE):
        for radius in (5.8, 10):
            cr.new_sub_path()
            cr.arc(0, 0, radius, 0, math.tau)
        for x, y in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            cr.move_to(5.8 * x, 5.8 * y)
            cr.line_to(10 * x, 10 * y)
        cr.stroke()

        direction = -1 if mode is TreeView.ROSETTE else 1
        cr.move_to(0, -3.2 * direction)
        cr.line_to(0, 3.2 * direction)
        cr.move_to(-2.5, 0.6 * direction)
        cr.line_to(0, 3.2 * direction)
        cr.line_to(2.5, 0.6 * direction)
        cr.stroke()
        return
    if mode is TreeView.HOURGLASS:
        # Point the two parent nodes to the right for the horizontal layout.
        cr.rotate(math.pi / 2)
    cr.move_to(-7, -4)
    cr.line_to(-7, 0)
    cr.line_to(7, 0)
    cr.line_to(7, -4)
    cr.move_to(0, 0)
    cr.line_to(0, 4)
    cr.stroke()
    for x, y in ((-7, -7), (7, -7), (0, 7)):
        rounded(cr, x - 3, y - 3, 6, 6, 1.2)
        cr.fill()


class Window(Adw.ApplicationWindow):
    def __init__(self, app, store, demo=False, *, document=None):
        super().__init__(
            application=app,
            title="GnomeTree" + (" · Demo" if demo else ""),
            default_width=1140,
            default_height=760,
        )
        self.document = document
        self.preferences = app.preferences if hasattr(app, "preferences") else Preferences()
        self.preferences_dialog = None
        self.person_details = None
        self.closing_document = False
        self.pending_confirmation = None
        self.save_prompt = None
        self.choosing_save_path = False
        self.choosing_open_path = False
        self.document_menu = Gio.Menu()
        actions = []
        if document is not None:
            actions = [
                ("new", tr("Nowy dokument"), lambda: app.open_document()),
                ("open", tr("Otwórz dokument…"), self.open_document),
                ("create-patch", tr("Utwórz patch…"), lambda: self.guarded(lambda: ExportDialog(self).open())),
                ("apply-patch", tr("Aplikuj patch…"), self.choose_patch),
                ("save", tr("Zapisz"), self.save_document),
                ("save-as", tr("Zapisz jako…"), lambda: self.save_document(save_as=True)),
            ]
            self.connect("close-request", self.close_document)
        elif demo:
            self.connect("close-request", lambda *_: self.document_dialog_pending)
            actions = [("save-as", tr("Zapisz jako…"), self.save_demo)]
        actions.append(("preferences", tr("Ustawienia…"), self.show_preferences))
        for action, title, fn in actions:
            a = Gio.SimpleAction.new(action, None)
            a.connect("activate", lambda _a, _v, f=fn: f())
            self.add_action(a)
            self.document_menu.append(title, "win." + action)
        export = Gio.Menu()
        export.append(tr("Pobierz ZIP"), "win.download-zip")
        action = Gio.SimpleAction.new("download-zip", None)
        action.connect("activate", lambda *_: self.download_zip())
        self.add_action(action)
        self.document_menu.append_submenu(tr("Eksport"), export)
        if document is not None:
            recent = Gio.SimpleAction.new("open-recent", GLib.VariantType.new("ay"))
            recent.connect("activate", self.open_recent)
            self.add_action(recent)
            self.document_menu.append_submenu(tr("Ostatnio otwierane"), app.recent_menu)
        self.build_document_view(store, demo=demo)

    def show_preferences(self):
        if self.preferences_dialog is None:
            self.preferences_dialog = PreferencesDialog(self)
            self.preferences_dialog.connect("closed", self.preferences_closed)
        self.preferences_dialog.present(self)

    def preferences_closed(self, _dialog):
        self.preferences_dialog = None

    def initialize_tree_depths(self):
        values = self.preferences.values
        self.nav.vertical_depth = values["vertical_depth"]
        self.nav.hourglass_depths = {
            ANCESTORS: values["hourglass_ancestors"],
            DESCENDANTS: values["hourglass_descendants"],
        }
        self.nav.rosette_depth = values["ancestor_rings"]
        self.nav.chronological_rosette_depth = values["ancestor_rings"]
        self.nav.descendant_rosette_depth = values["descendant_rings"]

    def build_document_view(self, store, *, demo=False):
        self.store = store
        self.lib = Library(store)
        self.nav = Navigation(store.home)
        self.initialize_tree_depths()
        self.toasts = Adw.ToastOverlay()
        frame = Adw.ToolbarView()
        self.toasts.set_child(frame)
        self.stack = Adw.ViewStack(hexpand=True, vexpand=True)
        header = Adw.HeaderBar()
        self.document_title = label("GnomeTree · Demo" if demo else "GnomeTree", "heading")
        self.document_title.set_max_width_chars(26)
        self.document_title.set_ellipsize(Pango.EllipsizeMode.END)
        header.pack_start(self.document_title)
        switcher = Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        header.set_title_widget(switcher)
        if self.document_menu.get_n_items():
            header.pack_end(
                Gtk.MenuButton(
                    icon_name="open-menu-symbolic", menu_model=self.document_menu, tooltip_text=tr("Menu GnomeTree")
                )
            )
        frame.add_top_bar(header)
        panes = Gtk.Paned(
            orientation=Gtk.Orientation.HORIZONTAL,
            shrink_start_child=False,
            shrink_end_child=False,
            resize_end_child=False,
            resize_start_child=True,
        )
        panes.set_start_child(self.stack)
        self.details = Details(self)
        panes.set_end_child(self.details)
        self.details.set_visible(False)
        frame.set_content(panes)
        self.stack.add_titled_with_icon(self.tree_page(), "tree", tr("Drzewo"), "view-grid-symbolic")
        self.stack.add_titled_with_icon(self.people_page(), "people", tr("Osoby"), "system-users-symbolic")
        self.map_page = EventMap(self)
        self.stack.add_titled_with_icon(self.map_page, "map", tr("Mapa"), "mark-location-symbolic")
        self.media_page = MediaPage(self)
        self.stack.add_titled_with_icon(self.media_page, "media", tr("Media"), "folder-pictures-symbolic")
        self.calendar_page = CalendarPage(self)
        self.stack.add_titled_with_icon(self.calendar_page, "calendar", tr("Kalendarz"), "x-office-calendar-symbolic")
        self.stack.connect("notify::visible-child-name", self.switched)
        self.set_content(self.toasts)
        self.changed()

    @property
    def view(self):
        return self.stack.get_visible_child_name()

    def tree_page(self):
        page = box(spacing=0)
        bar = box(False, 10, 14)
        titles = box(spacing=1)
        titles.set_hexpand(True)
        titles.append(label(tr("Drzewo genealogiczne"), "title-2"))
        self.tree_sub = label("", "dim-label")
        self.tree_sub.set_ellipsize(Pango.EllipsizeMode.END)
        titles.append(self.tree_sub)
        bar.append(titles)
        self.tree_add = button(tr("Dodaj osobę"), lambda: self.person_form(), "suggested-action")
        self.tree_add.set_valign(Gtk.Align.CENTER)
        bar.append(self.tree_add)
        page.append(bar)
        self.canvas = TreeCanvas(self)
        surface = Gtk.Overlay(vexpand=True)
        surface.set_child(self.canvas)
        self.empty = box(spacing=9)
        self.empty.set_valign(Gtk.Align.CENTER)
        self.empty.set_halign(Gtk.Align.CENTER)
        picture = Gtk.DrawingArea(height_request=100)
        picture.set_draw_func(motif)
        self.empty.append(picture)
        for text, style in (
            (tr("Twoje drzewo rodzinne"), "title-1"),
            (tr("Zacznij od siebie lub bliskiej osoby."), "dim-label"),
        ):
            caption = label(text, style)
            caption.set_halign(Gtk.Align.CENTER)
            self.empty.append(caption)
        first = button(tr("Dodaj pierwszą osobę"), lambda: self.person_form(), "suggested-action")
        first.set_halign(Gtk.Align.CENTER)
        first.set_margin_top(10)
        self.empty.append(first)
        surface.add_overlay(self.empty)
        self.tree_view = box(False, 0, 12)
        self.tree_view.set_halign(Gtk.Align.END)
        self.tree_view.set_valign(Gtk.Align.START)
        self.tree_view.add_css_class("overlay-tools")
        self.tree_view_button = Gtk.MenuButton(direction=Gtk.ArrowType.LEFT, css_classes=["flat", "image-button"])
        self.tree_view_icon = Gtk.DrawingArea(content_width=24, content_height=24)
        self.tree_view_button.set_child(self.tree_view_icon)
        self.tree_view_menu = Gtk.Popover()
        choices = box(False, 4, 4)
        self.tree_view_choices = {}
        for mode, title in TREE_VIEW_LABELS.items():
            option = Gtk.Button(css_classes=["flat", "image-button"], tooltip_text=tr(title))
            icon = Gtk.DrawingArea(content_width=24, content_height=24)
            icon.set_draw_func(tree_view_icon, mode)
            option.set_child(icon)
            option.update_property([Gtk.AccessibleProperty.LABEL], [tr(title)])
            option.connect("clicked", self.switch_tree_view, mode)
            choices.append(option)
            self.tree_view_choices[mode] = option
        self.tree_view_menu.set_child(choices)
        self.tree_view_button.set_popover(self.tree_view_menu)
        self.tree_view.append(self.tree_view_button)
        self.update_tree_view_button()
        surface.add_overlay(self.tree_view)
        self.tools = box(False, 2, 12)
        self.tools.set_halign(Gtk.Align.CENTER)
        self.tools.set_valign(Gtk.Align.END)
        self.tools.add_css_class("overlay-tools")
        for title, icon, fn in (
            (
                tr("Powrót do osoby wyróżnionej"),
                "go-home-symbolic",
                lambda: self.focus_person(self.store.home),
            ),
            (tr("Oddal"), "zoom-out-symbolic", lambda: self.canvas.scale_by(1 / 1.2)),
            (tr("Przybliż"), "zoom-in-symbolic", lambda: self.canvas.scale_by(1.2)),
            (tr("Dopasuj drzewo"), "zoom-fit-best-symbolic", self.canvas.fit),
        ):
            self.tools.append(button(title, fn, "flat", icon))
        surface.add_overlay(self.tools)
        self.generation_controls = {}
        for direction, side, relatives in (
            (DESCENDANTS, Gtk.Align.START, tr("potomków")),
            (ANCESTORS, Gtk.Align.END, tr("przodków")),
        ):
            controls = box(spacing=2, margin=12)
            controls.set_halign(side)
            controls.set_valign(Gtk.Align.CENTER)
            controls.add_css_class("overlay-tools")
            buttons = []
            for step, icon, title in (
                (1, "list-add-symbolic", tr("Pokaż kolejne pokolenie {relatives}").format(relatives=relatives)),
                (-1, "list-remove-symbolic", tr("Ukryj ostatnie pokolenie {relatives}").format(relatives=relatives)),
            ):
                action = button(
                    title, lambda d=direction, s=step: self.canvas.change_generation_depth(d, s),
                    "flat", icon,
                )
                action.update_property([Gtk.AccessibleProperty.LABEL], [title])
                controls.append(action)
                buttons.append(action)
            self.generation_controls[direction] = (controls, *buttons)
            surface.add_overlay(controls)
        page.append(surface)
        return page

    def switch_tree_view(self, _button, mode):
        self.tree_view_menu.popdown()
        self.canvas.set_tree_view(mode)
        self.update_tree_view_button()
        self.tree_heading()

    def update_tree_view_button(self):
        mode = self.canvas.mode
        title = tr("Układ drzewa · {layout}").format(layout=tr(TREE_VIEW_LABELS[mode]))
        self.tree_view_button.set_tooltip_text(title)
        self.tree_view_button.update_property([Gtk.AccessibleProperty.LABEL], [title])
        self.tree_view_icon.set_draw_func(tree_view_icon, mode)
        self.tree_view_icon.queue_draw()
        for choice, option in self.tree_view_choices.items():
            if choice is mode:
                option.remove_css_class("flat")
                option.add_css_class("suggested-action")
            else:
                option.remove_css_class("suggested-action")
                option.add_css_class("flat")

    def update_generation_controls(self, generations):
        for direction, (_, expand, collapse) in self.generation_controls.items():
            depth, can_expand = generations.get(direction, (0, False))
            expand.set_sensitive(can_expand)
            collapse.set_sensitive(depth > 0)
            if direction == ANCESTORS:
                at_limit = (
                    self.canvas.mode in (TreeView.ROSETTE, TreeView.CHRONOLOGICAL_ROSETTE)
                    and depth == MAX_ROSETTE_DEPTH
                )
                title = (tr("Osiągnięto limit rozety · {count} pokoleń przodków").format(count=MAX_ROSETTE_DEPTH)
                         if at_limit else tr("Pokaż kolejne pokolenie przodków"))
                expand.set_tooltip_text(title)
                expand.update_property([Gtk.AccessibleProperty.LABEL], [title])

    def people_page(self):
        page = box(spacing=4)
        top = box(False, 8, 14)
        self.query = Gtk.SearchEntry(placeholder_text=tr("Imię, nazwisko lub data…"), hexpand=True)
        self.query.connect("search-changed", lambda *_: self.people_refresh())
        top.append(self.query)
        top.append(button(tr("Dodaj osobę"), lambda: self.person_form(), "suggested-action"))
        page.append(top)
        self.people_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.people_list.add_css_class("boxed-list")
        self.people_list.connect("row-activated", lambda _w, row: self.inspect(row.person_id))
        container = box(margin=16)
        container.append(self.people_list)
        self.more_people = button(
            tr("Pokaż więcej osób"), lambda: self.people_refresh(self.people_limit + 100)
        )
        container.append(self.more_people)
        page.append(scroll(container))
        return page

    def person_caption(self, p):
        dates = []
        for kind, prefix in (("birth", tr("ur.")), ("death", tr("zm."))):
            row = self.store.vital(p["id"], kind)
            if row and (row["year"] is not None or kind == "death"):
                dates.append(prefix + " " + (str(GeneDate.from_row(row)) or tr("data nieznana")))
        return " · ".join([name(p), *dates])

    def people_refresh(self, limit=100):
        clear(self.people_list)
        self.people_limit = limit
        matches = self.store.people(self.query.get_text())
        self.more_people.set_visible(len(matches) > limit)
        for p in matches[:limit]:
            row = Adw.ActionRow(title=name(p), activatable=True)
            row.set_use_markup(False)
            caption = self.person_caption(p).partition(" · ")[2]
            row.set_subtitle(caption)
            row.person_id = p["id"]
            row.add_prefix(Adw.Avatar.new(36, name(p), True))
            row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
            self.people_list.append(row)
        self.people_list.set_placeholder(label(tr("Brak osób spełniających kryteria"), "dim-label"))

    def switched(self, *_args):
        if self.view == "people":
            self.people_refresh()
        elif self.view == "map":
            self.map_page.refresh()
        elif self.view == "media":
            self.media_page.refresh()
            self.inspect(None)
        elif self.view == "calendar":
            self.calendar_page.refresh()
            self.inspect(None)
        if self.nav.detail:
            self.details.render(self.nav.detail)

    def event_caption(self, eid):
        e = self.store.event(eid)
        names = ", ".join(name(self.store.person(pid)) for pid in self.store.participants(eid))
        return " · ".join(
            filter(None, (e["title"] or tr(TYPES[e["type"]]), str(GeneDate.from_row(e)), names))
        )

    def find_events(self, q, *, media_id):
        items = [(eid, self.event_caption(eid)) for eid in self.lib.eligible_events(media_id)]
        return [(eid, t) for eid, t in items if q.casefold() in t.casefold()]

    def guarded(self, fn):
        try:
            return fn()
        except ERRORS as exc:
            self.toasts.add_toast(Adw.Toast.new(str(exc)))

    def import_validated(self, path, expected=None):
        with open(path, "rb") as f:
            kind = file_type(f.read(16))
        if expected and expected != kind:
            raise ValueError(tr("Wybierz plik graficzny."))
        if kind == "pdf":
            doc = Poppler.Document.new_from_file(Path(path).absolute().as_uri(), None)
            if doc.get_n_pages() < 1:
                raise ValueError(tr("Dokument nie ma stron."))
        else:
            GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 128, 128, True)
        return self.lib.import_file(path)

    def inspect(self, pid):
        self.nav.inspect(pid)
        self.details.set_visible(pid is not None)
        if pid is not None:
            self.details.render(pid)
        self.canvas.queue_draw()

    def open_profile(self, pid):
        if self.person_details is not None:
            self.person_detail(pid)
            return
        if self.view == "media":
            self.stack.set_visible_child_name("tree")
        self.inspect(pid)

    def show_place(self, place, *, from_event=True):
        if self.person_details is not None:
            self.person_details.close()
        self.stack.set_visible_child_name("map")
        if from_event:
            self.map_page.focus(place)
        else:
            self.map_page.focus_place(place)

    def focus_person(self, pid, more=False):
        if self.person_details is not None:
            self.person_details.close()
        changed = pid != self.nav.center
        self.nav.focus(pid, more, self.canvas.scene.nodes if self.canvas.scene else ())
        self.stack.set_visible_child_name("tree")
        self.canvas.recenter()
        if changed:
            self.initialize_tree_depths()
            self.canvas.refresh_layout()
            if self.canvas.mode in (TreeView.CHRONOLOGICAL_ROSETTE, TreeView.LIFESPAN):
                self.canvas.fit()
        self.tree_heading()
        if self.nav.detail:
            self.details.render(self.nav.detail)

    def set_home(self, pid):
        self.store.set_home(pid)
        self.changed()

    def delete_person(self, pid):
        self.store.delete_person(pid)
        if self.nav.detail == pid:
            self.inspect(None)
        self.changed()

    def tree_heading(self):
        subtitle = (
            tr("Centrum · ") + name(self.store.person(self.nav.center))
            if self.nav.center
            else tr("Archiwum rodzinne")
        )
        mode = self.canvas.mode
        if self.nav.center and mode is TreeView.CHRONOLOGICAL_ROSETTE:
            subtitle += " · " + tr("Rozmycie oznacza niepewną datę lub brak przodka")
        elif self.nav.center and mode is TreeView.LIFESPAN:
            subtitle += " · " + tr("Rozmycie oznacza niepewną granicę")
        self.tree_sub.set_label(subtitle)
        self.tree_view.set_visible(bool(self.nav.center))
        self.tree_add.set_visible(bool(self.nav.center))
        self.empty.set_visible(not self.nav.center)
        self.tools.set_visible(bool(self.nav.center))
        for direction, (controls, *_) in self.generation_controls.items():
            controls.set_visible(bool(self.nav.center and (
                mode is TreeView.HOURGLASS
                or (mode in (TreeView.ROSETTE, TreeView.CHRONOLOGICAL_ROSETTE) and direction == ANCESTORS)
                or (mode is TreeView.DESCENDANT_ROSETTE and direction == DESCENDANTS)
            )))

    def changed(self, detail=None):
        self.update_document_title()
        if not self.store.person(self.nav.center):
            self.nav.focus(self.store.home)
            self.initialize_tree_depths()
            self.canvas.recenter()
            if self.nav.center is not None and self.canvas.mode is TreeView.LIFESPAN:
                self.canvas.fit()
        self.tree_heading()
        self.canvas.reload()
        if self.view == "media":
            self.media_page.refresh()
        elif self.view == "people":
            self.people_refresh()
        elif self.view == "map":
            self.map_page.refresh()
        elif self.view == "calendar":
            self.calendar_page.refresh()
        self.inspect(detail if detail is not None else self.nav.detail)
        if self.person_details is not None:
            self.person_details.refresh()

    def person_detail(self, pid):
        self.inspect(pid)
        if self.person_details is not None:
            self.person_details.show_person(pid)
            return self.person_details

        def closed(_dialog):
            self.person_details = None

        detail = PersonDetails(self, pid)
        self.person_details = detail
        detail.dialog.connect("closed", closed)
        return detail.open()

    def person_form(self, pid=None, relation=None):
        return PersonForm(self, pid, relation).open()

    def event_detail(self, eid):
        return EventDetails(self, eid).open()

    def medium(self, mid, *, editing=False):
        return self.guarded(lambda: MediaDialog(self, mid, editing=editing).open())

    def update_document_title(self):
        if self.document is None:
            return
        path = self.document.path
        title = path.name if path else tr("Nowy dokument")
        if self.document.dirty:
            title = "● " + title
        self.document_title.set_label(title)
        tooltip = str(path) if path else tr("Dokument bez nazwy")
        if self.document.dirty:
            tooltip += tr(" · Niezapisane zmiany")
        self.document_title.set_tooltip_text(tooltip)
        self.set_title(f"{title} · GnomeTree")

    def open_recent(self, _action, value):
        self.open_document(Path(os.fsdecode(bytes(value.unpack()))))

    def open_document(self, filename=None):
        if self.document_dialog_pending or self.get_visible_dialog() is not None:
            return

        app = self.get_application()
        if filename is not None and filename == self.document.path:
            try:
                with filename.open("rb"):
                    pass
            except OSError as exc:
                app.show_error(exc, window=self)
            else:
                app.remember_document(filename)
            return

        def proceed():
            if filename is not None:
                app.open_document(filename, window=self)
                return

            def finished():
                self.choosing_open_path = False

            self.choosing_open_path = True
            choose_file(
                self, tr("Otwórz dokument"),
                lambda path: app.open_document(path, window=self),
                patterns=("*.gtree",), finished=finished,
            )

        if self.document.dirty:
            self.prompt_save_changes(after_discard=proceed, after_save=proceed)
        else:
            proceed()

    def replace_document(self, document):
        previous = self.document
        self.document = document
        try:
            self.build_document_view(document.store)
            previous.discard()
        except ERRORS:
            self.document = previous
            try:
                self.build_document_view(previous.store)
            finally:
                document.release()
            raise
        return self

    @property
    def document_dialog_pending(self):
        return self.choosing_save_path or self.choosing_open_path or self.save_prompt is not None

    def save_document(self, *, save_as=False, after_save=None):
        if self.document_dialog_pending:
            return

        def write(path=None, migration_backup=None):
            self.document.save(path, migration_backup=migration_backup)
            self.update_document_title()
            if path is not None:
                self.get_application().remember_document(self.document.path)
            if after_save is not None:
                after_save()
            else:
                self.toasts.add_toast(Adw.Toast.new(tr("Zapisano dokument")))

        def request_save(path=None):
            if path is not None and Path(path).resolve() != self.document.path:
                write(path)
                return
            backup_path = self.document.migration_backup()
            if backup_path is None:
                write(path)
                return

            def respond(prompt, response):
                if self.save_prompt is not prompt:
                    return
                self.save_prompt = None
                if response == "convert":
                    self.guarded(lambda: write(path, backup_path))
                elif response == "legacy":
                    self.guarded(lambda: write(path))

            prompt = Adw.AlertDialog(
                heading=tr("Przejść na format GTREE v2?"),
                body=tr(
                    "GTREE v2 przyspiesza zapis zmian w dokumentach z mediami. "
                    "Starsze wersje GnomeTree nie otworzą tego formatu. "
                    "Przed zmianą formatu aplikacja zachowa poprzednią wersję pliku "
                    "w tym samym folderze jako „{name}”."
                ).format(name=backup_path.name),
            )
            self.save_prompt = prompt
            prompt.add_response("cancel", tr("Anuluj"))
            prompt.add_response("legacy", tr("Zapisz w v1"))
            prompt.add_response("convert", tr("Utwórz kopię i przejdź na v2"))
            prompt.set_close_response("cancel")
            prompt.set_default_response("legacy")
            prompt.set_response_appearance("convert", Adw.ResponseAppearance.SUGGESTED)
            prompt.connect("response", respond)
            prompt.present(self)

        if save_as or self.document.path is None:
            def finished():
                self.choosing_save_path = False

            self.choosing_save_path = True
            choose_file(self, tr("Zapisz jako…"), request_save, True, finished=finished)
        else:
            self.guarded(request_save)

    def choose_patch(self):
        if self.document_dialog_pending or self.get_visible_dialog() is not None:
            return

        def finished():
            self.choosing_open_path = False

        self.choosing_open_path = True
        choose_file(self, tr("Aplikuj patch…"), lambda path: show_patch(self, path),
                    patterns=("*.gtree",), finished=finished)

    def download_zip(self):
        if self.document_dialog_pending:
            return

        def respond(prompt, response):
            self.save_prompt = None
            if response != "export":
                return

            def finished():
                self.choosing_save_path = False

            self.choosing_save_path = True
            choose_file(self, tr("Pobierz ZIP"), self.write_zip, True, ("*.zip",),
                        initial_name="GnomeTree.zip", finished=finished)

        prompt = Adw.AlertDialog(
            heading=tr("Udostępnić całe archiwum?"),
            body=tr("ZIP zawiera wszystkie dane osobowe, także osób żyjących i o nieustalonym "
                    "statusie, oraz wszystkie media i oryginalne dokumenty. Odbiorca uzyska "
                    "dostęp do każdego pliku. Nic nie zostanie automatycznie wykluczone."),
        )
        self.save_prompt = prompt
        prompt.add_response("cancel", tr("Anuluj"))
        prompt.add_response("export", tr("Pobierz ZIP"))
        prompt.set_default_response("cancel")
        prompt.set_close_response("cancel")
        prompt.connect("response", respond)
        prompt.present(self)

    def write_zip(self, path):
        destination = Path(path)
        if self.document and self.document.path == destination.resolve():
            raise ValueError(tr("Wybierz inny plik niż otwarty dokument."))
        root = self.store.root
        saved = self.document.path if self.document and self.store.materialize_media else None
        dialog = Adw.AlertDialog(heading=tr("Tworzenie ZIP…"), can_close=False)
        bar = Gtk.ProgressBar(show_text=True)
        dialog.set_extra_child(bar)
        self.save_prompt = dialog
        dialog.present(self)

        def update(current, total):
            bar.set_text(f"{current} / {total}")
            bar.set_fraction(current / total if total else 1)

        def finish(message):
            self.save_prompt = None
            dialog.force_close()
            self.toasts.add_toast(Adw.Toast.new(message))

        def run():
            try:
                export_zip(root, destination, saved, lambda i, n: GLib.idle_add(update, i, n))
            except Exception as error:
                GLib.idle_add(finish, tr("Nie udało się utworzyć ZIP.") + " " + str(error))
            else:
                GLib.idle_add(finish, tr("Zapisano ZIP"))

        Thread(target=run, name="zip-export").start()

    def save_demo(self):
        if self.document_dialog_pending:
            return

        def finished():
            self.choosing_save_path = False

        def write(path):
            Documents().export_demo(self.store, path)
            self.toasts.add_toast(Adw.Toast.new(tr("Zapisano dokument") + " · GTREE v2"))

        self.choosing_save_path = True
        choose_file(self, tr("Zapisz jako…"), write, True, patterns=("*.gtree",), finished=finished)

    def close_document(self, _window):
        if self.closing_document:
            return False
        if self.document_dialog_pending:
            return True
        dialog = self.get_visible_dialog()
        if dialog is not None:
            dialog.close()
            return True
        if not self.document.dirty:
            return self.finish_document_close()

        def discard_and_close():
            if not self.finish_document_close():
                self.close()

        self.prompt_save_changes(after_discard=discard_and_close, after_save=self.close)
        return True

    def prompt_save_changes(self, *, after_discard, after_save):
        def respond(prompt, response):
            if self.save_prompt is not prompt:
                return
            self.save_prompt = None
            if response == "discard":
                after_discard()
            elif response == "save":
                self.save_document(after_save=after_save)

        prompt = Adw.AlertDialog(
            heading=tr("Zapisać zmiany?"),
            body=tr("Dokument zawiera zmiany, których nie zapisano do pliku .gtree."),
        )
        self.save_prompt = prompt
        prompt.add_response("cancel", tr("Anuluj"))
        prompt.add_response("discard", tr("Odrzuć zmiany"))
        prompt.add_response("save", tr("Zapisz"))
        prompt.set_default_response("save")
        prompt.set_close_response("cancel")
        prompt.set_response_appearance("discard", Adw.ResponseAppearance.DESTRUCTIVE)
        prompt.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        prompt.connect("response", respond)
        prompt.present(self)

    def finish_document_close(self):
        try:
            self.document.discard()
        except ERRORS as exc:
            self.toasts.add_toast(Adw.Toast.new(str(exc)))
            return True
        self.closing_document = True
        return False
