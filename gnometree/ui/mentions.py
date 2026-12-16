import re
from html import escape

from ..family import name
from ..i18n import gettext as tr
from .gtk import Gdk, GLib, Gtk, Pango
from .widgets import clear, label


QUERY = re.compile(r"(?<![\w@^])([@^])([\w .,'’\-‐‑–—]*)$")
ESCAPED = re.compile(r"([\\\[\]])")
MENTION = re.compile(r"([@^])\[((?:\\[\\\[\]]|[^\\\[\]\r\n])+)\]\(gnometree:([0-9a-f]{32})\)")
LIMIT = 8


def mention_label(match):
    return match[1] + re.sub(r"\\([\\\[\]])", r"\1", match[2])


def show_mentions(widget, text, win, *, open_person=None, dismiss=None):
    """Render saved mentions as inline links when their targets can be opened."""
    links = {}
    parts = []
    end = 0
    for match in MENTION.finditer(text):
        parts.append(escape(text[end:match.start()]))
        caption = escape(mention_label(match))
        key = match[3]
        if match[1] == "@":
            target = win.store.one("SELECT id FROM person WHERE mention_key=?", (key,))
        else:
            target = win.store.one(
                "SELECT * FROM place WHERE mention_key=? AND latitude IS NOT NULL", (key,)
            )
        if target is not None:
            uri = f"gnometree:{match[1]}{key}"
            links[uri] = target
            caption = f'<a href="{uri}">{caption}</a>'
        parts.append(caption)
        end = match.end()
    if not parts:
        widget.set_text(text)
        return None
    parts.append(escape(text[end:]))
    widget.set_markup("".join(parts))

    def activate(_widget, uri):
        target = links.get(uri)
        if target is not None:
            if dismiss is not None:
                dismiss()
            if uri.startswith("gnometree:@"):
                (open_person or win.open_profile)(target["id"])
            else:
                win.show_place(target, from_event=False)
        return True

    return widget.connect("activate-link", activate) if links else None


def mention_text(text, win, **actions):
    widget = label("", wrap=True)
    widget.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    show_mentions(widget, text, win, **actions)
    return widget


