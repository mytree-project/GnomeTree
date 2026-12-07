import math

from ..dates import GeneDate
from ..family import ACTIONS, name
from ..tree import layout, lineal_relatives
from .gtk import Adw, Gdk, GdkPixbuf, GLib, Gtk, Pango, PangoCairo
from .widgets import box, button


BRANCH_MARKER_X = 100
BRANCH_MARKER_Y = -48
BRANCH_MARKER_SIZE = 10
ADD_Y = 42
ADD_RADIUS = 12
RELATION_RADIUS = 15
RELATION_LABELS = {**ACTIONS, "sibling": "Dodaj rodzeństwo"}
RELATION_ICONS = {
    "father": "♂", "mother": "♀", "son": "♂", "daughter": "♀",
    "spouse": "♡", "sibling": None,
}


def rounded(cr, x, y, w, h, r):
    cr.new_sub_path()
    for cx, cy, a in (
        (x + w - r, y + r, -90),
        (x + w - r, y + h - r, 0),
        (x + r, y + h - r, 90),
        (x + r, y + r, 180),
    ):
        cr.arc(cx, cy, r, math.radians(a), math.radians(a + 90))
    cr.close_path()


def ink(cr, hex_color):
    cr.set_source_rgb(*(int(hex_color[i : i + 2], 16) / 255 for i in (0, 2, 4)))


def lettering(cr, text, x, y, width, size, color, bold=False):
    p = PangoCairo.create_layout(cr)
    p.set_text(text, -1)
    p.set_width(int(width * Pango.SCALE))
    p.set_ellipsize(Pango.EllipsizeMode.END)
    font = Pango.FontDescription.from_string("Cantarell Bold" if bold else "Cantarell")
    font.set_absolute_size(size * Pango.SCALE)
    p.set_font_description(font)
    ink(cr, color)
    cr.move_to(x, y)
    PangoCairo.show_layout(cr, p)


def icon_button(cr, x, y, radius, icon, fill, accent):
    # A previous Pango glyph can leave a current point on the Cairo path.
    cr.new_sub_path()
    cr.arc(x, y, radius, 0, 2 * math.pi)
    ink(cr, fill)
    cr.fill_preserve()
    ink(cr, accent)
    cr.set_line_width(1.5)
    cr.stroke()
    if icon is None:
        # Two silhouettes share the sibling action.
        for offset in (-4.5, 4.5):
            cr.new_sub_path()
            cr.arc(x + offset, y - 3, 2.4, 0, 2 * math.pi)
            cr.fill()
            cr.arc(x + offset, y + 5, 3.8, math.pi, 2 * math.pi)
            cr.stroke()
    else:
        p = PangoCairo.create_layout(cr)
        p.set_text(icon, -1)
        font = Pango.FontDescription.from_string("Sans Bold")
        font.set_absolute_size(17 * Pango.SCALE)
        p.set_font_description(font)
        bounds, _ = p.get_extents()
        cr.move_to(
            x - (bounds.x + bounds.width / 2) / Pango.SCALE,
            y - (bounds.y + bounds.height / 2) / Pango.SCALE,
        )
        PangoCairo.show_layout(cr, p)


