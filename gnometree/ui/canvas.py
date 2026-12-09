import math

from ..dates import GeneDate
from ..family import ACTIONS, name, person_initials
from ..tree import branch_relatives, layout, layout_hourglass
from .gtk import Adw, Gdk, GLib, Gtk, Pango, PangoCairo
from .portrait import portrait_pixbuf
from .widgets import box, button


MORE_MARKER_X = 66
MORE_MARKER_Y = -38
ADD_Y = 42
CARD_BUTTON_RADIUS = 12
CARD_TEXT_X = -39
RELATION_RADIUS = 15
DEFAULT_SCALE = 1.0
MIN_SCALE = 0.1
TOOLS_HEIGHT = 42
RELATION_ICONS = {
    "father": "♂", "mother": "♀", "son": "♂", "daughter": "♀",
    "spouse": "♡", "brother": "♂", "sister": "♀",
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


def card_label(cr, text, size, *, bold=False, lines=1, width=125):
    p = PangoCairo.create_layout(cr)
    p.set_text(text, -1)
    p.set_width(width * Pango.SCALE)
    p.set_wrap(Pango.WrapMode.WORD_CHAR)
    p.set_height(-lines)
    p.set_spacing(-2 * Pango.SCALE)
    p.set_ellipsize(Pango.EllipsizeMode.END)
    font = Pango.FontDescription.from_string("Cantarell Bold" if bold else "Cantarell")
    font.set_absolute_size(size * Pango.SCALE)
    p.set_font_description(font)
    return p


def icon_button(cr, x, y, radius, icon, fill, accent):
    # A previous Pango glyph can leave a current point on the Cairo path.
    cr.new_sub_path()
    cr.arc(x, y, radius, 0, 2 * math.pi)
    ink(cr, fill)
    cr.fill_preserve()
    ink(cr, accent)
    cr.set_line_width(1.5)
    cr.stroke()
    centered_text(cr, icon, x, y, "Sans Bold", 17)


def centered_text(cr, text, x, y, family, size):
    p = PangoCairo.create_layout(cr)
    p.set_text(text, -1)
    font = Pango.FontDescription.from_string(family)
    font.set_absolute_size(size * Pango.SCALE)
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
        self.scale = DEFAULT_SCALE
        self.view_center = None
        self.fit_requested = False
        self.cards = {}
        self.scene = None
        self.viewport = None
        self.horizontal = False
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
        self.births = {
            row["person_id"]: GeneDate.from_row(row).start.bound().toordinal()
            for row in self.win.store.rows("SELECT * FROM vitals WHERE type='birth' AND year IS NOT NULL")
        }
        nav = self.win.nav
        nav.collapsed = nav.collapsed.intersection(self.names)
        nav.revealed = tuple(pair for pair in nav.revealed if all(pid in self.names for pid in pair))
        self.home = self.win.store.home
        self.cards.clear()
        self.close_add()
        self.viewport = None
        if self.horizontal:
            self.refresh_hourglass()
        self.queue_draw()

    def set_horizontal(self, horizontal):
        self.horizontal = horizontal
        if self.pop:
            self.pop.popdown()
        self.viewport = None
        self.recenter(reset_scale=True)
        if horizontal:
            self.refresh_hourglass()
            self.fit()
        else:
            self.scene = None

    def refresh_hourglass(self):
        nav = self.win.nav
        self.scene = layout_hourglass(self.graph, nav.center, nav.hourglass_depths, names=self.names)
        self.win.update_generation_controls(self.scene.generations)

    def change_generation_depth(self, direction, step):
        depth, can_expand = self.scene.generations[direction]
        if (step > 0 and can_expand) or (step < 0 and depth > 0):
            self.win.nav.hourglass_depths[direction] = depth + step
            self.refresh_hourglass()
            self.fit()

    def fit(self):
        self.close_add()
        self.fit_requested = True
        self.queue_draw()

    def recenter(self, *, reset_scale=False):
        self.close_add()
        self.fit_requested = False
        self.view_center = None
        if reset_scale:
            self.scale = DEFAULT_SCALE
        self.queue_draw()

    def scale_by(self, step):
        self.scale = max(min(MIN_SCALE, self.scale), min(3, self.scale * step))
        self.queue_draw()

    def scroll(self, _c, _dx, dy):
        self.scale_by(1.13 if dy < 0 else 1 / 1.13)
        return True

    def drag_begin(self, *args):
        self.origin = self.view_center
        if self.origin is None and self.scene:
            self.origin = self.scene.nodes.get(self.scene.focus_node(self.win.nav.center))
        self.moved = False

    def drag_move(self, _g, dx, dy):
        if self.origin is not None and abs(dx) + abs(dy) > 4:
            self.moved = True
            self.view_center = (self.origin[0] - dx / self.scale, self.origin[1] - dy / self.scale)
            self.queue_draw()

    def card(self, pid):
        if pid not in self.cards:
            s = self.win.store
            p = s.person(pid)
            lines = []
            for key, sign in (("birth", "ur."), ("death", "zm.")):
                v = s.vital(pid, key)
                if v and (v["year"] is not None or key == "death"):
                    lines.append(sign + " " + (str(GeneDate.from_row(v)) or "data nieznana"))
            avatar = None
            if p["portrait"]:
                try:
                    avatar = portrait_pixbuf(self.win.lib.path(p["portrait"]), p, 144)
                except GLib.Error:
                    pass
            self.cards[pid] = name(p), lines, avatar, person_initials(p)
        return self.cards[pid]

    def close_add(self):
        self.add_owner = None
        self.relation_buttons.clear()

    def toggle_add(self, node):
        was_open = self.add_owner == node
        self.close_add()
        if not was_open:
            self.add_owner = node
            pid = self.scene.person_id(node)
            side = -109 if self.sexes[pid] == "female" else 109
            self.relation_buttons = {
                "father": (-40, -54), "mother": (40, -54),
                "spouse": (side, 0),
                "brother": (-side, -18), "sister": (-side, 18),
                "son": (-40, 58), "daughter": (40, 58),
            }
            for role in self.win.store.parent_roles(pid).values():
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
        key = (nav.center, nav.page, nav.earlier, nav.collapsed, nav.revealed)
        if not self.horizontal and key != self.viewport:
            self.scene = layout(
                self.graph, nav.center, w, h - 48, nav.page, nav.earlier, self.spouses,
                sexes=self.sexes, names=self.names, births=self.births, collapsed=nav.collapsed,
                revealed=nav.revealed,
            )
            self.viewport = key
        scene = self.scene
        if not scene or not scene.nodes:
            return
        if self.fit_requested:
            xs, ys = zip(*scene.nodes.values())
            self.scale = min(
                DEFAULT_SCALE,
                max(1, w - (112 if self.horizontal else 32)) / (max(xs) - min(xs) + 248),
                max(1, h - TOOLS_HEIGHT - 38) / (max(ys) - min(ys) + 146),
            )
            self.view_center = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
            self.fit_requested = False
        focus = scene.focus_node(nav.center)
        cx, cy = self.view_center or scene.nodes[focus]
        self.ox = w / 2 - cx * self.scale
        self.oy = (h - TOOLS_HEIGHT) / 2 - cy * self.scale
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
        for node, (x, y) in scene.nodes.items():
            pid = scene.person_id(node)
            text, dates, pic, initials = self.card(pid)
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
                ink(cr, accent)
                centered_text(cr, initials, x - 64, y, "Cantarell Bold", 14)
            cr.restore()
            title = card_label(cr, text, 13, bold=True, lines=2)
            if len(dates) == 2 and title.get_line_count() == 2 and self.more_action(node):
                title_width = MORE_MARKER_X - CARD_BUTTON_RADIUS - CARD_TEXT_X - 4
                title = card_label(cr, text, 13, bold=True, lines=2, width=title_width)
            labels = [(title, fg)]
            labels.extend((card_label(cr, date, 11), sub) for date in dates)
            heights = [label.get_pixel_size()[1] for label, _ in labels]
            row_y = y - (sum(heights) + len(labels) - 1) / 2 - (2 if dates else 0)
            for (label, color), height in zip(labels, heights):
                ink(cr, color)
                cr.move_to(x + CARD_TEXT_X, row_y)
                PangoCairo.show_layout(cr, label)
                row_y += height + 1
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

        for node, (x, y) in scene.nodes.items():
            icon_button(cr, x, y + ADD_Y, CARD_BUTTON_RADIUS, "−" if node == self.add_owner else "+", card, accent)
            if self.more_action(node):
                icon_button(cr, x + MORE_MARKER_X, y + MORE_MARKER_Y, CARD_BUTTON_RADIUS, "…", card, accent)
        if self.add_owner in scene.nodes:
            x, y = scene.nodes[self.add_owner]
            for action, (dx, dy) in self.relation_buttons.items():
                icon_button(cr, x + dx, y + dy, RELATION_RADIUS, RELATION_ICONS[action], card, accent)

    def more_action(self, pid):
        scene = self.scene
        if pid in scene.collapsed:
            return "expand"
        if pid in scene.hidden or pid in scene.hidden_siblings or pid in scene.hidden_children:
            return "more"
        return None

    def target(self, sx, sy):
        if not self.scene or not self.scene.nodes:
            return None, None
        xx, yy = (sx - self.ox) / self.scale, (sy - self.oy) / self.scale
        if self.add_owner in self.scene.nodes:
            x, y = self.scene.nodes[self.add_owner]
            for action, (dx, dy) in self.relation_buttons.items():
                if math.hypot(xx - x - dx, yy - y - dy) <= RELATION_RADIUS:
                    return self.add_owner, action
        for node, (x, y) in self.scene.nodes.items():
            if math.hypot(xx - x, yy - y - ADD_Y) <= CARD_BUTTON_RADIUS:
                return node, "add"
            action = self.more_action(node)
            if action and math.hypot(
                xx - x - MORE_MARKER_X, yy - y - MORE_MARKER_Y,
            ) <= CARD_BUTTON_RADIUS:
                return node, action
            if abs(xx - x) <= 90 and abs(yy - y) <= 38:
                return node, "card"
        return None, None

    def tooltip(self, _w, x, y, _keyboard, t):
        node, kind = self.target(x, y)
        if node is not None:
            labels = {
                **ACTIONS, "expand": "Rozwiń gałąź",
                "add": "Zamknij akcje" if node == self.add_owner else "Dodaj krewnego",
            }
            if kind == "card":
                title, dates, *_ = self.card(self.scene.person_id(node))
                t.set_text("\n".join([title, *dates]))
            elif kind == "more":
                families = [
                    f"{label} ({len(people[node])})"
                    for label, people in (
                        ("rodzeństwo", self.scene.hidden_siblings), ("dzieci", self.scene.hidden_children)
                    )
                    if node in people
                ]
                t.set_text("Pokaż " + (" i ".join(families) if families else "dalsze powiązania"))
            else:
                t.set_text(labels[kind])
        return node is not None

    def toggle_branch(self, pid):
        if self.pop:
            self.pop.popdown()
        self.win.nav.toggle_branch(pid)
        self.queue_draw()

    def hit(self, g, _n, x, y):
        mouse_button = g.get_current_button()
        if getattr(self, "moved", False) and mouse_button == 1:
            return
        node, kind = self.target(x, y)
        if kind == "add" and mouse_button != 3:
            self.toggle_add(node)
            return
        self.close_add()
        self.queue_draw()
        if node is None:
            return
        pid = self.scene.person_id(node)
        if kind == "expand":
            self.toggle_branch(pid)
        elif kind == "more":
            family = self.scene.hidden_siblings.get(pid, set()) | self.scene.hidden_children.get(pid, set())
            if family:
                nav = self.win.nav
                nav.collapsed -= {
                    owner for owner in nav.collapsed
                    if not family.isdisjoint(branch_relatives(self.graph, nav.center, owner))
                }
                nav.show_family(pid, family)
            else:
                self.win.focus_person(pid, True)
        elif kind == "card" and mouse_button == 3:
            if self.horizontal:
                return
            nav = self.win.nav
            buttons = []
            if branch_relatives(self.graph, nav.center, pid):
                title = "Rozwiń gałąź" if pid in self.scene.collapsed else "Zwiń gałąź"
                buttons.append(button(title, lambda: self.toggle_branch(pid), "flat"))
            if any(anchor == pid for anchor, _ in nav.revealed):
                def hide_family():
                    self.pop.popdown()
                    nav.hide_family(pid)
                    self.queue_draw()

                buttons.append(button("Ukryj dodane karty", hide_family, "flat"))
            if buttons:
                self.show_menu(x, y, buttons)
        elif kind == "card":
            self.win.inspect(pid)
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
