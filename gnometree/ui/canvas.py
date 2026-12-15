import math
from colorsys import hls_to_rgb, rgb_to_hls
from collections import defaultdict
from datetime import date
from enum import Enum, auto
from functools import lru_cache

import cairo

from ..chronological import MISSING_TAIL, YEAR_WIDTH, layout_chronological_rosette
from ..dates import GeneDate, year_coordinate
from ..family import ACTIONS, SEX, name, person_initials
from ..i18n import gettext as tr
from ..lifespan import OPEN_END_WIDTH, ROW_HEIGHT, YEAR_PIXELS, Lifespan, layout_lifespans, select_lifespan_family
from ..tree import (
    ANCESTORS, DESCENDANTS, ROSETTE_CENTER_RADIUS, ROSETTE_RADIAL_START, ROSETTE_START_ANGLE,
    layout, layout_ancestor_rosette, layout_descendant_rosette, layout_hourglass,
    rosette_ring_radius,
)
from .gtk import Adw, Gdk, GLib, Gtk, Pango, PangoCairo
from .lifespan import AXIS_HEIGHT, draw_timeline, timeline_target
from .portrait import portrait_pixbuf
from .widgets import ERRORS, box, button


MORE_MARKER_X = 66
MORE_MARKER_Y = -38
ADD_Y = 42
CARD_BUTTON_RADIUS = 12
CARD_TEXT_X = -39
RELATION_RADIUS = 15
DEFAULT_SCALE = 1.0
MIN_SCALE = 0.1
TOOLS_HEIGHT = 42
TIMELINE_GUTTER = 11
RELATION_ICONS = {
    "father": "♂", "mother": "♀", "son": "♂", "daughter": "♀",
    "spouse": "♡", "brother": "♂", "sister": "♀",
}

FALLBACK_ACCENT_HUE = 145 / 360


def hue_color(hue, lightness, saturation):
    return "".join(f"{round(channel * 255):02x}" for channel in hls_to_rgb(hue, lightness, saturation))


@lru_cache(maxsize=32)
def tree_palette(hue, dark):
    accent = hue_color(hue, 0.74 if dark else 0.29, 0.48)
    lightness, muted_lightness, neutral = (
        (0.27, 0.24, ("43484b", "383a3c")) if dark else
        (0.88, 0.86, ("e8eaeb", "dce0e1"))
    )
    fills = {"unknown": neutral}
    # Two neighboring hues leave the system accent distinct for outlines and controls.
    for sex, offset in (("male", 45), ("female", -45)):
        neighbor = (hue + offset / 360) % 1
        fills[sex] = (
            hue_color(neighbor, lightness, 0.38 if dark else 0.63),
            hue_color(neighbor, muted_lightness, 0.14 if dark else 0.18),
        )
    return accent, fills


class TreeView(Enum):
    VERTICAL = auto()
    HOURGLASS = auto()
    ROSETTE = auto()
    DESCENDANT_ROSETTE = auto()
    CHRONOLOGICAL_ROSETTE = auto()
    LIFESPAN = auto()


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


def annular_sector(cr, inner, outer, start, end):
    cr.new_sub_path()
    cr.arc(0, 0, outer, start, end)
    cr.arc_negative(0, 0, inner, end, start)
    cr.close_path()


def rosette_cluster_spans(caption):
    # LayoutIter reads Pango's own UTF-8 buffer, including the clusters generated for ellipses.
    iterator = caption.get_iter()
    spans = defaultdict(list)
    while True:
        line = iterator.get_line_readonly()
        cluster = iterator.get_cluster_extents()[1]
        if cluster.width:
            line_x = iterator.get_line_extents()[1].x
            left = (cluster.x - line_x) / Pango.SCALE
            right = (cluster.x + cluster.width - line_x) / Pango.SCALE
            spans[line.start_index].append((left, right))
        if not iterator.next_cluster():
            return spans


def draw_arc_line(cr, line, spans, radius, angle, *, outward):
    if not spans:
        return
    ink_extent, logical = line.get_extents()

    # Reuse the shaped line for every strip, with a different tangent for each cluster.
    ink_left = ink_extent.x / Pango.SCALE
    ink_right = (ink_extent.x + ink_extent.width) / Pango.SCALE
    y = ink_extent.y / Pango.SCALE
    height = ink_extent.height / Pango.SCALE
    line_center = logical.width / (2 * Pango.SCALE)
    # Rasterize once at the viewport's resolution before rotating each strip.
    image_x, image_y = math.floor(ink_left) - 1, math.floor(y) - 1
    device_scale = max(cr.get_target().get_device_scale())
    resolution = max(2, device_scale * math.hypot(*cr.user_to_device_distance(1, 0)))
    image = cairo.ImageSurface(
        cairo.FORMAT_ARGB32,
        math.ceil((ink_right - image_x + 1) * resolution),
        math.ceil((y + height - image_y + 1) * resolution),
    )
    image.set_device_scale(resolution, resolution)
    line_cr = cairo.Context(image)
    line_cr.set_source(cr.get_source())
    line_cr.move_to(-image_x, -image_y)
    PangoCairo.show_layout_line(line_cr, line)

    turn = -1 if outward else 1
    for index, (left, right) in enumerate(spans):
        center = (left + right) / 2
        bearing = angle + turn * (center - line_center) / radius
        if index == 0:
            left = min(left, ink_left)
        if index == len(spans) - 1:
            right = max(right, ink_right)
        cr.save()
        cr.translate(radius * math.cos(bearing), radius * math.sin(bearing))
        cr.rotate(bearing + turn * math.pi / 2)
        cr.new_path()
        cr.rectangle(left - center, y, right - left, height)
        cr.clip()
        cr.set_source_surface(image, image_x - center, image_y)
        cr.paint()
        cr.restore()