class TreeCanvas(Gtk.DrawingArea):
    def __init__(self, win):
        super().__init__(hexpand=True, vexpand=True, focusable=True)
        self.win = win
        self.graph = {}
        self.zoom = 1.0
        self.pan = (0, 0)
        self.cards = {}
        self.scene = None
        self.viewport = None
        self.add_owner = None
        self.relation_buttons = {}
        self.set_draw_func(self.draw)
        self.click = Gtk.GestureClick(button=0)
        self.click.connect("released", self.hit)
        self.add_controller(self.click)
        self.drag = Gtk.GestureDrag(button=1)
        self.drag.connect("drag-begin", self.drag_begin)
        self.drag.connect("drag-update", self.drag_move)
        self.add_controller(self.drag)
        wheel = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL)
        wheel.connect("scroll", self.scroll)
        self.add_controller(wheel)
        self.set_has_tooltip(True)
        self.connect("query-tooltip", self.tooltip)
        Adw.StyleManager.get_default().connect("notify::dark", lambda *_: self.queue_draw())
        self.pop = None

    def reload(self):
        self.spouses = self.win.store.spouse_pairs()
        self.graph = self.win.store.graph(self.spouses)
        people = self.win.store.rows("SELECT id, sex, given, surname FROM person")
        self.sexes = {p["id"]: p["sex"] for p in people}
        self.names = {p["id"]: (p["surname"].casefold(), p["given"].casefold()) for p in people}
        self.win.nav.collapsed = self.win.nav.collapsed.intersection(self.names)
        self.home = self.win.store.home
        self.cards.clear()
        self.close_add()
        self.viewport = None
        self.queue_draw()

    def fit(self):
        self.close_add()
        self.zoom = 1
        self.pan = (0, 0)
        self.viewport = None
        self.queue_draw()

    def scale_by(self, step):
        self.zoom = max(0.35, min(3, self.zoom * step))
        self.queue_draw()

    def scroll(self, _c, _dx, dy):
        self.scale_by(1.13 if dy < 0 else 1 / 1.13)
        return True

    def drag_begin(self, *args):
        self.origin = self.pan
        self.moved = False

    def drag_move(self, _g, dx, dy):
        if abs(dx) + abs(dy) > 4:
            self.moved = True
            self.pan = (self.origin[0] + dx, self.origin[1] + dy)
            self.queue_draw()

    def card(self, pid):
        if pid not in self.cards:
            s = self.win.store
            p = s.person(pid)
            lines = []
            for key, sign in (("birth", "ur."), ("death", "zm.")):
                v = s.vital(pid, key)
                if v and v["year"]:
                    lines.append(sign + " " + str(GeneDate.from_row(v)))
            avatar = None
            if p["portrait"]:
                try:
                    avatar = GdkPixbuf.Pixbuf.new_from_file_at_scale(
                        str(self.win.lib.path(p["portrait"])), 42, 42, True
                    )
                except GLib.Error:
                    pass
            self.cards[pid] = name(p), lines, avatar
        return self.cards[pid]

    def close_add(self):
        self.add_owner = None
        self.relation_buttons.clear()

    def toggle_add(self, pid):
        was_open = self.add_owner == pid
        self.close_add()
        if not was_open:
            self.add_owner = pid
            side = -109 if self.sexes[pid] == "female" else 109
            self.relation_buttons = {
                "father": (-40, -54), "mother": (40, -54),
                "spouse": (side, 0), "sibling": (-side, 0),
                "son": (-40, 58), "daughter": (40, 58),
            }
            for role in self.win.store.parent_roles(pid):
                self.relation_buttons.pop(role, None)
        self.queue_draw()

    def draw(self, _area, cr, w, h):
        dark = Adw.StyleManager.get_default().get_dark()
        bg, card, line, fg, sub, accent, avatarbg = (
            ("202622", "2e3831", "607367", "f0f5ef", "b4c6b8", "8bd7aa", "40584a")
            if dark
            else ("f3f6f1", "ffffff", "a3b6a8", "203d2c", "54695c", "297551", "e0ede2")
        )
        ink(cr, bg)
        cr.paint()
        ink(cr, "354039" if dark else "d6e0d6")
        for x in range(10, w, 22):
            for y in range(10, h, 22):
                cr.rectangle(x, y, 1.3, 1.3)
        cr.fill()
        nav = self.win.nav
        key = (w, h, nav.center, nav.page, nav.collapsed)
        if key != self.viewport:
            self.scene = layout(
                self.graph, nav.center, w, h - 48, nav.page, nav.earlier, self.spouses,
                sexes=self.sexes, names=self.names, collapsed=nav.collapsed,
            )
            self.viewport = key
        scene = self.scene
        if not scene.nodes:
            return
        xs, ys = zip(*scene.nodes.values())
        fit = min(
            1, (w - 32) / max(1, 2 * max(map(abs, xs)) + 248), (h - 80) / max(1, max(ys) - min(ys) + 146)
        )
        self.scale = max(0.1, fit) * self.zoom
        self.ox = w / 2 + self.pan[0]
        self.oy = (h - 42) / 2 + self.pan[1] - (min(ys) + max(ys)) / 2 * self.scale
        cr.translate(self.ox, self.oy)
        cr.scale(self.scale, self.scale)
        ink(cr, line)
        cr.set_line_width(1.8)
        for paths, dash in ((scene.solid, []), (scene.siblings, [5, 4])):
            cr.set_dash(dash)
            for start, *rest in paths:
                cr.move_to(*start)
                for point in rest:
                    cr.line_to(*point)
            cr.stroke()
        cr.set_dash([])
        for pid, (x, y) in scene.nodes.items():
            text, dates, pic = self.card(pid)
            if pid in scene.hidden or pid in scene.collapsed:
                marker_x = x + BRANCH_MARKER_X
                marker_y = y + BRANCH_MARKER_Y
                radius = BRANCH_MARKER_SIZE / 2
                ink(cr, accent)
                cr.set_line_width(1.8)
                cr.move_to(x + 85, y - 33)
                cr.line_to(marker_x, marker_y)
                cr.stroke()
                rounded(cr, marker_x - radius, marker_y - radius, BRANCH_MARKER_SIZE, BRANCH_MARKER_SIZE, 2.5)
                cr.fill()
            rounded(cr, x - 90, y - 38, 180, 76, 11)
            ink(cr, card)
            cr.fill_preserve()
            ink(cr, accent if pid == nav.center or pid == nav.detail else line)
            cr.set_line_width(2.4 if pid == nav.center else 1)
            cr.stroke()
            cr.save()
            cr.arc(x - 64, y, 18, 0, 2 * math.pi)
            ink(cr, avatarbg)
            cr.fill_preserve()
            cr.clip()
            if pic:
                scale = max(36 / pic.get_width(), 36 / pic.get_height())
                cr.translate(x - 64 - pic.get_width() * scale / 2, y - pic.get_height() * scale / 2)
                cr.scale(scale, scale)
                Gdk.cairo_set_source_pixbuf(cr, pic, 0, 0)
                cr.paint()
            else:
                initials = "".join(word[0].upper() for word in text.split()[:2])
                lettering(cr, initials, x - 77, y - 10, 32, 14, accent, True)
            cr.restore()
            title_top = y - 30 if dates else y - 9
            lettering(cr, text, x - 39, title_top, 125, 13, fg, True)
            for i, dt in enumerate(dates):
                lettering(cr, dt, x - 39, title_top + 21 + 15 * i, 125, 11, sub)
            if pid == self.home:
                # A small house under the portrait identifies the persistent starting person.
                ink(cr, accent)
                cr.move_to(x - 70, y + 24)
                cr.line_to(x - 64, y + 19)
                cr.line_to(x - 58, y + 24)
                cr.line_to(x - 60, y + 24)
                cr.line_to(x - 60, y + 30)
                cr.line_to(x - 68, y + 30)
                cr.line_to(x - 68, y + 24)
                cr.close_path()
                cr.fill()

        for pid, (x, y) in scene.nodes.items():
            icon_button(cr, x, y + ADD_Y, ADD_RADIUS, "−" if pid == self.add_owner else "+", card, accent)
        if self.add_owner in scene.nodes:
            x, y = scene.nodes[self.add_owner]
            for action, (dx, dy) in self.relation_buttons.items():
                icon_button(cr, x + dx, y + dy, RELATION_RADIUS, RELATION_ICONS[action], card, accent)

    def target(self, sx, sy):
        if not self.scene or not self.scene.nodes:
            return None, None
        xx, yy = (sx - self.ox) / self.scale, (sy - self.oy) / self.scale
        if self.add_owner in self.scene.nodes:
            x, y = self.scene.nodes[self.add_owner]
            for action, (dx, dy) in self.relation_buttons.items():
                if math.hypot(xx - x - dx, yy - y - dy) <= RELATION_RADIUS:
                    return self.add_owner, action
        for pid, (x, y) in self.scene.nodes.items():
            if math.hypot(xx - x, yy - y - ADD_Y) <= ADD_RADIUS:
                return pid, "add"
            if abs(xx - x) <= 90 and abs(yy - y) <= 38:
                return pid, "card"
            if abs(xx - x - BRANCH_MARKER_X) <= 10 and abs(yy - y - BRANCH_MARKER_Y) <= 10:
                if pid in self.scene.collapsed:
                    return pid, "expand"
                if pid in self.scene.hidden:
                    return pid, "more"
        return None, None

    def tooltip(self, _w, x, y, _keyboard, t):
        pid, kind = self.target(x, y)
        if pid:
            labels = {
                **RELATION_LABELS, "expand": "Rozwiń gałąź", "more": "Pokaż dalsze powiązania",
                "add": "Zamknij akcje" if pid == self.add_owner else "Dodaj krewnego",
            }
            if kind == "card":
                title, dates, _pic = self.card(pid)
                t.set_text("\n".join([title, *dates]))
            else:
                t.set_text(labels[kind])
        return bool(pid)

    def toggle_branch(self, pid):
        if self.pop:
            self.pop.popdown()
        self.win.nav.toggle_branch(pid)
        self.queue_draw()

    def hit(self, g, _n, x, y):
        mouse_button = g.get_current_button()
        if getattr(self, "moved", False) and mouse_button == 1:
            return
        pid, kind = self.target(x, y)
        if kind == "add" and mouse_button != 3:
            self.toggle_add(pid)
            return
        self.close_add()
        self.queue_draw()
        if kind == "expand":
            self.toggle_branch(pid)
        elif kind == "more":
            self.win.focus_person(pid, True)
        elif kind == "card" and mouse_button == 3:
            center = self.win.nav.center
            protected = lineal_relatives(self.graph, center) | {center}
            if lineal_relatives(self.graph, pid) - protected:
                title = "Rozwiń gałąź" if pid in self.scene.collapsed else "Zwiń gałąź"
                self.show_menu(x, y, [button(title, lambda: self.toggle_branch(pid), "flat")])
        elif kind == "card":
            self.win.inspect(pid)
        elif kind == "sibling" and mouse_button != 3:
            def open_sibling(action):
                self.pop.popdown()
                self.win.person_form(relation=(pid, action))

            self.show_menu(x, y, [
                button(ACTIONS[action], lambda a=action: open_sibling(a), "flat")
                for action in ("brother", "sister")
            ])
        elif kind in ACTIONS and mouse_button != 3:
            self.win.person_form(relation=(pid, kind))

    def show_menu(self, x, y, buttons):
        if self.pop:
            self.pop.unparent()
        self.pop = Gtk.Popover()
        self.pop.set_parent(self)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        self.pop.set_pointing_to(rect)
        menu = box(spacing=0, margin=3)
        for item in buttons:
            menu.append(item)
        self.pop.set_child(menu)
        self.pop.popup()
