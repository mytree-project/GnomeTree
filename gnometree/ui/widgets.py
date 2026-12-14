import sqlite3
from zipfile import BadZipFile

from ..dates import KINDS, GeneDate, Point, possible_parent_age
from ..i18n import gettext as tr
from .gtk import Adw, Gio, GLib, Gtk, Pango

ERRORS = (ValueError, OSError, sqlite3.Error, BadZipFile, KeyError, GLib.Error, RuntimeError, EOFError)


def box(vertical=True, spacing=8, margin=0):
    w = Gtk.Box(
        orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL,
        spacing=spacing,
    )
    for side in ("top", "bottom", "start", "end"):
        getattr(w, "set_margin_" + side)(margin)
    return w


def label(value, style=None, wrap=False):
    w = Gtk.Label(label=value, xalign=0, wrap=wrap)
    if style:
        w.add_css_class(style)
    return w


def button(title, fn, style=None, icon=None):
    w = (
        Gtk.Button(label=title)
        if icon is None
        else Gtk.Button(icon_name=icon, tooltip_text=title)
    )
    if style:
        w.add_css_class(style)
    w.connect("clicked", lambda *_: fn())
    return w


def single_use_button(title, fn, style=None, icon=None, *, on_error=None):
    # Closing a dialog or rebuilding a row can leave queued clicks on the old button.
    started = False

    def run():
        nonlocal started
        if started:
            return
        started = True
        widget.set_sensitive(False)
        try:
            fn()
        except ERRORS as exc:
            started = False
            widget.set_sensitive(True)
            if on_error is None:
                raise
            on_error(exc)

    widget = button(title, run, style, icon)
    return widget


def scroll(child):
    w = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
    w.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    w.set_child(child)
    return w


def clear(w):
    while w.get_first_child():
        w.remove(w.get_first_child())


def combo(values, index=0):
    w = Gtk.DropDown.new_from_strings(list(values))
    w.set_selected(index)
    return w


def entry(parent, caption, text=""):
    parent.append(label(caption, "caption-heading"))
    e = Gtk.Entry(text=text)
    parent.append(e)
    return e


def multiline(parent, caption, text):
    section(parent, caption)
    w = Gtk.TextView(
        wrap_mode=Gtk.WrapMode.WORD_CHAR, top_margin=8, bottom_margin=8, left_margin=8, right_margin=8
    )
    w.set_size_request(-1, 74)
    w.get_buffer().set_text(text)
    parent.append(w)
    return w


def contents(w):
    buf = w.get_buffer()
    return buf.get_text(*buf.get_bounds(), True)


def section(parent, title, *, action=None, end_action=None):
    row = box(False, 8)
    row.set_margin_top(12)
    row.append(label(title, "heading", wrap=True))
    if action is not None:
        row.append(action)
    row.append(
        Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL, hexpand=True, valign=Gtk.Align.CENTER)
    )
    if end_action is not None:
        row.append(end_action)
    parent.append(row)


class Dialog:
    def __init__(self, win, title, width=720, height=780, dismiss=None):
        self.win = win
        self.dialog = Adw.Dialog(title=title, content_width=width, content_height=height)
        frame = Adw.ToolbarView()
        self.dialog.set_child(frame)
        self.header = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        self.header.pack_start(button(dismiss or tr("Anuluj"), self.close, "flat"))
        frame.add_top_bar(self.header)
        self.body = box(margin=18, spacing=8)
        frame.set_content(scroll(self.body))
        self.error = label("", "error", True)
        self.error.set_visible(False)
        frame.add_bottom_bar(self.error)

    def close(self):
        self.dialog.close()

    def save(self, fn, caption=None):
        def submit():
            fn()
            self.close()

        def show_error(exc):
            self.error.set_label(str(exc))
            self.error.set_visible(True)

        save_button = single_use_button(
            caption or tr("Zapisz"), submit, "suggested-action", on_error=show_error
        )
        self.header.pack_end(save_button)
        return save_button

    def open(self):
        self.dialog.present(self.win)
        return self


def choose(win, title, lookup, picked):
    d = Dialog(win, title, 560, 680)
    search = Gtk.SearchEntry(placeholder_text=tr("Szukaj…"))
    d.body.append(search)
    results = box(spacing=3)
    d.body.append(results)

    def select(key):
        d.close()
        picked(key)

    def refresh(*_args, limit=80):
        clear(results)
        items = lookup(search.get_text())
        for key, desc in items[:limit]:
            w = button(desc, lambda k=key: select(k), "flat")
            w.get_child().set_xalign(0)
            w.get_child().set_ellipsize(Pango.EllipsizeMode.END)
            results.append(w)
        if not items:
            results.append(label(tr("Brak wyników"), "dim-label"))
        elif len(items) > limit:
            results.append(button(tr("Pokaż więcej"), lambda: refresh(limit=limit + 80)))

    search.connect("search-changed", refresh)
    refresh()
    d.open()
    search.grab_focus()