class MentionTextView(Gtk.TextView):
    def __init__(self, win, caption, text=""):
        super().__init__(
            wrap_mode=Gtk.WrapMode.WORD_CHAR, top_margin=8, bottom_margin=8, left_margin=8, right_margin=8
        )
        self.win = win
        self.update_property([Gtk.AccessibleProperty.LABEL], [caption])
        self.set_tooltip_text(tr("Wpisz @, aby wzmiankować osobę, lub ^, aby wzmiankować miejsce."))
        self.buffer = self.get_buffer()
        self.syntax = self.buffer.create_tag(None, invisible=True)
        self.underline = self.buffer.create_tag(None, underline=Pango.Underline.SINGLE)
        self.matches = []
        self.revealed = None
        self.refresh_id = 0
        self.changed = False
        self.typing = False
        self.query = None

        self.results = Gtk.ListBox(focusable=False)
        self.results.set_placeholder(label(tr("Brak wyników"), "dim-label"))
        self.results.connect("row-activated", self.pick)
        self.popover = Gtk.Popover(child=self.results, autohide=False, has_arrow=False, focusable=False)
        self.popover.set_size_request(240, -1)

        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self.key_pressed)
        self.add_controller(keys)
        focus = Gtk.EventControllerFocus()
        focus.connect("leave", lambda *_: self.dismiss())
        self.add_controller(focus)
        self.connect("notify::editable", lambda *_: self.dismiss())
        self.buffer.connect("changed", self.text_changed)
        self.buffer.connect("notify::cursor-position", self.queue_refresh)
        self.load(text)

    def do_unroot(self):
        self.dismiss()
        if self.refresh_id:
            GLib.source_remove(self.refresh_id)
            self.refresh_id = 0
        if self.popover.get_parent() is not None:
            self.popover.unparent()
        Gtk.TextView.do_unroot(self)

    def load(self, text):
        self.dismiss()
        self.buffer.set_text(text)
        self.typing = False
        self.format_mentions()

    def text_changed(self, *_):
        self.changed = self.typing = True
        self.queue_refresh()

    def queue_refresh(self, *_):
        if not self.refresh_id and self.get_root() is not None:
            self.refresh_id = GLib.idle_add(self.refresh)

    def cursor(self):
        return self.buffer.get_iter_at_mark(self.buffer.get_insert())

    def format_mentions(self):
        if self.changed:
            self.matches = list(MENTION.finditer(self.buffer.get_text(*self.buffer.get_bounds(), True)))
        offset = self.cursor().get_offset()
        revealed = next((match for match in self.matches if match.start() < offset < match.end()), None)
        if self.changed or revealed != self.revealed:
            self.buffer.remove_tag(self.syntax, *self.buffer.get_bounds())
            self.buffer.remove_tag(self.underline, *self.buffer.get_bounds())
            for match in self.matches:
                if match is not revealed:
                    self.tag(self.underline, match.start(), match.end(2))
                    self.tag(self.syntax, match.end(1), match.start(2))
                    self.tag(self.syntax, match.end(2), match.end())
                    for escaped in re.finditer(r"\\[\\\[\]]", match[2]):
                        start = match.start(2) + escaped.start()
                        self.tag(self.syntax, start, start + 1)
            self.revealed = revealed
            self.changed = False

    def tag(self, tag, start, end):
        self.buffer.apply_tag(tag, self.buffer.get_iter_at_offset(start), self.buffer.get_iter_at_offset(end))

    def dismiss(self):
        self.typing = False
        self.query = None
        self.popover.popdown()

    def refresh(self):
        self.refresh_id = 0
        self.format_mentions()
        if not (self.has_focus() and self.get_editable() and (self.typing or self.query)):
            self.dismiss()
            return
        self.typing = False
        cursor = self.cursor()
        start = cursor.copy()
        start.set_line_offset(0)
        match = QUERY.search(self.buffer.get_text(start, cursor, True))
        if match is None or self.revealed is not None or self.buffer.get_has_selection():
            self.dismiss()
            return
        trigger, search = match.groups()
        query = (start.get_offset() + match.start(), cursor.get_offset(), trigger, search)
        if query == self.query:
            return
        self.query = query
        self.suggest(trigger, search)

        if self.popover.get_parent() is None:
            self.popover.set_parent(self)
        rect = self.get_iter_location(cursor)
        rect.x, rect.y = self.buffer_to_window_coords(Gtk.TextWindowType.WIDGET, rect.x, rect.y)
        self.popover.set_pointing_to(rect)
        self.popover.popup()

    def suggest(self, trigger, search):
        clear(self.results)
        if trigger == "@":
            candidates = [
                (p["mention_key"], name(p), self.win.person_caption(p))
                for p in self.win.store.people(search)[:LIMIT]
            ]
        else:
            candidates = [
                (p["mention_key"], p["name"], p["name"] + " · " + (
                    tr("bez współrzędnych") if p["latitude"] is None else f'{p["latitude"]}°, {p["longitude"]}°'
                ))
                for p in self.win.store.suggest_places(search)[:LIMIT]
            ]
        for key, title, caption in candidates:
            text = label(caption)
            text.set_ellipsize(Pango.EllipsizeMode.END)
            text.set_max_width_chars(40)
            for side in ("top", "bottom", "start", "end"):
                getattr(text, "set_margin_" + side)(8)
            row = Gtk.ListBoxRow(child=text, focusable=False, activatable=True)
            row.mention = (key, title)
            self.results.append(row)
        self.results.select_row(self.results.get_row_at_index(0))

    def key_pressed(self, _controller, key, _code, state):
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK | Gdk.ModifierType.SHIFT_MASK):
            return False
        if self.refresh_id and key in (
            Gdk.KEY_Escape, Gdk.KEY_Up, Gdk.KEY_Down, Gdk.KEY_Return, Gdk.KEY_KP_Enter,
            Gdk.KEY_BackSpace, Gdk.KEY_Delete,
        ):
            GLib.source_remove(self.refresh_id)
            self.refresh()
        if self.query is not None:
            if key == Gdk.KEY_Escape:
                self.dismiss()
                return True
            selected = self.results.get_selected_row()
            if selected is not None:
                if key in (Gdk.KEY_Up, Gdk.KEY_Down):
                    delta = 1 if key == Gdk.KEY_Down else -1
                    row = self.results.get_row_at_index(max(0, selected.get_index() + delta))
                    if row is not None:
                        self.results.select_row(row)
                    return True
                if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
                    self.pick(self.results, selected)
                    return True
        if key in (Gdk.KEY_BackSpace, Gdk.KEY_Delete) and self.get_editable() and not self.buffer.get_has_selection():
            offset = self.cursor().get_offset()
            for match in self.matches:
                boundary = match.end() if key == Gdk.KEY_BackSpace else match.start()
                if offset == boundary:
                    self.replace(match.start(), match.end(), "")
                    return True
        return False

    def pick(self, _results, row):
        if self.query is None or not self.get_editable():
            return
        start, end, trigger, search = self.query
        cursor = self.cursor()
        if cursor.get_offset() != end or self.buffer.get_text(
            self.buffer.get_iter_at_offset(start), cursor, True
        ) != trigger + search:
            self.dismiss()
            return
        key, title = row.mention
        caption = ESCAPED.sub(r"\\\1", " ".join(title.split()))
        space = " " if cursor.is_end() or cursor.get_char().isalnum() else ""
        self.replace(start, end, f"{trigger}[{caption}](gnometree:{key}){space}")

    def replace(self, start, end, text):
        self.dismiss()
        self.buffer.begin_user_action()
        self.buffer.delete(self.buffer.get_iter_at_offset(start), self.buffer.get_iter_at_offset(end))
        self.buffer.insert_at_cursor(text)
        self.buffer.end_user_action()
        self.typing = False
        self.format_mentions()