def rosette_lines(caption, top, direction):
    iterator = caption.get_iter()
    lines = []
    while True:
        line = iterator.get_line_readonly()
        extent = line.get_extents()[1]
        baseline = top + direction * iterator.get_baseline() / Pango.SCALE
        edge = extent.y if direction > 0 else -(extent.y + extent.height)
        inner_edge = baseline + edge / Pango.SCALE
        lines.append((line, baseline, inner_edge, extent.width / Pango.SCALE))
        if not iterator.next_line():
            return lines


def rosette_caption(cr, title, dates, inner, outer, angle, sweep, *, outward=False):
    sweep *= 0.88
    direction = 1 if outward else -1
    start, stop = (inner + 7, outer - 7) if outward else (outer - 7, inner + 7)
    # Stack the dates below the name in the reading direction and fit each arc at its radius.
    for name_size, date_size, line_limit, allow_ellipsis in (
        (16, 12, 2, False), (14, 11, 3, False), (12, 10, 3, False), (12, 10, 2, True),
        (12, 10, 1, True),
    ):
        top = start
        layouts = []
        inset = float("inf")
        paragraphs = [(title, name_size, True)] + [(date, date_size, False) for date in dates]
        for text, size, bold in paragraphs:
            radius = top if outward else top - size
            width = max(24, min(210, int(radius * sweep)))
            caption = card_label(cr, text, size, bold=bold, lines=line_limit, width=width)
            caption.get_context().set_round_glyph_positions(False)
            while True:
                lines = rosette_lines(caption, top, direction)
                limit = min((int(edge * sweep) for _, _, edge, used in lines if used > edge * sweep),
                            default=width)
                if limit < 24 or limit >= width:
                    break
                width = limit
                caption.set_width(width * Pango.SCALE)
            bottom = top + direction * caption.get_size()[1] / Pango.SCALE
            if (stop - bottom) * direction < 0 or limit < 24 or (caption.is_ellipsized() and not allow_ellipsis):
                break
            if not outward:
                inset = min(inset, *(edge - used / sweep for _, _, edge, used in lines))
            layouts.append((caption, lines))
            top = bottom + direction
        else:
            # Move the block toward the middle without crossing the edge of a sector.
            inset = max(0, min(inset, (stop - top) * direction / 2))
            for caption, lines in layouts:
                spans = rosette_cluster_spans(caption)
                for line, baseline, _, _ in lines:
                    draw_arc_line(cr, line, spans[line.start_index], baseline + direction * inset, angle,
                                  outward=outward)
            return True
    return False


def rosette_center_caption(cr, title, dates):
    width = int(ROSETTE_CENTER_RADIUS * 1.5)
    labels = [card_label(cr, title, 16, bold=True, lines=2, width=width)]
    labels.extend(card_label(cr, date, 12, lines=2, width=width) for date in dates)
    heights = [label.get_pixel_size()[1] for label in labels]
    draw_rosette_caption_block(cr, labels, heights, width, gap=3)


def draw_rosette_caption_block(cr, labels, heights, width, gap):
    y = -(sum(heights) + gap * (len(labels) - 1)) / 2
    for label, height in zip(labels, heights):
        label.set_alignment(Pango.Alignment.CENTER)
        cr.move_to(-width / 2, y)
        PangoCairo.show_layout(cr, label)
        y += height + gap


def rosette_radial_caption(cr, title, dates, inner, outer, angle, sweep):
    padding = 8
    width = int(outer - inner - 2 * padding)
    # The inner end of the label has the least room between the sector's sides.
    available_height = 2 * (inner + padding) * math.tan(sweep / 2) - 6
    date_text = " · ".join(dates)
    gap = 2
    for title_size, date_size, line_limit, allow_ellipsis in (
        (16, 12, 2, False), (14, 11, 2, False), (12, 10, 2, False), (14, 10, 1, True),
    ):
        labels = [card_label(cr, title, title_size, bold=True, lines=line_limit, width=width)]
        if date_text:
            labels.append(card_label(cr, date_text, date_size, lines=line_limit, width=width))
        heights = [label.get_pixel_size()[1] for label in labels]
        if sum(heights) + gap * (len(labels) - 1) > available_height:
            continue
        if allow_ellipsis or not any(label.is_ellipsized() for label in labels):
            break
    else:
        return

    radius = (inner + outer) / 2
    cr.save()
    cr.translate(radius * math.cos(angle), radius * math.sin(angle))
    # Flip the radial baseline in the left half so the feet of the letters point down.
    cr.rotate(angle + math.pi if math.cos(angle) < 0 else angle)
    draw_rosette_caption_block(cr, labels, heights, width, gap)
    cr.restore()