def choose_person(win, picked, exclude=(), *, sex=None, child_birth=None, include=None):
    births = {}
    if child_birth and child_birth.start:
        births = {
            row["person_id"]: GeneDate.from_row(row)
            for row in win.store.rows("SELECT * FROM vitals WHERE type='birth'")
        }

    def lookup(query):
        rows = win.store.people(query)
        return [
            (p["id"], win.person_caption(p)) for p in rows
            if (include is None or p["id"] in include)
            and p["id"] not in exclude and (sex is None or p["sex"] in (sex, "unknown"))
            and possible_parent_age(births.get(p["id"]), child_birth)
        ]

    choose(win, tr("Wybierz osobę"), lookup, picked)


def confirm(win, title, message, action, fn):
    if win.pending_confirmation is not None:
        return

    def respond(dialog, response):
        if win.pending_confirmation is not dialog:
            return
        try:
            if response == "ok":
                dialog.disconnect(handler)
                win.guarded(fn)
        finally:
            win.pending_confirmation = None

    d = Adw.AlertDialog(heading=title, body=message)
    d.add_response("cancel", tr("Anuluj"))
    d.add_response("ok", action)
    d.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE)
    d.set_default_response("cancel")
    d.set_close_response("cancel")
    handler = d.connect("response", respond)
    win.pending_confirmation = d
    d.present(win)


def choose_file(win, title, fn, save=False, patterns=(), *, finished=None):
    dialog = Gtk.FileDialog(title=title, modal=True)
    if patterns:
        file_filter = Gtk.FileFilter()
        file_filter.set_name(title)
        for pattern in patterns:
            file_filter.add_pattern(pattern)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(file_filter)
        dialog.set_filters(filters)

    if save:
        dialog.set_initial_name("GnomeTree.gtree")
        start, finish = dialog.save, dialog.save_finish
    else:
        start, finish = dialog.open, dialog.open_finish

    def respond(_dialog, result):
        if finished is not None:
            finished()

        def selected():
            try:
                file = finish(result)
            except GLib.Error as error:
                if any(error.matches(Gtk.dialog_error_quark(), code) for code in (
                    Gtk.DialogError.DISMISSED, Gtk.DialogError.CANCELLED,
                )):
                    return
                raise
            path = file.get_path()
            if path:
                fn(path)

        win.guarded(selected)

    start(win, None, respond)


class DateInput:
    def __init__(self, parent, caption, value=GeneDate()):
        parent.append(label(caption, "caption-heading"))
        self.mode = combo(map(tr, KINDS.values()), list(KINDS).index(value.kind))
        parent.append(self.mode)
        self.rows = []
        self.fields = []
        for point in (value.start, value.end):
            row = box(False, 5)
            fields = []
            for key, title, width in (("year", tr("Rok"), 6), ("month", tr("Miesiąc"), 6), ("day", tr("Dzień"), 5)):
                n = getattr(point, key, None)
                field = Gtk.Entry(
                    placeholder_text=title,
                    width_chars=width,
                    max_width_chars=width,
                    text=str(n) if n is not None else "",
                    input_purpose=Gtk.InputPurpose.DIGITS,
                )
                field.set_tooltip_text(title)
                row.append(field)
                fields.append(field)
            parent.append(row)
            self.rows.append(row)
            self.fields.append(fields)
        self.mode.connect("notify::selected", self.sync)
        self.sync()

    def sync(self, *_args):
        self.rows[0].set_visible(self.mode.get_selected() != 0)
        self.rows[1].set_visible(self.mode.get_selected() == 5)

    def value(self):
        kind = list(KINDS)[self.mode.get_selected()]

        def point(fields):
            try:
                nums = [int(f.get_text()) if f.get_text().strip() else None for f in fields]
            except ValueError:
                raise ValueError(tr("Wprowadź rok, miesiąc i dzień cyframi.")) from None
            if nums[0] is None:
                raise ValueError(tr("Podaj rok albo wybierz datę nieznaną."))
            return Point(*nums)

        return GeneDate(
            kind,
            point(self.fields[0]) if kind != "unknown" else None,
            point(self.fields[1]) if kind == "between" else None,
        )