class TreeCanvas(Gtk.DrawingArea):
    def __init__(self, win):
        super().__init__(hexpand=True, vexpand=True, focusable=True)
        self.win = win
        self.graph = {}
        self.hovered = None
        self.scale = DEFAULT_SCALE
        self.view_center = None
        self.ox = self.oy = 0
        self.fit_requested = False
        self.cards = {}
        self.vital_labels = {}
        self.scene = None
        self.rosette = None
        self.lifespan_family = None
        self.lifespan_offset = None
        self.viewport = None
        self.mode = TreeView.VERTICAL
        self.add_owner = None
        self.relation_buttons = {}
        self.pending_profile = None
        self.profile_timeout = None
        self.connect("unmap", self.cancel_profile_click)
        self.set_draw_func(self.draw)
        self.click = Gtk.GestureClick(button=0)
        self.click.connect("pressed", self.click_pressed)
        self.click.connect("released", self.hit)
        self.add_controller(self.click)
        self.drag = Gtk.GestureDrag(button=1)
        self.drag.connect("drag-begin", self.drag_begin)
        self.drag.connect("drag-update", self.drag_move)
        self.add_controller(self.drag)
        wheel = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.BOTH_AXES)
        wheel.connect("scroll", self.scroll)
        self.add_controller(wheel)
        pointer = Gtk.EventControllerMotion()
        pointer.connect("motion", self.hover)
        pointer.connect("leave", lambda *_: self.set_hover(None))
        self.add_controller(pointer)
        self.set_has_tooltip(True)
        self.connect("query-tooltip", self.tooltip)
        style = Adw.StyleManager.get_default()
        style.connect_object("notify::dark", TreeCanvas.update_palette, self)
        if hasattr(style, "get_accent_color_rgba"):
            style.connect_object("notify::accent-color-rgba", TreeCanvas.update_palette, self)
        self.update_palette()
        self.pop = None

    def reload(self):
        self.spouses = self.win.store.spouse_pairs()
        self.graph = self.win.store.graph(self.spouses)
        people = self.win.store.rows("SELECT id, sex, given, surname FROM person")
        self.sexes = {p["id"]: p["sex"] for p in people}
        self.death_dates = {
            row["person_id"]: GeneDate.from_row(row)
            for row in self.win.store.rows("SELECT * FROM vitals WHERE type='death'")
        }
        self.deceased = self.death_dates.keys()
        self.hovered = None
        self.names = {p["id"]: (p["surname"].casefold(), p["given"].casefold()) for p in people}
        self.person_labels = {p["id"]: (name(p), person_initials(p)) for p in people}
        self.birth_dates = {
            row["person_id"]: GeneDate.from_row(row)
            for row in self.win.store.rows("SELECT * FROM vitals WHERE type='birth' AND year IS NOT NULL")
        }
        self.lifespan_evidence = None
        self.births = {pid: when.start.bound().toordinal() for pid, when in self.birth_dates.items()}
        nav = self.win.nav
        nav.collapsed = nav.collapsed.intersection(self.names)
        nav.revealed = tuple(pair for pair in nav.revealed if all(pid in self.names for pid in pair))
        nav.lifespan_revealed = tuple(pid for pid in nav.lifespan_revealed if pid in self.names)
        self.home = self.win.store.home
        self.cards.clear()
        self.vital_labels.clear()
        self.close_add()
        self.viewport = None
        self.refresh_layout()
        self.queue_draw()

    def set_tree_view(self, mode):
        if self.mode is mode:
            return
        self.mode = mode
        self.hovered = None
        if self.pop:
            self.pop.popdown()
        self.viewport = None
        self.scene = None
        self.rosette = None
        self.lifespan_offset = None
        self.recenter(reset_scale=True)
        self.refresh_layout()
        if mode is not TreeView.VERTICAL:
            self.fit()

    def refresh_layout(self):
        nav = self.win.nav
        if self.mode is TreeView.LIFESPAN:
            self.lifespan_family = select_lifespan_family(
                self.graph, nav.center, self.spouses, names=self.names, sexes=self.sexes,
                revealed=nav.lifespan_revealed, depth=nav.vertical_depth,
            )
            if self.lifespan_evidence is None:
                self.lifespan_evidence = defaultdict(list)
                for pid, year, month, day in self.win.store.lifespan_evidence():
                    self.lifespan_evidence[pid].append(year_coordinate(date(year, month, day)))
            self.lifespan_people = {
                pid: Lifespan(pid, self.birth_dates.get(pid), self.death_dates.get(pid), pid in self.deceased,
                              tuple(self.lifespan_evidence[pid]))
                for pid in self.lifespan_family.people
            }
            self.lifespan_layout = None
            self.lifespan_offset = None
        elif self.mode is TreeView.HOURGLASS:
            self.scene = layout_hourglass(self.graph, nav.center, nav.hourglass_depths, names=self.names)
            self.win.update_generation_controls(self.scene.generations)
        elif self.mode is TreeView.ROSETTE:
            self.rosette = layout_ancestor_rosette(self.win.store.parent_roles, nav.center, nav.rosette_depth)
            self.win.update_generation_controls({ANCESTORS: (len(self.rosette.rings), self.rosette.can_expand)})
        elif self.mode is TreeView.CHRONOLOGICAL_ROSETTE:
            self.rosette = layout_chronological_rosette(
                self.win.store.parent_roles, nav.center, self.birth_dates, nav.chronological_rosette_depth,
            )
            self.win.update_generation_controls({ANCESTORS: (len(self.rosette.rings), self.rosette.can_expand)})
        elif self.mode is TreeView.DESCENDANT_ROSETTE:
            self.rosette = layout_descendant_rosette(
                self.graph, nav.center, nav.descendant_rosette_depth, names=self.names, births=self.births,
            )
            self.win.update_generation_controls({DESCENDANTS: (len(self.rosette.rings), self.rosette.can_expand)})

    def change_generation_depth(self, direction, step):
        if self.rosette is not None:
            depth, can_expand = len(self.rosette.rings), self.rosette.can_expand
        else:
            depth, can_expand = self.scene.generations[direction]
        if (step > 0 and can_expand) or (step < 0 and depth > 0):
            if self.mode is TreeView.ROSETTE:
                self.win.nav.rosette_depth = depth + step
            elif self.mode is TreeView.CHRONOLOGICAL_ROSETTE:
                self.win.nav.chronological_rosette_depth = depth + step
            elif self.mode is TreeView.DESCENDANT_ROSETTE:
                self.win.nav.descendant_rosette_depth = depth + step
            else:
                self.win.nav.hourglass_depths[direction] = depth + step
            self.refresh_layout()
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

    def scroll(self, controller, dx, dy):
        if self.mode is TreeView.LIFESPAN and self.view_center is not None:
            state = controller.get_current_event_state()
            if not state & Gdk.ModifierType.CONTROL_MASK:
                x, y = self.view_center
                if state & Gdk.ModifierType.SHIFT_MASK:
                    dx, dy = dx + dy, 0
                self.view_center = x + dx * ROW_HEIGHT / (YEAR_PIXELS * self.scale), y + dy * ROW_HEIGHT
                self.queue_draw()
                return True
        if dy:
            self.scale_by(1.13 if dy < 0 else 1 / 1.13)
        return True

    def drag_begin(self, *args):
        self.origin = self.view_center
        if self.origin is None:
            if self.rosette and self.rosette.center is not None:
                self.origin = (0, 0)
            elif self.scene:
                self.origin = self.scene.nodes.get(self.scene.focus_node(self.win.nav.center))
        self.moved = False

    def drag_move(self, _g, dx, dy):
        if self.origin is not None and abs(dx) + abs(dy) > 4:
            self.cancel_profile_click()
            self.moved = True
            if self.mode is TreeView.LIFESPAN:
                self.view_center = self.origin[0] - dx / (YEAR_PIXELS * self.scale), self.origin[1] - dy
            else:
                self.view_center = self.origin[0] - dx / self.scale, self.origin[1] - dy / self.scale
            self.queue_draw()

    def update_palette(self, *_):
        style = Adw.StyleManager.get_default()
        self.accent_hue = FALLBACK_ACCENT_HUE
        if hasattr(style, "get_accent_color_rgba"):
            color = style.get_accent_color_rgba()
            self.accent_hue = rgb_to_hls(color.red, color.green, color.blue)[0]
        self.queue_draw()

    def person_fill(self, pid, dark):
        _, fills = tree_palette(self.accent_hue, dark)
        preferences = self.win.preferences.values
        sex = self.sexes[pid] if preferences["color_by_sex"] else "unknown"
        shaded = preferences["shade_deceased"] and pid in self.deceased
        return fills[sex][shaded]

    def date_lines(self, pid):
        if pid not in self.vital_labels:
            lines = []
            for key, sign in (("birth", tr("ur.")), ("death", tr("zm."))):
                v = self.win.store.vital(pid, key)
                if v and (v["year"] is not None or key == "death"):
                    lines.append(sign + " " + (str(GeneDate.from_row(v)) or tr("data nieznana")))
            self.vital_labels[pid] = lines
        return self.vital_labels[pid]

    def card(self, pid):
        if pid not in self.cards:
            p = self.win.store.person(pid)
            avatar = None
            if p["portrait"]:
                try:
                    avatar = portrait_pixbuf(self.win.lib.path(p["portrait"]), p, 144)
                except ERRORS:
                    pass
            self.cards[pid] = name(p), self.date_lines(pid), avatar, person_initials(p)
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
        bg, card, line, fg, sub, avatarbg = (
            ("202622", "2e3831", "607367", "f0f5ef", "d1ddd3", "40584a")
            if dark
            else ("f3f6f1", "ffffff", "a3b6a8", "203d2c", "465a50", "e0ede2")
        )
        accent, _ = tree_palette(self.accent_hue, dark)
        ink(cr, bg)
        cr.paint()
        ink(cr, "354039" if dark else "d6e0d6")
        for x in range(10, w, 22):
            for y in range(10, h, 22):
                cr.rectangle(x, y, 1.3, 1.3)
        cr.fill()
        nav = self.win.nav
        if self.mode is TreeView.LIFESPAN:
            self.draw_lifespan_view(cr, w, h, fg, line, dark, accent)
            return
        if self.rosette is not None:
            if self.rosette.center is not None:
                if self.fit_requested:
                    diameter = 2 * self.rosette.radius
                    self.scale = min(DEFAULT_SCALE, max(1, w - 112) / diameter,
                                     max(1, h - TOOLS_HEIGHT - 32) / diameter)
                    self.view_center = None
                    self.fit_requested = False
                self.transform(cr, w, h, (0, 0))
                if self.mode is TreeView.CHRONOLOGICAL_ROSETTE:
                    self.draw_chronological_rosette(cr, nav.detail, dark, accent, fg)
                else:
                    self.draw_rosette(cr, nav.detail, dark, accent, fg)
            return
        key = (nav.center, nav.page, nav.earlier, nav.collapsed, nav.revealed, nav.vertical_depth)
        if self.mode is TreeView.VERTICAL and key != self.viewport:
            self.scene = layout(
                self.graph, nav.center, w, h - 48, nav.page, nav.earlier, self.spouses,
                sexes=self.sexes, names=self.names, births=self.births, collapsed=nav.collapsed,
                revealed=nav.revealed, depth=nav.vertical_depth,
            )
            self.viewport = key
        scene = self.scene
        if not scene or not scene.nodes:
            return
        if self.fit_requested:
            xs, ys = zip(*scene.nodes.values())
            self.scale = min(
                DEFAULT_SCALE,
                max(1, w - (112 if self.mode is TreeView.HOURGLASS else 32)) / (max(xs) - min(xs) + 248),
                max(1, h - TOOLS_HEIGHT - 38) / (max(ys) - min(ys) + 146),
            )
            self.view_center = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
            self.fit_requested = False
        self.transform(cr, w, h, scene.nodes[scene.focus_node(nav.center)])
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
            ink(cr, self.person_fill(pid, dark))
            cr.fill_preserve()
            if pid == nav.detail:
                ink(cr, accent)
                cr.set_line_width(3.2)
            elif pid == nav.center:
                ink(cr, accent)
                cr.set_line_width(2.4)
            elif pid == self.hovered:
                ink(cr, fg)
                cr.set_line_width(1.6)
            else:
                ink(cr, line)
                cr.set_line_width(1)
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

    def transform(self, cr, width, height, center):
        cx, cy = self.view_center or center
        self.ox = width / 2 - cx * self.scale
        self.oy = (height - TOOLS_HEIGHT) / 2 - cy * self.scale
        cr.translate(self.ox, self.oy)
        cr.scale(self.scale, self.scale)

    def draw_rosette(self, cr, detail, dark, accent, fg):
        empty, border = ("242a26", "6d7d73") if dark else ("f5f7f3", "9daf9f")
        start = ROSETTE_START_ANGLE
        left, top, right, bottom = cr.clip_extents()
        has_radial_rings = len(self.rosette.rings) >= ROSETTE_RADIAL_START
        show_labels = not has_radial_rings or self.scale >= 0.4
        show_dates = not has_radial_rings or self.scale >= 0.7
        for generation, sectors in enumerate(self.rosette.rings, 1):
            inner = rosette_ring_radius(generation - 1)
            outer = rosette_ring_radius(generation)
            middle = (inner + outer) / 2
            annular_sector(cr, inner, outer, start, start + math.tau)
            ink(cr, empty)
            cr.fill()
            for sector in sectors:
                if sector.person is not None:
                    first = start + math.tau * sector.start
                    last = start + math.tau * sector.end
                    annular_sector(cr, inner, outer, first, last)
                    ink(cr, self.person_fill(sector.person, dark))
                    cr.fill()

            ink(cr, border)
            cr.set_line_width(1.4)
            cr.new_sub_path()
            cr.arc(0, 0, inner, 0, math.tau)
            # At deep generations only draw dividers that can be distinguished at this zoom.
            if 1 < len(sectors) <= math.tau * middle * self.scale / 3:
                for sector in sectors:
                    angle = start + math.tau * sector.start
                    dx, dy = math.cos(angle), math.sin(angle)
                    cr.move_to(inner * dx, inner * dy)
                    cr.line_to(outer * dx, outer * dy)
            cr.stroke()

            radial = generation >= ROSETTE_RADIAL_START
            # A conservative bound avoids shaping labels well outside the viewport while panning.
            reach = (outer - inner) / 2 + (40 if radial else 110)
            for sector in sectors:
                pid = sector.person
                if pid is None:
                    continue
                first = start + math.tau * sector.start
                sweep = math.tau * (sector.end - sector.start)
                if pid == detail or pid == self.hovered:
                    annular_sector(cr, inner + 2, outer - 2, first, first + sweep)
                    ink(cr, accent if pid == detail else fg)
                    cr.set_line_width(3.2 if pid == detail else 1.6)
                    cr.stroke()
                available = middle * sweep * self.scale
                if not show_labels or (not radial and available < 24):
                    continue
                angle = first + sweep / 2 if len(sectors) > 1 else -math.pi / 2
                x, y = middle * math.cos(angle), middle * math.sin(angle)
                if not (left - reach <= x <= right + reach and top - reach <= y <= bottom + reach):
                    continue
                title, initials = self.person_labels[pid]
                ink(cr, fg)
                if radial:
                    dates = self.date_lines(pid) if show_dates else ()
                    rosette_radial_caption(cr, title, dates, inner, outer, angle, sweep)
                else:
                    outward = math.sin(angle) > 0
                    if available >= 38:
                        dates = self.date_lines(pid) if show_dates else ()
                        if rosette_caption(cr, title, dates, inner, outer, angle, sweep, outward=outward):
                            continue
                        if dates and rosette_caption(cr, title, (), inner, outer, angle, sweep, outward=outward):
                            continue
                    rosette_caption(cr, initials, (), inner, outer, angle, sweep, outward=outward)

        if self.rosette.rings:
            cr.new_sub_path()
            cr.arc(0, 0, self.rosette.radius, 0, math.tau)
            ink(cr, border)
            cr.set_line_width(1.4)
            cr.stroke()
        self.draw_rosette_center(cr, detail, dark, accent, fg)

    def draw_rosette_center(self, cr, detail, dark, accent, fg, *, uncertain=False):
        cr.new_sub_path()
        cr.arc(0, 0, ROSETTE_CENTER_RADIUS, 0, math.tau)
        center = self.rosette.center
        ink(cr, self.person_fill(center, dark))
        cr.fill_preserve()
        ink(cr, accent)
        cr.set_line_width(3.2 if center in (detail, self.hovered) else 2.4)
        if uncertain:
            cr.set_dash([3, 5])
        cr.stroke()
        cr.set_dash([])
        title, _initials = self.person_labels[center]
        dates = self.date_lines(center)
        ink(cr, fg)
        rosette_center_caption(cr, title, dates)

    def draw_chronological_rosette(self, cr, detail, dark, accent, fg):
        rosette = self.rosette
        left, top, right, bottom = cr.clip_extents()
        gutter = TIMELINE_GUTTER / self.scale if rosette.origin is not None else 0
        cr.save()
        # Leave the two halves of the first parent divider clear for the year labels.
        cr.rectangle(left, top, right - left, max(0, -gutter - top))
        cr.rectangle(left, max(top, gutter), right - left, max(0, bottom - max(top, gutter)))
        cr.clip()

        border = "77867d" if dark else "7e8d82"
        center_color = self.person_fill(rosette.center, dark)
        for side, missing in enumerate(rosette.missing_center_parents):
            if missing:
                start = ROSETTE_START_ANGLE + side * math.pi
                self.rosette_tail(cr, ROSETTE_CENTER_RADIUS, MISSING_TAIL, start, start + math.pi, center_color)

        for ring in rosette.rings:
            for sector in ring:
                start = ROSETTE_START_ANGLE + math.tau * sector.slot.start
                end = ROSETTE_START_ANGLE + math.tau * sector.slot.end
                color = self.person_fill(sector.slot.person, dark)
                annular_sector(cr, sector.inner, sector.outer, start, end)
                if sector.inner_fade:
                    gradient = cairo.RadialGradient(0, 0, sector.inner, 0, 0, sector.inner + sector.inner_fade)
                    rgb = tuple(int(color[i:i + 2], 16) / 255 for i in (0, 2, 4))
                    gradient.add_color_stop_rgba(0, *rgb, 0)
                    gradient.add_color_stop_rgba(1, *rgb, 1)
                    cr.set_source(gradient)
                else:
                    ink(cr, color)
                cr.fill()
                middle = (start + end) / 2
                for missing, first, last in zip(sector.missing_parents, (start, middle), (middle, end)):
                    tail = max(sector.outer_fade, MISSING_TAIL if missing else 0)
                    if tail:
                        self.rosette_tail(cr, sector.outer, tail, first, last, color)

        # Thin guides sit under captions. Draw every decade where zoom leaves room for its label.
        step = next((step for step in (10, 20, 50, 100, 200, 500, 1000, 2000, 5000)
                     if step * YEAR_WIDTH * self.scale >= 32), 10000)
        decades = tuple(rosette.decades(step))
        ink(cr, border)
        cr.set_line_width(0.7 / self.scale)
        cr.set_dash([2 / self.scale, 4 / self.scale])
        for _, radius in decades:
            cr.new_sub_path()
            cr.arc(0, 0, radius, 0, math.tau)
        cr.stroke()
        cr.set_dash([])

        for ring in rosette.rings:
            for sector in ring:
                start = ROSETTE_START_ANGLE + math.tau * sector.slot.start
                end = ROSETTE_START_ANGLE + math.tau * sector.slot.end
                self.draw_chronological_person(cr, sector, start, end, detail, border, accent, fg)
        cr.restore()

        ink(cr, fg)
        for year, radius in decades:
            if (radius - ROSETTE_CENTER_RADIUS) * self.scale >= 17:
                for side in (-1, 1):
                    centered_text(cr, str(year), side * radius, 0, "Cantarell Bold", 11 / self.scale)
        self.draw_rosette_center(cr, detail, dark, accent, fg, uncertain=rosette.center_uncertain)

    @staticmethod
    def rosette_tail(cr, radius, length, start, end, color):
        gradient = cairo.RadialGradient(0, 0, radius, 0, 0, radius + length)
        rgb = tuple(int(color[i:i + 2], 16) / 255 for i in (0, 2, 4))
        gradient.add_color_stop_rgba(0, *rgb, 1)
        gradient.add_color_stop_rgba(1, *rgb, 0)
        annular_sector(cr, radius, radius + length, start, end)
        cr.set_source(gradient)
        cr.fill()

    def draw_chronological_person(self, cr, sector, start, end, detail, border, accent, fg):
        pid = sector.slot.person
        inner, outer = sector.inner, sector.outer
        ink(cr, accent if pid == detail else fg if pid == self.hovered else border)
        cr.set_line_width((2 if pid in (detail, self.hovered) else 0.9) / self.scale)
        if not sector.outer_fade:
            cr.new_sub_path()
            cr.arc(0, 0, outer, start, end)
        # Keep the dividers from giving a sharp edge to an uncertain radial boundary.
        for angle in (start, end):
            dx, dy = math.cos(angle), math.sin(angle)
            cr.move_to((inner + sector.inner_fade) * dx, (inner + sector.inner_fade) * dy)
            cr.line_to((outer - sector.outer_fade) * dx, (outer - sector.outer_fade) * dy)
        cr.stroke()

        angle = (start + end) / 2
        outward = math.sin(angle) > 0
        sweep = end - start
        middle = (inner + outer) / 2
        if middle * sweep * self.scale < 24 or (outer - inner) * self.scale < 11:
            return
        title, initials = self.person_labels[pid]
        ink(cr, fg)
        dates = self.date_lines(pid)
        if not rosette_caption(cr, title, dates, inner, outer, angle, sweep, outward=outward):
            if not rosette_caption(cr, title, (), inner, outer, angle, sweep, outward=outward):
                rosette_caption(cr, initials, (), inner, outer, angle, sweep, outward=outward)

    def draw_lifespan_view(self, cr, width, height, fg, line, dark, accent):
        if not self.lifespan_people:
            return
        if self.lifespan_layout is None or self.lifespan_year_width != YEAR_PIXELS * self.scale:
            self.pack_lifespans()
        if self.fit_requested or self.view_center is None:
            first, last = self.lifespan_layout.years or (0, 0)
            if self.fit_requested:
                available = max(width * 0.6, width - 2 * (OPEN_END_WIDTH + 90))
                self.scale = min(DEFAULT_SCALE, max(1, available) / (max(1, last - first) * YEAR_PIXELS))
                self.pack_lifespans()
            self.view_center = ((first + last) / 2, 0)
            self.fit_requested = False
        center, scroll = self.view_center
        max_scroll = max(0, self.lifespan_layout.height + AXIS_HEIGHT + TOOLS_HEIGHT - height)
        scroll = min(max(0, scroll), max_scroll)
        self.view_center = center, scroll
        self.lifespan_offset = width / 2 - center * self.lifespan_year_width, scroll
        self.lifespan_hit_bottom = height - TOOLS_HEIGHT
        draw_timeline(self, cr, width, self.lifespan_hit_bottom, fg, line, dark, accent)

    def pack_lifespans(self):
        self.lifespan_year_width = YEAR_PIXELS * self.scale
        self.lifespan_layout = layout_lifespans(
            self.lifespan_people.values(), self.lifespan_year_width, names=self.names,
            hidden=self.lifespan_family.hidden,
        )

    def expand_lifespan_family(self, pid):
        hidden = self.lifespan_family.hidden.get(pid)
        if hidden:
            self.win.nav.lifespan_revealed += hidden
            if self.pop:
                self.pop.popdown()
            self.refresh_layout()
            self.queue_draw()

    def lifespan_menu(self, pid, x, y):
        def run(action):
            self.pop.popdown()
            action(pid)

        controls = [
            button(tr("Otwórz profil"), lambda: run(self.win.person_detail), "flat"),
            button(tr("Pokaż na drzewie"), lambda: run(self.win.focus_person), "flat"),
        ]
        if pid in self.lifespan_family.hidden:
            controls.append(button(tr("Pokaż dalszych krewnych"), lambda: self.expand_lifespan_family(pid), "flat"))
        self.show_menu(x, y, controls)

    def branch_label(self, pid):
        if pid == self.win.nav.center:
            return tr("Rozwiń boczne gałęzie") if pid in self.scene.collapsed else tr("Zwiń boczne gałęzie")
        return tr("Rozwiń gałąź") if pid in self.scene.collapsed else tr("Zwiń gałąź")

    def more_action(self, pid):
        scene = self.scene
        if pid in scene.collapsed:
            return "expand"
        if pid in scene.hidden or pid in scene.hidden_siblings or pid in scene.hidden_children:
            return "more"
        return None

    def target(self, sx, sy):
        if self.mode is TreeView.LIFESPAN:
            if self.lifespan_offset is None or sy >= self.lifespan_hit_bottom:
                return None, None
            return timeline_target(
                self.lifespan_layout, *self.lifespan_offset, sx, sy,
            )
        if self.rosette and self.rosette.center is not None:
            x, y = (sx - self.ox) / self.scale, (sy - self.oy) / self.scale
            if self.mode is TreeView.CHRONOLOGICAL_ROSETTE:
                gutter = TIMELINE_GUTTER / self.scale if self.rosette.origin is not None else 0
                pid = self.rosette.person_at(x, y, gutter=gutter)
            else:
                pid = self.rosette.person_at(x, y)
            return (pid, "card") if pid is not None else (None, None)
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

    def hover(self, _controller, x, y):
        node, kind = self.target(x, y)
        pid = self.scene.person_id(node) if kind == "card" and self.scene else node
        self.set_hover(pid if kind == "card" else None)

    def set_hover(self, pid):
        if pid != self.hovered:
            self.hovered = pid
            self.queue_draw()

    def tooltip(self, _w, x, y, _keyboard, t):
        node, kind = self.target(x, y)
        if node is not None:
            labels = {
                **ACTIONS,
                "add": tr("Zamknij akcje") if node == self.add_owner else tr("Dodaj krewnego"),
            }
            if kind == "card":
                pid = self.scene.person_id(node) if self.scene else node
                title, _initials = self.person_labels[pid]
                sex = tr("Płeć: {sex}").format(sex=tr(SEX[self.sexes[pid]]))
                lines = [title, sex, *self.date_lines(pid)]
                if self.mode is TreeView.LIFESPAN:
                    person = self.lifespan_people[pid]
                    if person.birth is None:
                        lines.append(tr("Nieznana data urodzenia"))
                    if not person.death_recorded:
                        lines.append(tr("Brak informacji o zgonie"))
                t.set_text("\n".join(lines))
            elif kind == "expand":
                t.set_text(self.branch_label(node))
            elif kind == "lifespan-more":
                t.set_text(tr("Pokaż dalszych krewnych"))
            elif kind == "more":
                families = [
                    f"{label} ({len(people[node])})"
                    for label, people in (
                        (tr("rodzeństwo"), self.scene.hidden_siblings), (tr("dzieci"), self.scene.hidden_children)
                    )
                    if node in people
                ]
                t.set_text(tr("Pokaż {relatives}").format(relatives=tr(" i ").join(families))
                           if families else tr("Pokaż dalsze powiązania"))
            else:
                t.set_text(tr(labels[kind]))
        return node is not None

    def toggle_branch(self, pid):
        if self.pop:
            self.pop.popdown()
        self.win.nav.toggle_branch(pid)
        self.queue_draw()

    def stop_profile_timer(self):
        if self.profile_timeout is not None:
            GLib.source_remove(self.profile_timeout)
            self.profile_timeout = None

    def cancel_profile_click(self, *_):
        self.stop_profile_timer()
        self.pending_profile = None

    def click_pressed(self, gesture, n, _x, _y):
        if n == 2 and gesture.get_current_button() == Gdk.BUTTON_PRIMARY:
            self.stop_profile_timer()

    def show_clicked_profile(self, pid, mode, center):
        self.profile_timeout = None
        self.pending_profile = None
        if self.mode is mode and self.win.nav.center == center:
            self.win.inspect(pid)
        return GLib.SOURCE_REMOVE

    def hit(self, g, n, x, y):
        mouse_button = g.get_current_button()
        previous = self.pending_profile
        self.cancel_profile_click()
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
        pid = self.scene.person_id(node) if self.scene else node
        if self.mode is TreeView.LIFESPAN and mouse_button == Gdk.BUTTON_SECONDARY:
            self.lifespan_menu(pid, x, y)
            return
        if kind == "lifespan-more":
            if mouse_button == Gdk.BUTTON_PRIMARY:
                self.expand_lifespan_family(pid)
            return
        if kind == "expand":
            self.toggle_branch(pid)
        elif kind == "more":
            family = self.scene.hidden_siblings.get(pid, set()) | self.scene.hidden_children.get(pid, set())
            if family:
                nav = self.win.nav
                nav.collapsed -= {
                    owner for owner in nav.collapsed
                    if not family.isdisjoint(self.scene.branches.get(owner, ()))
                }
                nav.show_family(pid, family)
            else:
                self.win.focus_person(pid, True)
        elif kind == "card" and mouse_button == 3:
            if self.mode is not TreeView.VERTICAL:
                return
            nav = self.win.nav
            buttons = []
            branch = self.scene.branches.get(pid, set())
            if pid in self.scene.collapsed or not branch.isdisjoint(self.scene.nodes):
                buttons.append(button(self.branch_label(pid), lambda: self.toggle_branch(pid), "flat"))
            if any(anchor == pid for anchor, _ in nav.revealed):
                def hide_family():
                    self.pop.popdown()
                    nav.hide_family(pid)
                    self.queue_draw()

                buttons.append(button(tr("Ukryj dodane karty"), hide_family, "flat"))
            if buttons:
                self.show_menu(x, y, buttons)
        elif kind == "card":
            if mouse_button != Gdk.BUTTON_PRIMARY:
                self.win.inspect(pid)
                return
            target = (pid, self.mode, self.win.nav.center)
            if n == 2 and target == previous:
                self.win.person_detail(pid)
            elif n <= 2:
                # Showing the side panel can resize the canvas between clicks.
                self.pending_profile = target
                delay = self.get_settings().get_property("gtk-double-click-time")
                self.profile_timeout = GLib.timeout_add(delay, self.show_clicked_profile, *target)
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
